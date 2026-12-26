"""The Models tab: browse the game's 3D meshes, look at them, export them.

Laid out like the other tabs - live search, filters, sortable columns - with a
viewport in place of an image preview. Drag to orbit, right-drag or shift-drag
to pan, wheel to zoom.

Rendering happens on the app's worker thread, and only ever one frame at a
time. A drag that outruns the renderer does not queue frames up behind itself;
it marks the view dirty and the next frame starts when the current one lands,
so releasing the mouse never leaves a backlog to chew through. Dragging draws
without supersampling and a moment of stillness redraws with it, which is what
makes a 120,000-triangle skyline feel the same to orbit as a player's head.
"""

from __future__ import annotations

import math
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import numpy as np
from PIL import Image, ImageTk

from nbapg import mesh, meshexport, meshimport, meshindex, render3d

from ui.courts import CourtFilter
from ui import theme as ui_theme

CHECK = "✓"

COLUMNS = (
    ("mod", "Mod", 40, "center"),
    ("name", "Model", 210, "w"),
    ("category", "Category", 105, "w"),
    ("kind", "Type", 66, "w"),
    ("triangles", "Triangles", 68, "e"),
    ("vertices", "Vertices", 68, "e"),
    ("materials", "Slots", 46, "e"),
    ("size", "Asset", 66, "e"),
)

# How long the view stays still before it is redrawn at full quality.
SETTLE_MS = 220
VIEWPORT_MIN = 460

# Bones are drawn as an overlay of canvas lines rather than as geometry: they
# are a diagram of the rig, not part of the model, and should stay visible
# through it.
BONE_COLOUR = "#7fd4ff"
BONE_ROOT_COLOUR = "#ffd166"

EXPORT_TYPES = [("glTF binary", "*.glb"), ("Wavefront OBJ", "*.obj"),
                ("Stanford PLY", "*.ply"), ("STL", "*.stl"),
                ("All files", "*.*")]

IMPORT_TYPES = [("3D models", "*.glb *.gltf *.obj *.ply *.stl"),
                ("glTF binary", "*.glb *.gltf"), ("Wavefront OBJ", "*.obj"),
                ("Stanford PLY", "*.ply"), ("STL", "*.stl"),
                ("All files", "*.*")]


class ModelsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.entries: list[meshindex.MeshEntry] = []
        self.view: list[meshindex.MeshEntry] = []
        self.current: meshindex.MeshEntry | None = None
        self.parsed: mesh.MeshAsset | None = None
        self.scene: render3d.Scene | None = None
        self.camera = render3d.Camera()
        self.loaded = False

        self._sort_column = "name"
        self._sort_reverse = False
        self._photo: ImageTk.PhotoImage | None = None
        self._render_busy = False
        self._render_dirty = False
        self._settle_job = None
        self._draft = False
        self._drag: tuple[str, int, int] | None = None

        self._build_filters()
        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(6, 0))
        left = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left, weight=1)
        panes.add(right, weight=1)
        self._build_list(left)
        self._build_viewport(right)
        self._set_actions_enabled(False)

    # ---------------------------------------------------------------- layout

    def _build_filters(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x")

        ttk.Label(bar, text="Search").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        entry = ttk.Entry(bar, textvariable=self.search_var, width=24)
        entry.pack(side="left", padx=(4, 12))
        entry.bind("<Escape>", lambda _e: self.search_var.set(""))

        ttk.Label(bar, text="Category").pack(side="left")
        self.category_var = tk.StringVar(value="All")
        self.category_box = ttk.Combobox(bar, textvariable=self.category_var, width=16,
                                         state="readonly", values=["All"])
        self.category_box.pack(side="left", padx=(4, 12))
        self.category_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())

        ttk.Label(bar, text="Type").pack(side="left")
        self.kind_var = tk.StringVar(value="All")
        kind_box = ttk.Combobox(bar, textvariable=self.kind_var, width=10,
                                state="readonly", values=["All", "Static", "Skeletal"])
        kind_box.pack(side="left", padx=(4, 12))
        kind_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())

        self.court_filter = CourtFilter(bar, self.app, self._apply_filter)

        self.modded_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Modded only", variable=self.modded_only,
                        command=self._apply_filter).pack(side="left")

    def _build_list(self, parent):
        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(wrap, columns=[c[0] for c in COLUMNS],
                                 show="headings", selectmode="browse")
        for key, title, width, anchor in COLUMNS:
            self.tree.heading(key, text=title, command=lambda k=key: self._sort_by(k))
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "name"))
        scroll = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

    def _build_viewport(self, parent):
        # The controls and the details are packed against the bottom first, so
        # they always get the room they need and the viewport takes whatever is
        # left. Packed the other way round, a short window pushes the import
        # buttons off the bottom edge.
        self.canvas = tk.Canvas(parent, background=ui_theme.PREVIEW, highlightthickness=0,
                                width=VIEWPORT_MIN, height=VIEWPORT_MIN)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<ButtonPress-1>", lambda e: self._start_drag("orbit", e))
        self.canvas.bind("<ButtonPress-2>", lambda e: self._start_drag("pan", e))
        self.canvas.bind("<ButtonPress-3>", lambda e: self._start_drag("pan", e))
        self.canvas.bind("<Shift-ButtonPress-1>", lambda e: self._start_drag("pan", e))
        for button in ("B1", "B2", "B3"):
            self.canvas.bind(f"<{button}-Motion>", self._on_drag)
            self.canvas.bind(f"<ButtonRelease-{button[-1]}>", self._end_drag)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Double-Button-1>", lambda _e: self.reset_view())

        controls = ttk.Frame(parent)
        ttk.Label(controls, text="Shading").pack(side="left")
        self.shading_var = tk.StringVar(value=render3d.SHADING_LABELS[render3d.TEXTURED])
        shading = ttk.Combobox(
            controls, textvariable=self.shading_var, state="readonly", width=10,
            values=[render3d.SHADING_LABELS[m] for m in render3d.SHADING_MODES])
        shading.pack(side="left", padx=(4, 10))
        shading.bind("<<ComboboxSelected>>", lambda _e: self.request_render())

        self.wireframe_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(controls, text="Wireframe", variable=self.wireframe_var,
                        command=self.request_render).pack(side="left", padx=(0, 10))

        self.skeleton_var = tk.BooleanVar(value=False)
        self.skeleton_check = ttk.Checkbutton(
            controls, text="Skeleton", variable=self.skeleton_var,
            command=self._draw_overlay)
        self.skeleton_check.pack(side="left", padx=(0, 10))

        ttk.Label(controls, text="LOD").pack(side="left")
        self.lod_var = tk.StringVar(value="0")
        self.lod_box = ttk.Combobox(controls, textvariable=self.lod_var,
                                    state="readonly", width=4, values=["0"])
        self.lod_box.pack(side="left", padx=(4, 10))
        self.lod_box.bind("<<ComboboxSelected>>", lambda _e: self._on_lod_changed())

        ttk.Button(controls, text="Reset view", command=self.reset_view).pack(side="right")

        info = ttk.LabelFrame(parent, text="Model", padding=8)
        self.header_var = tk.StringVar(value="Select a model.")
        ttk.Label(info, textvariable=self.header_var, justify="left",
                  wraplength=460).pack(anchor="w")
        self.detail_var = tk.StringVar(value="")
        ttk.Label(info, textvariable=self.detail_var, justify="left", foreground=ui_theme.QUIET,
                  wraplength=460).pack(anchor="w", pady=(4, 0))

        actions = ttk.Frame(parent)
        self.btn_export = ttk.Button(actions, text="Export model...",
                                     command=self._export)
        self.btn_export.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self.btn_export_many = ttk.Button(actions, text="Export listed...",
                                          command=self._export_many)
        self.btn_export_many.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self.btn_import = ttk.Button(actions, text="Import model...",
                                     command=self._import)
        self.btn_import.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        self.btn_restore = ttk.Button(actions, text="Restore original",
                                      command=self._restore)
        self.btn_restore.grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        # Bottom-up, so the row nearest the edge is packed first.
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        info.pack(side="bottom", fill="x", pady=(8, 0))
        controls.pack(side="bottom", fill="x", pady=(6, 0))
        self.canvas.pack(side="top", fill="both", expand=True)

    def _set_actions_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        self.btn_export.configure(state=state)
        static = enabled and self.parsed is not None             and self.parsed.kind == mesh.STATIC_MESH
        self.btn_import.configure(state="normal" if static else "disabled")
        modded = enabled and self.current is not None             and self.app.manager.is_modded(self.current.asset)
        self.btn_restore.configure(state="normal" if modded else "disabled")

    # ------------------------------------------------------------------ load

    def load(self):
        if self.loaded or self.app.manager is None:
            return
        manager = self.app.manager
        self.loaded = True
        self.app.set_status("Looking for 3D models...")

        def progress(done, total, found):
            self.app.worker.post(self._scan_progress, done, total, found)

        def work():
            return manager.meshes(progress)

        def done(entries):
            self.entries = entries
            self.category_box.configure(
                values=["All"] + sorted({e.category for e in entries}))
            self.app.progress.configure(value=0)
            self._apply_filter()
            self.app.set_status(f"{len(entries)} models found.")

        self.app.worker.submit(work, done, self._failed_load)

    def _scan_progress(self, done: int, total: int, found: int) -> None:
        self.app.progress.configure(value=done * 100 // max(total, 1), maximum=100)
        self.app.set_status(f"Scanning for models... {done}/{total} ({found} found)")

    def _failed_load(self, exc, detail=""):
        self.loaded = False
        self.app.report_error(exc, detail)

    def invalidate(self):
        self.loaded = False
        self.entries = []
        self.view = []
        self.current = None
        self.parsed = None
        self.scene = None
        self.tree.delete(*self.tree.get_children())
        self.canvas.delete("all")
        self.header_var.set("Select a model.")
        self.detail_var.set("")
        self._set_actions_enabled(False)

    # --------------------------------------------------------------- listing

    def _matches(self, entry: meshindex.MeshEntry, needle: str, category: str,
                 kind: str, modded_only: bool) -> bool:
        if needle and needle not in entry.name.lower() and needle not in entry.asset.lower():
            return False
        if category != "All" and entry.category != category:
            return False
        if kind != "All" and entry.kind_label != kind:
            return False
        if modded_only and not self.app.manager.is_modded(entry.asset):
            return False
        if not self.court_filter.allows(entry.asset):
            return False
        return True

    def _apply_filter(self):
        if self.app.manager is None:
            return
        needle = self.search_var.get().strip().lower()
        self.view = [e for e in self.entries
                     if self._matches(e, needle, self.category_var.get(),
                                      self.kind_var.get(), self.modded_only.get())]
        self._sort_view()
        self._populate()
        self.app.set_status(f"Showing {len(self.view)} of {len(self.entries)} models")

    def _sort_by(self, column: str):
        if self._sort_column == column:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_column = column
            self._sort_reverse = False
        self._sort_view()
        self._populate()

    def _sort_view(self):
        manager = self.app.manager
        column = self._sort_column

        def key(entry: meshindex.MeshEntry):
            name = entry.name.lower()
            if column == "mod":
                return (0 if manager.is_modded(entry.asset) else 1, name)
            if column == "category":
                return (entry.category.lower(), name)
            if column == "kind":
                return (entry.kind_label, name)
            if column == "triangles":
                return (entry.triangles, name)
            if column == "vertices":
                return (entry.vertices, name)
            if column == "materials":
                return (entry.materials, name)
            if column == "size":
                return (entry.size, name)
            return name

        self.view.sort(key=key, reverse=self._sort_reverse)
        for key_name, title, _w, _a in COLUMNS:
            arrow = ""
            if key_name == column:
                arrow = "  ^" if not self._sort_reverse else "  v"
            self.tree.heading(key_name, text=title + arrow)

    def _row(self, entry: meshindex.MeshEntry):
        mark = CHECK if self.app.manager.is_modded(entry.asset) else ""
        return (mark, entry.name, entry.category, entry.kind_label,
                f"{entry.triangles:,}", f"{entry.vertices:,}", str(entry.materials),
                _human_size(entry.size))

    def _populate(self):
        self.tree.delete(*self.tree.get_children())
        for i, entry in enumerate(self.view):
            self.tree.insert("", "end", iid=str(i), values=self._row(entry))

    def refresh_row(self, entry: meshindex.MeshEntry) -> None:
        if entry in self.view:
            self.tree.item(str(self.view.index(entry)), values=self._row(entry))

    # -------------------------------------------------------------- selection

    def _on_select(self, _event=None):
        selection = self.tree.selection()
        if not selection or self.app.manager is None:
            return
        entry = self.view[int(selection[0])]
        if entry is self.current:
            return
        self.current = entry
        self.parsed = None
        self.scene = None
        self._set_actions_enabled(False)
        self.header_var.set(f"{entry.name}\n{entry.folder}")
        self.detail_var.set("Loading...")
        self.canvas.delete("all")

        manager = self.app.manager
        asset = entry.asset

        def work():
            parsed = manager.mesh(asset)
            image = manager.mesh_texture(parsed)
            return parsed, image

        def done(result):
            if self.current is not entry:
                return                      # the user moved on while we loaded
            parsed, image = result
            self.parsed = parsed
            self.lod_box.configure(values=[str(i) for i in range(len(parsed.lods))])
            self.lod_var.set("0")
            self._texture = _texture_array(image)
            self._build_scene()
            self._describe()
            self._set_actions_enabled(True)
            self.skeleton_check.configure(
                state="normal" if parsed.bones else "disabled")
            if not parsed.bones:
                self.skeleton_var.set(False)
            self.reset_view()

        self.app.worker.submit(work, done, self._failed_select)

    def _failed_select(self, exc, detail=""):
        self.detail_var.set(str(exc))
        self.app.report_error(exc, detail)

    def _build_scene(self):
        if self.parsed is None:
            return
        lod = self.parsed.lods[self._lod_index()]
        self.scene = render3d.Scene(
            positions=lod.positions, indices=lod.drawn_indices, normals=lod.normals,
            uvs=lod.uvs[0] if lod.uvs else None, colors=lod.colors,
            texture=getattr(self, "_texture", None))

    def _lod_index(self) -> int:
        try:
            return max(0, min(int(self.lod_var.get()), len(self.parsed.lods) - 1))
        except (ValueError, AttributeError):
            return 0

    def _on_lod_changed(self):
        self._build_scene()
        self._describe()
        self.request_render()

    def _describe(self):
        if self.parsed is None or self.scene is None:
            return
        parsed = self.parsed
        lod = parsed.lods[self._lod_index()]
        low = lod.positions.min(axis=0)
        high = lod.positions.max(axis=0)
        size = high - low
        lines = [
            f"{lod.triangle_count:,} triangles, {lod.vertex_count:,} vertices, "
            f"{len(parsed.lods)} LOD(s), {lod.uv_count} UV set(s)",
            f"{size[0]:.0f} x {size[1]:.0f} x {size[2]:.0f} cm",
        ]
        if parsed.bones:
            lines.append(f"{len(parsed.bones)} bones, root {parsed.bones[0].name}")
        if lod.colors is not None:
            lines.append("has vertex colours")
        for i, slot in enumerate(parsed.materials):
            lines.append(f"Slot {i}: {slot.name or '(none)'}")
        texture = getattr(self, "_texture", None)
        if texture is not None:
            lines.append(f"Base colour {texture.shape[1]}x{texture.shape[0]}")
        else:
            lines.append("No base colour texture found - showing untextured")
        self.detail_var.set("\n".join(lines))

    # ------------------------------------------------------------- viewport

    def reset_view(self):
        if self.scene is None:
            return
        lod = self.parsed.lods[self._lod_index()]
        width = max(self.canvas.winfo_width(), 1)
        height = max(self.canvas.winfo_height(), 1)
        self.camera = render3d.Camera()
        self.camera.frame_box(lod.positions.min(axis=0), lod.positions.max(axis=0),
                              width / height)
        self.request_render()

    def _on_resize(self, _event=None):
        self.request_render(draft=True)
        self._schedule_settle()

    def _start_drag(self, mode: str, event):
        self.canvas.focus_set()
        self._drag = (mode, event.x, event.y)

    def _on_drag(self, event):
        if self._drag is None or self.scene is None:
            return
        mode, x, y = self._drag
        dx, dy = event.x - x, event.y - y
        self._drag = (mode, event.x, event.y)
        if not dx and not dy:
            return
        if mode == "orbit":
            self.camera.orbit(-dx * 0.008, dy * 0.008)
        else:
            width = max(self.canvas.winfo_width(), 1)
            height = max(self.canvas.winfo_height(), 1)
            self.camera.pan(dx / width, dy / height)
        self.request_render(draft=True)

    def _end_drag(self, _event=None):
        self._drag = None
        self._schedule_settle()

    def _on_wheel(self, event):
        if self.scene is None:
            return
        steps = event.delta / 120 if event.delta else 0
        self.camera.zoom(math.pow(0.88, steps))
        self.request_render(draft=True)
        self._schedule_settle()

    def _schedule_settle(self):
        if self._settle_job is not None:
            self.after_cancel(self._settle_job)
        self._settle_job = self.after(SETTLE_MS, self._settle)

    def _settle(self):
        self._settle_job = None
        self.request_render(draft=False)

    def request_render(self, draft: bool = False):
        """Ask for a frame. One is drawn at a time; the rest coalesce."""
        if self.scene is None:
            return
        self._draft = draft
        if self._render_busy:
            self._render_dirty = True
            return
        self._render_frame()

    def _render_frame(self):
        width = max(self.canvas.winfo_width(), 16)
        height = max(self.canvas.winfo_height(), 16)
        scene = self.scene
        camera = self.camera.clone()
        options = render3d.RenderOptions(
            shading=self._shading_mode(),
            wireframe=bool(self.wireframe_var.get()),
            supersample=1 if self._draft else 2,
            vertex_colors=True)
        self._render_busy = True

        def work():
            return render3d.render(scene, camera, width, height, options)

        def done(pixels):
            self._render_busy = False
            if scene is self.scene:
                self._show(pixels)
            if self._render_dirty:
                self._render_dirty = False
                self._render_frame()

        def failed(exc, detail=""):
            self._render_busy = False
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def _shading_mode(self) -> str:
        label = self.shading_var.get()
        for mode, text in render3d.SHADING_LABELS.items():
            if text == label:
                return mode
        return render3d.TEXTURED

    def _show(self, pixels: np.ndarray):
        self._photo = ImageTk.PhotoImage(Image.fromarray(pixels))
        self.canvas.delete("all")
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)
        self._draw_overlay()

    def _draw_overlay(self):
        """Draw the skeleton over the rendered frame, if it is switched on."""
        self.canvas.delete("bone")
        if not self.skeleton_var.get() or self.parsed is None or not self.parsed.bones:
            return
        bones = self.parsed.bones
        matrices = meshexport.global_bone_matrices(bones)
        heads = np.array([m[:3, 3] for m in matrices])
        width = max(self.canvas.winfo_width(), 1)
        height = max(self.canvas.winfo_height(), 1)
        screen, ahead = render3d.project(heads, self.camera, width, height)
        for i, bone in enumerate(bones):
            parent = bone.parent
            if not 0 <= parent < len(bones) or parent == i:
                x, y = screen[i]
                if ahead[i]:
                    self.canvas.create_oval(x - 3, y - 3, x + 3, y + 3,
                                            outline=BONE_ROOT_COLOUR, tags="bone")
                continue
            if not (ahead[i] and ahead[parent]):
                continue
            self.canvas.create_line(*screen[parent], *screen[i],
                                    fill=BONE_COLOUR, width=1, tags="bone")

    # --------------------------------------------------------------- export

    def _export(self):
        if self.current is None or self.app.manager is None:
            messagebox.showinfo(self.app.title(), "Select a model first.")
            return
        entry = self.current
        destination = filedialog.asksaveasfilename(
            title=f"Export {entry.name}", defaultextension=".glb",
            initialfile=f"{entry.name}.glb", filetypes=EXPORT_TYPES)
        if not destination:
            return
        manager = self.app.manager
        options = self._export_options()
        self.app.set_status(f"Exporting {entry.name}...")

        def work():
            return manager.export_mesh(entry.asset, destination, options)

        def done(paths):
            self.app.set_status(
                f"Exported {entry.name} to {Path(paths[0]).parent} "
                f"({len(paths)} file(s))")

        self.app.worker.submit(work, done, self.app.report_error)

    def _export_many(self):
        if not self.view or self.app.manager is None:
            messagebox.showinfo(self.app.title(), "Nothing is listed to export.")
            return
        suffix = _ask_format(self)
        if suffix is None:
            return
        folder = filedialog.askdirectory(
            title=f"Export {len(self.view)} models to folder")
        if not folder:
            return
        manager = self.app.manager
        assets = [e.asset for e in self.view]
        options = self._export_options()
        self.app.progress.configure(value=0, maximum=100)

        def progress(done, total, asset):
            self.app.worker.post(self._batch_progress, done, total)

        def work():
            return manager.export_meshes(assets, folder, suffix, options,
                                         progress=progress)

        def done(result):
            written, errors = result
            self.app.progress.configure(value=0)
            self.app.set_status(f"Exported {written} model(s) to {folder}")
            if errors:
                messagebox.showwarning(
                    self.app.title(),
                    f"{written} exported, {len(errors)} failed.\n\n" +
                    "\n".join(f"{a.rsplit('/', 1)[-1]}: {m}" for a, m in errors[:8]))

        self.app.worker.submit(work, done, self.app.report_error)

    def _batch_progress(self, done: int, total: int) -> None:
        self.app.progress.configure(value=done * 100 // max(total, 1))
        self.app.set_status(f"Exporting models... {done}/{total}")

    def _export_options(self) -> meshexport.ExportOptions:
        return meshexport.ExportOptions(lod=self._lod_index())

    # --------------------------------------------------------------- import

    def _import(self):
        if self.current is None or self.parsed is None or self.app.manager is None:
            return
        if self.parsed.kind != mesh.STATIC_MESH:
            messagebox.showinfo(
                self.app.title(),
                "Only static meshes can be replaced.\n\n"
                "A skeletal mesh's vertices carry skin weights bound to its own "
                "bone list, which a model file has no way to supply. You can "
                "still view and export it.")
            return
        entry = self.current
        source = filedialog.askopenfilename(
            title=f"Choose a replacement for {entry.name}", filetypes=IMPORT_TYPES)
        if not source:
            return

        manager = self.app.manager
        self.app.set_status(f"Reading {Path(source).name}...")

        def work():
            imported = meshimport.load(source)
            return imported, manager.compare_to_original(entry.asset, imported)

        def done(result):
            imported, notes = result
            self.app.set_status("")
            if not self._confirm_import(entry, imported, notes, source):
                return
            self._apply_import(entry, source)

        self.app.worker.submit(work, done, self.app.report_error)

    def _confirm_import(self, entry, imported, notes: list[str], source: str) -> bool:
        original = self.parsed.lods[0]
        lines = [
            f"Replace {entry.name} with {Path(source).name}?",
            "",
            f"Now:  {original.triangle_count:,} triangles, "
            f"{original.vertex_count:,} vertices",
            f"New:  {imported.triangle_count:,} triangles, "
            f"{imported.vertex_count:,} vertices",
        ]
        if notes:
            lines += ["", "Worth checking:"] + [f"  - {n}" for n in notes]
        lines += ["", "The shipped asset is never modified - Restore original "
                  "puts it back."]
        return messagebox.askyesno(self.app.title(), "\n".join(lines))

    def _apply_import(self, entry, source: str):
        manager = self.app.manager
        self.app.set_status(f"Building {entry.name}...")

        def work():
            return manager.import_model(entry.asset, source)

        def done(result):
            _record, report = result
            self._reload_current()
            self.refresh_row(entry)
            self.app.refresh_mod_state()
            self.app.set_status(f"Replaced {entry.name} - {report.summary}")
            if report.warnings:
                messagebox.showinfo(
                    self.app.title(),
                    f"{entry.name} was replaced.\n\n"
                    + "\n\n".join(report.warnings))

        self.app.worker.submit(work, done, self.app.report_error)

    def _restore(self):
        if self.current is None or self.app.manager is None:
            return
        entry = self.current
        manager = self.app.manager
        if not manager.is_modded(entry.asset):
            return

        def work():
            return manager.restore(entry.asset)

        def done(_ok):
            self._reload_current()
            self.refresh_row(entry)
            self.app.refresh_mod_state()
            self.app.set_status(f"Restored {entry.name}")

        self.app.worker.submit(work, done, self.app.report_error)

    def _reload_current(self):
        """Re-read the selected mesh so the viewport shows what is installed."""
        entry = self.current
        if entry is None:
            return
        self.current = None
        selection = self.tree.selection()
        if selection:
            self._on_select()
        else:
            self.current = entry


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------

def _texture_array(image: Image.Image | None) -> np.ndarray | None:
    if image is None:
        return None
    return np.asarray(image.convert("RGB"), dtype=np.float32)


def _human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def _ask_format(parent) -> str | None:
    """Ask which format a batch export should use."""
    dialog = tk.Toplevel(parent)
    dialog.title("Export format")
    dialog.transient(parent.winfo_toplevel())
    dialog.resizable(False, False)
    ttk.Label(dialog, text="Export every listed model as:", padding=10).pack(anchor="w")

    choice = tk.StringVar(value="glb")
    for suffix in meshexport.FORMATS:
        ttk.Radiobutton(dialog, text=f"{meshexport.FORMAT_LABELS[suffix]}  (.{suffix})",
                        value=suffix, variable=choice).pack(anchor="w", padx=18)

    result: dict[str, str | None] = {"value": None}

    def accept():
        result["value"] = choice.get()
        dialog.destroy()

    buttons = ttk.Frame(dialog, padding=10)
    buttons.pack(fill="x")
    ttk.Button(buttons, text="Export", command=accept).pack(side="right")
    ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right", padx=6)

    dialog.grab_set()
    parent.wait_window(dialog)
    return result["value"]
