"""NBA 2K Playgrounds 2's own set of tabs, shown when the switch is on PG2.

`PG2View` is to these pages what `App` is to PG1's: it holds the manager and
passes on the worker, status bar and error reporting. The Models and Audio tabs
are PG1's, driven through `_TabManager`, which gives them the names they expect.
"""

from __future__ import annotations

import tkinter as tk
from collections import Counter
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk

from nbapg import (audio, meshimport, pg2, pg2campaign, pg2config, pg2manager, pg2mesh,
                   pg2roster, pg2save, pg2server)
from nbapg import pg2gameplay as gp
from ui import progress as ui_progress
from ui import theme as ui_theme
from ui.audio import AudioTab
from ui.courtmaker import CourtsTab
from ui.importer import ImportTab, ToPG2
from ui.models import ModelsTab
from ui.pg2clothes import PG2Clothes
from ui.pg2jersey import PG2Jersey
from ui.pg2dress import PG2Dress
from ui.values import CHANGED, QUIET, Item, ValuesPage, ValuesPanel

TITLE = "NBA 2K Playgrounds 2"
CHECK = "✓"
OK_COLOUR, BAD_COLOUR = ui_theme.GOOD, ui_theme.BAD
PACK_TYPES = [("PG2 mod pack", "*" + pg2manager.PACK_SUFFIX)]
ROSTER_TYPES = [("Roster file", "*.json *.csv"), ("JSON", "*.json"), ("CSV", "*.csv")]
IMAGE_TYPES = [("Images", "*.png *.tga *.bmp *.jpg *.jpeg"), ("All files", "*.*")]


class PG2View(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app, self.worker, self.progress = app, app.worker, app.progress
        self.manager: pg2manager.PG2Manager | None = None
        self.opening = False
        self.notebook = ttk.Notebook(self)
        self.notebook.pack(fill="both", expand=True)

        self.home = PG2Home(self.notebook, self)
        self.textures = PG2Textures(self.notebook, self)
        shim = _TabApp(self)
        self.audio = PG2Audio(self.notebook, shim)
        self.models = PG2Models(self.notebook, shim)
        self.roster = PG2RosterPage(self.notebook, self)
        self.teams = PG2Teams(self.notebook, self)
        self.dress = PG2Dress(self.notebook, self)
        self.wardrobe = ttk.Notebook(self.notebook)
        self.clothes = PG2Clothes(self.wardrobe, self)
        self.jersey = PG2Jersey(self.wardrobe, self)
        self.wardrobe.add(self.clothes, text="  Your own pictures  ")
        self.wardrobe.add(self.jersey, text="  Jersey creator  ")
        self.gameplay = ttk.Notebook(self.notebook)
        self.sliders = PG2Sliders(self.gameplay, self)
        self.cameras = [camera_page(self.gameplay, self, c) for c in pg2config.CAMERAS]
        self.rules = settings_page(
            self.gameplay, self, "rules", "Rules", pg2config.RULES,
            "What each choice in Match Options stands for. The menu may keep showing the old "
            "number. PG2 has no setting for what a two or a three is worth.",
            dict(pg2config.RULE_PRESETS))
        self.physics = settings_page(
            self.gameplay, self, "physics", "Physics", pg2config.PHYSICS,
            "Ball, rim and player physics. \"Set in code\" means the shipped number cannot "
            "be read.")
        self.ini = settings_page(
            self.gameplay, self, "ini", "Other settings", pg2config.INI_SETTINGS,
            "The few settings PG2 reads from your own Game.ini.")
        self.tips = tips_page(self.gameplay, self)
        for page, text in ((self.sliders, "Sliders"),
                           *((p, c.label) for p, c in zip(self.cameras,
                                                          pg2config.CAMERAS.values())),
                           (self.rules, "Rules"), (self.physics, "Physics"),
                           (self.ini, "Other settings"), (self.tips, "Loading tips")):
            self.gameplay.add(page, text=f"  {text}  ")
        self.season = settings_page(
            self.notebook, self, "season", "Season mode", pg2campaign.SETTINGS,
            "PG2 has no tournament list to edit; its campaign is Season mode. A season you "
            "have already started may keep its old settings. Each team's strength and "
            "gift players are on the Teams tab.")
        self.imports = ImportTab(self.notebook, ToPG2(self))
        self.courts = CourtsTab(self.notebook, self, 2, lambda: None)
        self.pages = {"Home": self.home, "Textures": self.textures, "Audio": self.audio,
                      "Models": self.models, "Roster": self.roster, "Teams": self.teams,
                      "Dress players": self.dress, "Clothes": self.wardrobe,
                      "Gameplay": self.gameplay, "Season": self.season,
                      "Import from PG1": self.imports, "Courts": self.courts}
        for text, page in self.pages.items():
            self.notebook.add(page, text=f"  {text}  ")
        self.value_pages = [self.sliders, *self.cameras, self.rules, self.physics,
                            self.ini, self.tips, self.season]
        self.notebook.bind("<<NotebookTabChanged>>", lambda e: self.load())
        self.gameplay.bind("<<NotebookTabChanged>>", lambda e: self.load())
        self.wardrobe.bind("<<NotebookTabChanged>>", lambda e: self.load())

    # ------------------------------------------------------------- host duties

    def set_status(self, text: str) -> None:
        self.app.set_status(text)

    def report_error(self, exc, detail="") -> None:
        self.app.report_error(exc, detail)

    def open(self, root=None) -> None:
        """Open the game folder, finding it when none is given."""
        if self.opening:
            return
        self.opening = True
        self.set_status(f"Opening {TITLE}...")

        def work():
            found = pg2.normalise_pg2_root(root) if root else pg2.resolve_pg2_root()
            if found is None:
                return None
            manager = pg2manager.PG2Manager(found)
            pg2.remember_pg2_root(found)
            return manager

        def done(manager):
            self.opening = False
            if manager is None:
                self.app.pg2_not_found()
                return
            if self.manager is not None:
                self.manager.close()
            self.manager = manager
            self.app.pg2_opened()
            self.set_status(f"{TITLE} is open.")
            self.reload()

        def failed(exc, detail=""):
            self.opening = False
            self.report_error(exc, detail)

        self.worker.submit(work, done, failed)

    def reload(self) -> None:
        """Show the store again after undo, a pack, a profile or a restore."""
        for page in (*self.value_pages, self.roster, self.teams, self.textures, self.dress,
                     self.clothes, self.jersey, self.imports, self.courts):
            page.invalidate()
        for tab in (self.audio, self.models):
            if tab.loaded:
                tab.refresh_store()
        self.load()

    def tab(self) -> str:
        return self.notebook.tab(self.notebook.select(), "text").strip()

    def load(self) -> None:
        name = self.tab()
        if name != "Audio":
            self.audio._stop()
        page = self.pages[name]
        if page in (self.gameplay, self.wardrobe):
            page = page.nametowidget(page.select())
        page.load()

    def need_closed_game(self) -> bool:
        if pg2manager.game_running():
            messagebox.showwarning(TITLE, "Close the game first - it reads mods at startup and "
                                          "holds the pak open.")
            return False
        return True

    def run(self, work, status: str, reload: bool = True) -> None:
        """Stage an edit on the worker, then show it. `status` may use {}."""
        def done(result):
            text = status.format(result)
            self.set_status(text)
            if reload:
                self.reload()       # the pages post their own status; ours comes last
                self.worker.submit(lambda: text, self.set_status)

        self.worker.submit(work, done, self.report_error)


# --------------------------------------------------------------------------
# home
# --------------------------------------------------------------------------

class PG2Home(ttk.Frame):
    def __init__(self, parent, view):
        super().__init__(parent, padding=14)
        self.view = view
        ttk.Label(self, text=f"{TITLE} mods", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(self, foreground=CHANGED, wraplength=860, justify="left", text=(
            "For offline play. The mod pak also changes files the online modes use, so do not "
            "go online with mods installed.")
                  ).pack(anchor="w", pady=(4, 0))
        self.running = ttk.Label(self, foreground=CHANGED, font=("Segoe UI", 10, "bold"))
        self.running.pack(anchor="w", pady=(4, 0))
        self.sections = {}
        for key, title in (("pak", "Mods"), ("save", "Save file")):
            box = ttk.LabelFrame(self, text=title, padding=8)
            box.pack(fill="x", pady=(8, 0))
            self.sections[key] = ttk.Label(box, text="...", wraplength=860, justify="left")
            self.sections[key].pack(anchor="w")
            if key == "save":
                ui_progress.buttons(box, self.export_progress, self.import_progress)
                ui_progress.CopiesPanel(box, "pg2", view.app.copies)
        self.quick = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            self, variable=self.quick, command=self.set_quick,
            text="Skip the five-minute \"Please wait\" after the title screen (PG2's servers "
                 "are closed; the game then gives up after about 10 seconds)"
        ).pack(anchor="w", pady=(10, 0))
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(12, 0))
        for text, command in (("Play", self.play), ("Refresh", self.load),
                              ("Restore everything...", self.restore_everything),
                              ("Install mod pack...", self.install_pack),
                              ("Export mod pack...", self.export_pack)):
            ttk.Button(row, text=text, command=command).pack(side="left", padx=(0, 6))
        box = ttk.LabelFrame(self, text="Restore points - taken at every Save", padding=8)
        box.pack(fill="both", expand=True, pady=(12, 0))
        self.tree = ttk.Treeview(box, columns=("when", "what"), show="headings", height=8,
                                 selectmode="browse")
        self.tree.heading("when", text="When")
        self.tree.heading("what", text="What")
        self.tree.column("when", width=150, stretch=False)
        self.tree.column("what", width=600)
        self.tree.pack(fill="both", expand=True)
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Go back to this point...", command=self.go_back).pack(side="left")
        self.with_save = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Also put the save file back", variable=self.with_save
                        ).pack(side="left", padx=10)

    def load(self) -> None:
        m = self.view.manager
        self.running.configure(text="The game is running. Close it before saving mods."
                               if pg2manager.game_running() else "")
        if m is None:
            return
        try:
            self.quick.set(pg2server.is_quick(self._engine_ini()))
        except (OSError, pg2config.ConfigError) as exc:
            self.view.set_status(str(exc))
        self.view.worker.submit(lambda: (m.overview(), m.points.list()), self._show,
                                self.view.report_error)

    def _show(self, result) -> None:
        o, points = result
        counts = ", ".join(f"{n} {k}{'s' if n != 1 else ''}" for k, n in o["counts"].items())
        self.sections["pak"].configure(
            text=(counts or "No PG2 edits") + ".\n" + ("OK - " if o["pak_ok"] else "Problem - ")
            + o["pak_note"], foreground=OK_COLOUR if o["pak_ok"] else BAD_COLOUR)
        s = o["save"]
        self.sections["save"].configure(
            text=f"Could not read the save: {s['error']}" if s["error"]
            else f"{s['characters']} players owned in {s['path']}." if s["path"]
            else "No save found yet - play the game once.",
            foreground=BAD_COLOUR if s["error"] else "")
        self.tree.delete(*self.tree.get_children())
        for p in points:
            self.tree.insert("", "end", iid=p.id, values=(p.when, p.label))

    def _engine_ini(self) -> Path:
        return self.view.manager.ini_path.with_name("Engine.ini")

    def set_quick(self) -> None:
        """Written at once: it is a repair, not a mod that waits for Save."""
        want = self.quick.get()
        try:
            if self.view.manager is None or not self.view.need_closed_game():
                self.quick.set(not want)
                return
            pg2server.set_quick(want, self._engine_ini())
        except pg2config.ConfigError as exc:
            self.quick.set(not want)
            messagebox.showerror(TITLE, str(exc))
            return
        self.view.set_status("The wait after the title screen is now about 10 seconds." if want else
                             "The game waits for its servers again.")

    def play(self) -> None:
        if pg2manager.game_running():
            messagebox.showinfo(TITLE, "The game is already running.")
            return
        try:
            pg2manager.launch_game()
            self.view.set_status(f"Starting {TITLE} through Steam...")
        except OSError as exc:
            messagebox.showerror(TITLE, f"Could not start the game through Steam:\n{exc}")

    def restore_everything(self) -> None:
        m = self.view.manager
        if m and messagebox.askyesno(
                "Restore everything", "Put back every PG2 texture, sound, model, player, team, "
                "slider, rule, camera, season and tip edit?\n\nAdded players are kept. Your save "
                "file is not touched. Press Save afterwards to update the game."):
            self.view.run(m.restore_everything, "{} edit(s) restored. Save to update the game.")

    def install_pack(self) -> None:
        m = self.view.manager
        path = m and filedialog.askopenfilename(title="Install a PG2 mod pack",
                                                filetypes=PACK_TYPES)
        if not path:
            return
        try:
            pack = m.read_pack(path)
        except pg2manager.PG2ManagerError as exc:
            messagebox.showerror(TITLE, str(exc))
            return
        by = f" by {pack['author']}" if pack.get("author") else ""
        if messagebox.askyesno("Install mod pack", f"Install \"{pack.get('name')}\"{by}?\n\nWhere "
                               "it and your own edits differ, the pack wins. One Undo takes it "
                               "back."):
            self.view.run(lambda: m.install_pack(path), "Pack installed. Save to play it.")

    def export_pack(self) -> None:
        m = self.view.manager
        path = m and filedialog.asksaveasfilename(
            title="Export PG2 mod pack", defaultextension=pg2manager.PACK_SUFFIX,
            filetypes=PACK_TYPES)
        if path:
            self.view.run(lambda: m.export_pack(path), "Exported {} edit(s).", reload=False)

    def export_progress(self) -> None:
        ui_progress.export_dialog(self.view.manager, "pg2", self.view.worker,
                                  self.view.set_status, self.view.report_error)

    def import_progress(self) -> None:
        m = self.view.manager
        if m is None or not self.view.need_closed_game():
            return

        def done(pack):
            text = f"Progress from {pack.when} is in place."
            self.view.reload()
            self.view.worker.submit(lambda: text, self.view.set_status)

        ui_progress.import_dialog(m, "pg2", self.view.worker, done, self.view.report_error)

    def go_back(self) -> None:
        m, picked = self.view.manager, self.tree.selection()
        if m is None or not picked or not self.view.need_closed_game():
            return
        save = self.with_save.get()
        if messagebox.askyesno("Restore points", "Put the PG2 mods back as they were at "
                               f"{self.tree.set(picked[0], 'when')}? Unsaved edits are dropped."
                               + ("\n\nThe save file goes back too: progress since then is lost."
                                  if save else "\n\nYour save file is kept as it is.")):
            self.view.run(lambda: m.go_back_to(picked[0], save).when, "Back to {}.")


# --------------------------------------------------------------------------
# textures
# --------------------------------------------------------------------------

class PG2Textures(ttk.Frame):
    COLUMNS = (("mod", "Mod", 44), ("name", "Name", 290), ("category", "Category", 130),
               ("format", "Format", 100), ("size", "Size", 90))

    def __init__(self, parent, view):
        super().__init__(parent, padding=8)
        self.view = view
        self.entries, self.shown, self.current = [], [], None
        self.loaded = False
        self.stems: dict[str, str] = {}
        self.image = self.photo = None
        left = ttk.Frame(self)
        left.pack(side="left", fill="both", expand=True)
        bar = ttk.Frame(left)
        bar.pack(fill="x", pady=(0, 6))
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.fill())
        ttk.Label(bar, text="Search").pack(side="left")
        ttk.Entry(bar, textvariable=self.search, width=26).pack(side="left", padx=(4, 10))
        self.category = tk.StringVar(value="All")
        self.category_box = ttk.Combobox(bar, textvariable=self.category, state="readonly",
                                         width=18, values=["All"])
        self.category_box.pack(side="left", padx=(0, 10))
        self.category_box.bind("<<ComboboxSelected>>", lambda e: self.fill())
        self.modded = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Modded only", variable=self.modded,
                        command=self.fill).pack(side="left")
        box = ttk.Frame(left)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=[c[0] for c in self.COLUMNS], show="headings",
                                 selectmode="extended")
        for key, text, width in self.COLUMNS:
            self.tree.heading(key, text=text, command=lambda k=key: self.sort(k))
            self.tree.column(key, width=width, stretch=key == "name")
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.tag_configure("modded", foreground=ui_theme.GOOD)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())
        self.sort_key, self.reverse = "name", False

        right = ttk.Frame(self, width=400)
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)
        buttons = ttk.Frame(right)
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        for i, (text, command) in enumerate((
                ("Export selected...", self.export), ("Import image...", self.replace),
                ("Import folder...", self.replace_folder), ("Restore original", self.restore))):
            ttk.Button(buttons, text=text, command=command).grid(
                row=i // 2, column=i % 2, sticky="ew", padx=2, pady=2)
        buttons.columnconfigure((0, 1), weight=1)
        self.details = ttk.Label(right, text="Select a texture.", wraplength=390,
                                 justify="left")
        self.details.pack(side="bottom", fill="x", pady=(8, 0))
        self.canvas = tk.Canvas(right, background=ui_theme.PREVIEW, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self.draw())

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        m = self.view.manager
        if m is None or self.loaded:
            return
        self.loaded = True
        self.view.set_status("Reading the PG2 texture list...")

        def progress(done, total, found):
            self.view.worker.post(self._progress, done, total)

        def done(entries):
            self.view.progress.configure(value=0)
            self.entries = entries
            names = Counter(e.name.lower() for e in entries)
            # Many textures share a name: those are exported under their full path.
            self.stems = {e.path: e.name if names[e.name.lower()] == 1
                          else e.path.replace("/", "+") for e in entries}
            self.category_box.configure(values=["All"] + sorted({e.category for e in entries}))
            self.fill()

        def failed(exc, detail=""):
            self.loaded = False
            self.view.report_error(exc, detail)

        self.view.worker.submit(lambda: m.texture_index(progress), done, failed)

    def _progress(self, done, total):
        self.view.progress.configure(value=done * 100 // max(total, 1), maximum=100)
        self.view.set_status(f"Listing PG2 textures (first time only)... {done}/{total}")

    def sort(self, key: str) -> None:
        self.reverse = key == self.sort_key and not self.reverse
        self.sort_key = key
        self.fill()

    def fill(self) -> None:
        m = self.view.manager
        if m is None:
            return
        needle, category = self.search.get().strip().lower(), self.category.get()
        self.shown = [e for e in self.entries
                      if (not needle or needle in e.path.lower())
                      and category in ("All", e.category)
                      and (not self.modded.get() or e.path in m.files)]
        keys = {"mod": lambda e: e.path not in m.files, "name": lambda e: e.name.lower(),
                "category": lambda e: e.category, "format": lambda e: e.pixel_format,
                "size": lambda e: e.width * e.height}
        self.shown.sort(key=keys[self.sort_key], reverse=self.reverse)
        keep = set(self.tree.selection())
        self.tree.delete(*self.tree.get_children())
        for e in self.shown:
            on = e.path in m.files
            self.tree.insert("", "end", iid=e.path, tags=("modded",) if on else (), values=(
                CHECK if on else "", e.name, e.category, e.pixel_format[3:],
                f"{e.width} x {e.height}"))
        self.tree.selection_set([p for p in keep if self.tree.exists(p)])
        self.view.set_status(f"Showing {len(self.shown)} of {len(self.entries)} textures")

    def selected(self) -> list:
        picked = set(self.tree.selection())
        return [e for e in self.shown if e.path in picked]

    def show(self) -> None:
        picked, m = self.selected(), self.view.manager
        if not picked:
            return
        entry = self.current = picked[0]
        source = m.files.get(entry.path, {}).get("source", "")
        self.details.configure(text=f"{entry.name}\n{entry.path}\n{entry.pixel_format}, "
                               f"{entry.width} x {entry.height}"
                               + (f"\nReplaced with {source}" if source else "")
                               + ("\nSaved by an older engine version; the game may not load it."
                                  if entry.old_format else ""))

        def done(image):
            if self.current is entry:
                self.image = image
                self.draw()

        self.view.worker.submit(lambda: m.texture_image(entry.path), done,
                                self.view.report_error)

    def draw(self) -> None:
        self.canvas.delete("all")
        if self.image is None:
            return
        w, h = max(self.canvas.winfo_width(), 16), max(self.canvas.winfo_height(), 16)
        image = self.image.convert("RGBA")
        image.thumbnail((w, h))
        self.photo = ImageTk.PhotoImage(image)
        self.canvas.create_image(w // 2, h // 2, image=self.photo)

    def export(self) -> None:
        m, picked = self.view.manager, self.selected()
        folder = picked and filedialog.askdirectory(title="Export PNG files to")
        if not folder:
            return

        def work():
            for e in picked:
                m.texture_image(e.path).save(Path(folder) / f"{self.stems[e.path]}.png")
            return len(picked)
        self.view.run(work, "Exported {} texture(s).", reload=False)

    def replace(self) -> None:
        m, picked = self.view.manager, self.selected()
        path = picked and filedialog.askopenfilename(
            title=f"Image for {picked[0].name}", filetypes=IMAGE_TYPES)
        if path:
            self.view.run(lambda: m.replace_textures({picked[0].path: path}),
                          "Texture replaced. Save to play it.")

    def replace_folder(self) -> None:
        """Images are matched to textures by file name, as `export` names them."""
        m = self.view.manager
        folder = m and self.entries and filedialog.askdirectory(
            title="Folder of images named after textures")
        if not folder:
            return
        by_name: dict[str, list] = {}
        for e in self.entries:
            by_name.setdefault(e.name.lower(), []).append(e.path)
        exact = {stem.lower(): [path] for path, stem in self.stems.items()}
        images, unknown, unclear = {}, [], []
        for f in sorted(Path(folder).iterdir()):
            if f.suffix.lower() not in (".png", ".tga", ".bmp", ".jpg", ".jpeg"):
                continue
            hits = exact.get(f.stem.lower()) or by_name.get(f.stem.lower(), [])
            if len(hits) == 1:
                images[hits[0]] = str(f)
            else:
                (unclear if hits else unknown).append(f.name)
        notes = "".join(f"\n\n{text}: {', '.join(names[:8])}" for text, names in (
            ("No texture has this name", unknown),
            ("Several textures share this name (export one to see the name to use)", unclear)) if names)
        if not images:
            messagebox.showinfo(TITLE, "No image there can be matched to a texture." + notes)
        elif messagebox.askyesno(TITLE, f"Replace {len(images)} texture(s)?{notes}"):
            self.view.run(lambda: m.replace_textures(images),
                          "{} texture(s) replaced. Save to play it.")

    def restore(self) -> None:
        m, paths = self.view.manager, [e.path for e in self.selected()]
        if any(p in m.files for p in paths) if m else False:
            self.view.run(lambda: m.restore_files(paths), "{} texture(s) restored.")


# --------------------------------------------------------------------------
# audio and models: PG1's tabs over an adapter
# --------------------------------------------------------------------------

class _TabApp:
    """The part of `App` the shared tabs use."""

    def __init__(self, view: PG2View):
        self.view = view
        self.worker, self.progress = view.worker, view.progress
        self.set_status, self.report_error = view.set_status, view.report_error

    @property
    def manager(self):
        return _TabManager(self.view.manager) if self.view.manager else None

    def title(self) -> str:
        return TITLE

    def refresh_mod_state(self) -> None:
        pass

    def _batch_progress(self, verb: str, done: int, total: int) -> None:
        self.progress.configure(value=done * 100 // max(total, 1), maximum=100)
        self.set_status(f"{verb}... {done}/{total}")


class _TabManager:
    """`PG2Manager` under the names `ModManager` has for sounds and meshes."""

    audio_queue_count = 0

    def __init__(self, m: pg2manager.PG2Manager):
        self.m = m

    def is_modded(self, asset: str) -> bool:
        return asset in self.m.files

    def is_queued(self, asset: str) -> bool:
        return False

    def restore(self, asset: str) -> int:
        return self.m.restore_files([asset])

    @staticmethod
    def _names(assets) -> dict[str, str]:
        """A file name per asset; the full path where several share a name."""
        short = {a: a.rsplit("/", 1)[-1] for a in assets}
        count = Counter(n.lower() for n in short.values())
        return {a: n if count[n.lower()] == 1 else a.replace("/", "+")
                for a, n in short.items()}

    @staticmethod
    def _each(assets, write, progress):
        written, errors = 0, []
        for i, asset in enumerate(assets):
            try:
                write(asset)
                written += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress:
                progress(i + 1, len(assets), asset)
        return written, errors

    # sounds
    def language_of(self, asset: str) -> str:
        return pg2_language(asset)

    def sound_wav(self, asset: str, modded=None) -> bytes:
        return self.m.sound_wav(asset, original=modded is False)

    def export_wav(self, asset: str, path, modded=None) -> None:
        Path(path).write_bytes(self.sound_wav(asset, modded))

    def export_wavs(self, assets, folder, progress=None):
        names = self._names(assets)
        return self._each(assets, lambda a: self.export_wav(
            a, Path(folder) / f"{names[a]}.wav", False), progress)

    # models
    def meshes(self, progress=None):
        return self.m.mesh_index(progress and (lambda done, total: progress(done, total, 0)))

    def mesh(self, asset: str):
        parsed = self.m.load_mesh(asset)
        parsed.full_scene = pg2mesh.build_scene(self.m.archive, parsed)
        return parsed

    def mesh_texture(self, parsed):
        return pg2mesh.slot_texture(self.m.archive, parsed, 0)

    def export_mesh(self, asset, destination, options=None):
        return pg2mesh.export_mesh(self.m.archive, asset, destination, options)

    def export_meshes(self, assets, folder, suffix, options=None, progress=None):
        names = self._names(assets)
        return self._each(assets, lambda a: self.export_mesh(
            a, Path(folder) / f"{names[a]}.{suffix.lstrip('.')}", options), progress)

    def compare_to_original(self, asset, imported) -> list[str]:
        old = pg2mesh.load_mesh(self.m.archive, asset).lods[0]
        notes = []
        a = old.positions.max(axis=0) - old.positions.min(axis=0)
        b = imported.positions.max(axis=0) - imported.positions.min(axis=0)
        ratio = float(max(b)) / max(float(max(a)), 1e-6)
        if not 0.5 <= ratio <= 2:
            notes.append(f"it is {ratio:.2g} times the size of the original")
        return notes

    def import_model(self, asset, source):
        return None, self.m.replace_mesh(asset, source)


def pg2_language(path: str) -> str:
    from nbapg import pg2audio
    return pg2audio.guess_language(path)


class PG2Models(ModelsTab):
    def _build_scene(self):
        """LOD 0 wears a texture per material slot; it was read on the worker."""
        super()._build_scene()
        if self.parsed is not None and self._lod_index() == 0:
            self.scene = self.parsed.full_scene

    def refresh_store(self) -> None:
        self._populate()
        self._reload_current()


class PG2Audio(AudioTab):
    """No queue: a replacement is an edit like any other, staged until Save."""

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.btn_apply_mods.pack_forget()
        self.btn_queue.configure(text="Replace with WAV...")
        self.btn_remove.configure(text="Restore original")
        for widget in self.tag_box.master.winfo_children():
            if isinstance(widget, ttk.Button):
                widget.configure(state="disabled")

    def load(self):
        view = self.app.view
        if self.loaded or view.manager is None:
            return
        self.loaded = True
        self.app.set_status("Reading PG2 sound clips...")

        def progress(done, total, *_):
            self.app.worker.post(self.app._batch_progress, "Listing sounds (first time only)",
                                 done, total)

        def work():
            sounds = [audio.SoundEntry(s.path, s.name, s.category, s.sample_rate, s.channels,
                                       s.duration, s.payload_bytes, s.looping, s.codec)
                      for s in view.manager.sound_index(progress)]
            return sounds, sorted({pg2_language(s.asset) for s in sounds})

        def done(result):
            self.sounds, languages = result
            self.app.progress.configure(value=0)
            self.category_box.configure(
                values=["All"] + sorted({s.category for s in self.sounds}))
            self.language_box.configure(values=["All"] + languages)
            self._set_tools_enabled(True)
            self._apply_filter()

        self.app.worker.submit(work, done, self._failed_load)

    def _failed_load(self, exc, detail=""):
        self.loaded = False
        self.app.report_error(exc, detail)

    def refresh_store(self) -> None:
        self.refresh_marks()
        self._on_select()

    def _on_select(self, _event=None):
        entry = self.current = self._selected()
        self._set_enabled(entry is not None)
        self.tag_box.configure(state="disabled")
        if entry is None:
            return
        row = self.app.view.manager.files.get(entry.asset)
        self.header_var.set(
            f"{entry.name}\n{entry.category}  |  {entry.fmt}\n{entry.sample_rate} Hz  "
            f"{entry.channel_text}  {audio.format_duration(entry.duration)}"
            + ("\nLooping clip." if entry.looping else "")
            + (f"\nReplaced with {row['source']}" if row else ""))
        self.tag_var.set(pg2_language(entry.asset))
        self.queue_var.set("Save to hear it in the game." if row else "")
        self.btn_remove.configure(state="normal" if row else "disabled")

    def _play(self):
        if self.current:
            self._start(None, "replacement" if self.current.asset
                        in self.app.view.manager.files else "original")

    def _queue(self):
        entry, view = self.current, self.app.view
        path = entry and filedialog.askopenfilename(
            title=f"Choose a WAV to replace {entry.name}",
            filetypes=[("WAV audio", "*.wav"), ("All files", "*.*")])
        if path:
            view.run(lambda: view.manager.replace_sound(entry.asset, path) and entry.name,
                     "{} replaced. Save to play it.")

    def _remove(self):
        entry, view = self.current, self.app.view
        if entry:
            self._stop()
            view.run(lambda: view.manager.restore_files([entry.asset]), "{} sound(s) restored.")

    def _restore_audio(self):
        view = self.app.view
        paths = [p for p, r in view.manager.files.items() if r["kind"] == "audio"]
        if not paths:
            messagebox.showinfo("Restore Audio", "No PG2 sounds are replaced.")
        elif messagebox.askyesno("Restore Audio", f"Restore {len(paths)} sound(s)?"):
            self._stop()
            view.run(lambda: view.manager.restore_files(paths), "{} sound(s) restored.")


# --------------------------------------------------------------------------
# roster
# --------------------------------------------------------------------------

def _field_item(f: pg2roster.Field) -> Item:
    number = f.kind in ("int", "float")
    return Item(f.key, f.group, f.label, f.kind, f.minimum if number else None,
                f.maximum if number else None, tuple(f.choices), "", f.note)


XP_KEY = "save:experience"
UNLOCK_LABEL = "Unlock every player card packs can give"
REAL_LABEL = "Real Player % - shots go in by the player's ratings, with no shot meter"
CLOTHES_LABEL = "Unlock all clothing"
MAX_LABEL = "Max out every player (gold)"


class PG2RosterPage(ttk.Frame):
    def __init__(self, parent, view):
        super().__init__(parent, padding=8)
        self.view = view
        self.players, self.shown, self.team_names = [], [], {}
        self.current = None
        self.applied: dict = {}
        self.loaded = False
        left = ttk.Frame(self)
        left.pack(side="left", fill="both", expand=True)
        bar = ttk.Frame(left)
        bar.pack(fill="x", pady=(0, 6))
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.fill())
        ttk.Label(bar, text="Search").pack(side="left")
        ttk.Entry(bar, textvariable=self.search, width=20).pack(side="left", padx=(4, 8))
        self.team = tk.StringVar(value="All teams")
        self.team_box = ttk.Combobox(bar, textvariable=self.team, state="readonly", width=24)
        self.team_box.pack(side="left")
        self.team_box.bind("<<ComboboxSelected>>", lambda e: self.fill())
        self.modded = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Edited only", variable=self.modded,
                        command=self.fill).pack(side="left", padx=8)
        box = ttk.Frame(left)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("mod", "name", "team", "rating"),
                                 show="headings", selectmode="extended")
        for col, text, width in (("mod", "Mod", 40), ("name", "Player", 190),
                                 ("team", "Team", 170), ("rating", "Avg", 44)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, stretch=col in ("name", "team"))
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.tag_configure("modded", foreground=ui_theme.GOOD)
        self.tree.tag_configure("added", foreground=ui_theme.ADDED)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())
        tools = ttk.Frame(left)
        tools.pack(fill="x", pady=(6, 0))
        for i, (text, command) in enumerate((
                ("Move to team...", self.move), ("Copy ratings from...", self.copy),
                ("Set one value for all listed...", self.apply_all),
                ("Randomize ratings...", self.randomize),
                ("Restore selected", self.restore), ("Add player...", self.add),
                ("Remove added player", self.remove), ("Import file...", self.import_file),
                ("Export file...", self.export_file))):
            ttk.Button(tools, text=text, command=command).grid(row=i // 3, column=i % 3,
                                                               sticky="ew", padx=2, pady=2)
        tools.columnconfigure((0, 1, 2), weight=1)
        self.unlock = tk.BooleanVar(value=False)
        self.unlock_box = ttk.Checkbutton(left, text=UNLOCK_LABEL, variable=self.unlock,
                                          command=self.toggle_unlock)
        self.unlock_box.pack(fill="x", pady=(6, 0))
        self.clothes = tk.BooleanVar(value=False)
        self.clothes_box = ttk.Checkbutton(left, text=CLOTHES_LABEL, variable=self.clothes,
                                           command=self.toggle_clothes)
        self.clothes_box.pack(fill="x")
        ttk.Button(left, text=MAX_LABEL, command=self.max_out).pack(anchor="w", pady=(6, 0))

        right = ttk.Frame(self)
        right.pack(side="right", fill="both", expand=True, padx=(10, 0))
        self.header = ttk.Label(right, text="Select a player.", font=("Segoe UI", 12, "bold"))
        self.header.pack(anchor="w")
        row = ttk.Frame(right)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(row, text="Apply", command=self.apply).pack(side="left")
        self.state = ttk.Label(row, foreground=QUIET)
        self.state.pack(side="left", padx=8)
        self.panel = ValuesPanel(right, self._changed)
        self.panel.pack(fill="both", expand=True, pady=(6, 0))

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        m = self.view.manager
        if m is None or self.loaded:
            return
        self.loaded = True
        self.view.set_status("Reading the PG2 roster...")

        def work():
            r = m.roster
            return ([(p, pg2roster.overall(r.fields(p.asset))) for p in r.players()],
                    {t.team: t.name for t in r.teams()}, m.unlock_counts(), m.clothes_counts())

        def done(result):
            self.players, self.team_names, counts, clothes = result
            self.show_unlock(counts)
            self.show_clothes(clothes)
            self.team_box.configure(values=["All teams"] + sorted(self.team_names.values()))
            self.fill()
            self.show()

        def failed(exc, detail=""):
            self.loaded = False
            self.view.report_error(exc, detail)

        self.view.worker.submit(work, done, failed)

    def show_unlock(self, counts: dict[str, int]) -> None:
        self.unlock.set(self.view.manager.unlock)
        locked = counts["locked"]
        self.unlock_box.configure(
            text=UNLOCK_LABEL + (f" ({locked} locked)" if locked else " (none are locked)"),
            state="normal" if locked or self.unlock.get() else "disabled")

    def toggle_unlock(self) -> None:
        m, on = self.view.manager, self.unlock.get()
        if m is None:
            return

        def failed(exc, detail=""):
            self.unlock.set(m.unlock)
            self.view.report_error(exc, detail)

        self.view.worker.submit(
            lambda: m.set_unlock(on),
            lambda _: self.view.set_status(
                "Save puts the locked players into your save file. A backup is kept."
                if on else "No players will be unlocked."), failed)

    def max_out(self) -> None:
        m = self.view.manager
        if m is None:
            return

        def work():
            count = m.max_experience()
            return (f"{count} player(s) will be gold. Save writes it to your save file. "
                    "A backup is kept." if count else "Every player you own is already gold.")
        self.view.run(work, "{}")

    def show_clothes(self, counts: dict[str, int]) -> None:
        waiting, locked, total = self.view.manager.clothes, counts["locked"], counts["all"]
        self.clothes.set(waiting == "on" or not waiting and not locked)
        # With nothing locked and nothing given by the app there is nothing to switch.
        idle = not (locked or counts["given"] or waiting)
        self.clothes_box.configure(
            text=f"{CLOTHES_LABEL} ({total - locked} of {total} unlocked)",
            state="disabled" if idle else "normal")

    def toggle_clothes(self) -> None:
        m, on = self.view.manager, self.clothes.get()
        if m is None:
            return

        def work():
            m.set_clothes(on)
            return m.clothes_counts()

        def done(counts):
            self.show_clothes(counts)
            self.view.set_status(
                "Save unlocks every piece of clothing in your save file. A backup is kept."
                if m.clothes == "on" else
                "Save takes back the clothes this app unlocked. The ones you earned stay."
                if m.clothes == "off" else "Your clothes stay as they are.")

        def failed(exc, detail=""):
            self.clothes.set(not on)
            self.view.report_error(exc, detail)

        self.view.worker.submit(work, done, failed)

    def fill(self) -> None:
        m = self.view.manager
        if m is None:
            return
        needle, team = self.search.get().strip().lower(), self.team.get()
        edited = m.roster.edits
        self.shown = [(p, avg) for p, avg in self.players
                      if needle in p.name.lower()
                      and (team == "All teams" or self.team_names.get(p.team) == team)
                      and (not self.modded.get() or p.asset in edited
                           or p.asset in m.roster.added)]
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for p, avg in self.shown:
            added = p.asset in m.roster.added
            tag = "added" if added else "modded" if p.asset in edited else ""
            self.tree.insert("", "end", iid=p.asset, tags=(tag,), values=(
                "+" if added else CHECK if p.asset in edited else "", p.name,
                self.team_names.get(p.team, p.team), avg))
        self.tree.selection_set([a for a in keep if self.tree.exists(a)])
        self.view.set_status(f"Showing {len(self.shown)} of {len(self.players)} players")

    def selected(self) -> list[str]:
        return list(self.tree.selection())

    def show(self) -> None:
        picked, m = self.selected(), self.view.manager
        if not picked or m is None:
            return
        asset = self.current = picked[0]
        player = next(p for p, _ in self.players if p.asset == asset)

        def work():
            r = m.roster
            row = r.edits.get(asset, {})
            shipped = {k: f.value for k, f in r.fields(asset, original=True).items()}
            shipped.update(r.identity(asset, original=True))
            edits = {**row.get("edits", {}), **row.get("identity", {})}
            owned = m.experience()
            if player.uid in owned:
                path = m.save_path()
                shipped[XP_KEY] = pg2save.load(path).by_id[player.uid].experience
                if player.uid in m.xp:
                    edits[XP_KEY] = m.xp[player.uid]
            return shipped, edits

        def done(result):
            if self.current != asset:
                return
            shipped, edits = result
            items = [Item(k, "Name and team", pg2roster.IDENTITY_LABELS[k],
                          "enum" if k == "team" else "text",
                          choices=tuple(self.team_names) if k == "team" else (),
                          note="The match scoreboard uses this one."
                          if k == "short_name" else "") for k in pg2roster.IDENTITY_KEYS]
            items += [_field_item(f) for f in pg2roster.FIELDS]
            if XP_KEY in shipped:
                silver, gold = m.rank_xp(player.rarity)
                items.append(Item(XP_KEY, "Your progress", "XP in your save", "int", 0, 20000,
                                  note=f"Silver at {silver}, gold at {gold}."))
            self.applied = dict(edits)
            self.header.configure(text=f"{player.name}  -  {player.rarity}, slot {player.index}")
            self.panel.set_data(items, shipped, edits, {"team": self.team_names})
            self._changed()

        self.view.worker.submit(work, done, self.view.report_error)

    def _changed(self) -> None:
        dirty = self.panel.edits != self.applied
        self.state.configure(text=f"{len(self.panel.edits)} changed"
                             + ("  -  not applied" if dirty else ""),
                             foreground=CHANGED if dirty else QUIET)

    # ------------------------------------------------------------- actions

    def _roster(self, change, label: str, status: str) -> None:
        """Run `change(roster)` as one undo step."""
        m = self.view.manager

        def work():
            with m.grouped(label):
                return change(m.roster)
        self.view.run(work, status)

    def apply(self) -> None:
        m, asset = self.view.manager, self.current
        if m is None or asset is None:
            return
        edits = dict(self.panel.edits)
        xp, had_xp = edits.pop(XP_KEY, None), XP_KEY in self.panel.shipped
        identity = {k: edits.pop(k) for k in list(edits) if k in pg2roster.IDENTITY_KEYS}
        player = next(p for p, _ in self.players if p.asset == asset)

        def work():
            with m.grouped(f"Edit {player.name}"):
                m.roster.edit(asset, edits, identity, merge=False)
                if had_xp:
                    m.set_experience(player.uid, self.panel.shipped[XP_KEY] if xp is None else xp)
            return player.name
        self.view.run(work, "{} changed. Save to play it.")

    def move(self) -> None:
        picked = self.selected()
        if not picked:
            return
        names = {v: k for k, v in self.team_names.items()}
        answer = ask(self, "Move to team", [("team", "Team", sorted(names))])
        if answer:
            self._roster(lambda r: r.move_players_to_team(picked, names[answer["team"]]),
                         "Move to team", "{} player(s) moved.")

    def _labels(self) -> dict[str, str]:
        return {f"{p.name} ({self.team_names.get(p.team, p.team)}, {p.index})": p.asset
                for p, _ in self.players}

    def copy(self) -> None:
        picked = self.selected()
        if not picked:
            return
        players = self._labels()
        answer = ask(self, "Copy ratings from", [("who", "Player", list(players))])
        if answer:
            source = players[answer["who"]]
            self._roster(lambda r: sum(r.copy_player(source, a, pg2roster.RATING_KEYS)
                                       for a in picked if a != source),
                         "Copy ratings", "Ratings copied to {} player(s).")

    def apply_all(self) -> None:
        fields = {f"{f.group}: {f.label}": f for f in pg2roster.FIELDS}
        assets = [p.asset for p, _ in self.shown]
        answer = assets and ask(self, f"Set one value for {len(assets)} player(s)",
                                [("field", "Setting", list(fields)), ("value", "Value", None)])
        if not answer:
            return
        field = fields[answer["field"]]
        try:
            value = pg2roster.clean_value(field, answer["value"])
        except pg2roster.PG2RosterError as exc:
            messagebox.showerror(TITLE, str(exc))
            return
        self._roster(lambda r: r.apply_to_all({field.key: value}, assets),
                     f"Set {field.label}", "{} player(s) changed.")

    def randomize(self) -> None:
        assets = [p.asset for p, _ in self.shown]
        answer = assets and ask(self, f"Randomize {len(assets)} player(s)",
                                [("spread", "Move each rating by up to", None),
                                 ("seed", "Seed (same seed, same result)", None)],
                                {"spread": "8", "seed": "1"})
        if not answer:
            return
        try:
            spread, seed = int(answer["spread"]), int(answer["seed"])
            if not 1 <= spread <= 50:
                raise ValueError
        except ValueError:
            messagebox.showerror(TITLE, "Use whole numbers, and a spread from 1 to 50.")
            return
        self._roster(lambda r: r.randomize_ratings(assets, seed, spread), "Randomize ratings",
                     "{} player(s) changed.")

    def restore(self) -> None:
        picked = self.selected()
        if picked:
            self._roster(lambda r: sum(r.restore(a) for a in picked), "Restore player",
                         "{} player(s) restored.")

    def add(self) -> None:
        if not self.players:
            return
        donors = {k: a for k, a in self._labels().items()
                  if not next(p for p, _ in self.players if p.asset == a).is_variant
                  and a not in self.view.manager.roster.added}
        names = {v: k for k, v in self.team_names.items()}
        current = next((k for k, a in donors.items() if a == self.current), None)
        answer = ask(self, "Add player", [
            ("first", "First name", None), ("last", "Last name", None),
            ("donor", "Copy looks and ratings from", list(donors)),
            ("team", "Team", sorted(names))], {"donor": current} if current else {},
            "The new player gets a free slot and is owned exactly when the copied player is. "
            "They can be removed again at any time.")
        if answer:
            self._roster(lambda r: r.add_player(donors[answer["donor"]], answer["first"],
                                                answer["last"], team=names[answer["team"]])
                         and f"{answer['first']} {answer['last']}".strip(),
                         "Add player", "{} added. Save to play it.")

    def remove(self) -> None:
        m, asset = self.view.manager, self.current
        if m is None or asset not in m.roster.added:
            messagebox.showinfo(TITLE, "Select a player you added.")
        elif messagebox.askyesno(
                TITLE, "Remove this added player?\n\nWhen you press Save, they also leave your "
                "save file with the XP they earned. The save is backed up first."):
            self.view.run(lambda: m.remove_added(asset), "Player removed.")

    def import_file(self) -> None:
        path = self.view.manager and filedialog.askopenfilename(
            title="Import players", filetypes=ROSTER_TYPES)
        if not path:
            return

        def change(r):
            result = r.import_file(path)
            missed = len(result["unmatched"]) + len(result["errors"])
            return f"{result['applied']} player(s) changed, {missed} skipped"
        self._roster(change, "Import players", "{}.")

    def export_file(self) -> None:
        m = self.view.manager
        path = m and filedialog.asksaveasfilename(
            title="Export the listed players", defaultextension=".json",
            filetypes=ROSTER_TYPES[1:])
        if path:
            assets = [p.asset for p, _ in self.shown]
            self.view.run(lambda: m.roster.export(path, assets), "Exported {} player(s).",
                          reload=False)


def ask(parent, title: str, fields, values: dict | None = None, note: str = "") -> dict | None:
    """A small form: (key, label, choices or None for free text). None if cancelled."""
    dialog = AskDialog(parent, title, fields, values or {}, note)
    parent.wait_window(dialog)
    return dialog.result


class AskDialog(tk.Toplevel):
    def __init__(self, parent, title, fields, values, note):
        super().__init__(parent)
        self.title(title)
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        self.result, self.fields, self.vars = None, fields, {}
        body = ttk.Frame(self, padding=12)
        body.pack()
        for row, (key, label, choices) in enumerate(fields):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", pady=3)
            var = self.vars[key] = tk.StringVar(value=values.get(key) or "")
            widget = ttk.Combobox(body, textvariable=var, values=choices, width=44) \
                if choices else ttk.Entry(body, textvariable=var, width=46)
            widget.grid(row=row, column=1, padx=(8, 0), pady=3)
        if note:
            ttk.Label(body, text=note, foreground=QUIET, wraplength=460, justify="left").grid(
                row=len(fields), column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.error = ttk.Label(body, foreground=BAD_COLOUR)
        self.error.grid(row=len(fields) + 1, column=0, columnspan=2, sticky="w")
        row = ttk.Frame(body)
        row.grid(row=len(fields) + 2, column=0, columnspan=2, sticky="e", pady=(8, 0))
        ttk.Button(row, text="OK", command=self._ok).pack(side="right")
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        self.bind("<Return>", lambda e: self._ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()

    def _ok(self) -> None:
        result = {}
        for key, label, choices in self.fields:
            text = self.vars[key].get().strip()
            if choices and text not in choices:
                # The boxes can be typed in: accept a unique part of a name.
                hits = [c for c in choices if text and text.lower() in c.lower()]
                if len(hits) != 1:
                    self.error.configure(text=f"{label}: pick one from the list.")
                    return
                text = hits[0]
            result[key] = text
        self.result = result
        self.destroy()


# --------------------------------------------------------------------------
# teams
# --------------------------------------------------------------------------

class PG2Teams(ttk.Frame):
    def __init__(self, parent, view):
        super().__init__(parent, padding=8)
        self.view = view
        self.loaded, self.current = False, None
        self.teams: dict[str, tuple] = {}
        self.starter_names: dict[str, str] = {}
        self.applied: dict = {}
        self.tree = ttk.Treeview(self, columns=("mod", "name", "short", "side", "power", "n"),
                                 show="headings", selectmode="browse")
        for col, text, width in (("mod", "Mod", 40), ("name", "Team", 200), ("short", "Short", 95),
                                 ("side", "Conference", 80), ("power", "Strength", 65),
                                 ("n", "Players", 60)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, stretch=col == "name")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.tag_configure("modded", foreground=ui_theme.GOOD)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())
        right = ttk.Frame(self)
        right.pack(side="right", fill="both", expand=True, padx=(10, 0))
        ttk.Label(right, foreground=QUIET, wraplength=520, justify="left", text=(
            "Logos are on the Textures tab under Team Logos. To move players between teams use "
            "the Roster tab. Strength decides Season's simulated results. "
            "The gift players are what Season gives you once, at your first season, if you do "
            "not own two players of a team. The order of a team's players cannot be set: PG2 "
            "always sorts them by rarity, then last name.")
                  ).pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(right)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(row, text="Apply", command=self.apply).pack(side="left")
        self.state = ttk.Label(row, foreground=QUIET)
        self.state.pack(side="left", padx=8)
        self.panel = ValuesPanel(right, self._changed)
        self.panel.pack(fill="both", expand=True)

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        m = self.view.manager
        if m is None or self.loaded:
            return
        self.loaded = True

        def work():
            r = m.roster
            players = r.players()
            seasonal = set(pg2campaign.team_keys(m.archive))
            shipped = {t.team: t for t in pg2roster.PG2Roster(m.archive).teams()}
            rows = {t.team: (t, shipped[t.team],
                             pg2campaign.read_team(m.reader, t.team) if t.team in seasonal
                             else None, sum(p.team == t.team for p in players))
                    for t in r.teams()}
            return rows, {p.file_name: f"{p.name} ({p.index})" for p in players}

        def done(result):
            self.teams, self.starter_names = result
            keep = self.tree.selection()
            self.tree.delete(*self.tree.get_children())
            for key, (t, _, season, count) in self.teams.items():
                edit = m.values["season_teams"].get(key, {})
                on = bool(edit) or key in m.roster.team_names
                power = edit.get("power", season.power if season else "")
                self.tree.insert("", "end", iid=key, tags=("modded",) if on else (), values=(
                    CHECK if on else "", t.name, t.short_name, t.conference, power, count))
            self.tree.selection_set([k for k in keep if self.tree.exists(k)])

        def failed(exc, detail=""):
            self.loaded = False
            self.view.report_error(exc, detail)

        self.view.worker.submit(work, done, failed)

    def show(self) -> None:
        picked, m = self.tree.selection(), self.view.manager
        if not picked:
            return
        key = self.current = picked[0]
        now, old, season, _ = self.teams[key]
        items = [Item("name", "Names", "Team name"), Item("short_name", "Names", "Short name")]
        shipped = {"name": old.name, "short_name": old.short_name}
        edits = {k: v for k, v in (("name", now.name), ("short_name", now.short_name))
                 if v != shipped[k]}
        labels = {}
        if season:
            low, high = pg2campaign.POWER_RANGE
            items.append(Item("power", "Season", "Strength", "int", low, high))
            shipped["power"] = season.power
            edit = m.values["season_teams"].get(key, {})
            if "power" in edit:
                edits["power"] = edit["power"]
            for i, starter in enumerate(season.starters):
                k = f"starter{i}"
                items.append(Item(k, "Season", f"Gift player {i + 1}", "enum",
                                  choices=tuple(sorted(self.starter_names,
                                                       key=self.starter_names.get))))
                shipped[k], labels[k] = starter, self.starter_names
                changed = (edit.get("starters") or [None, None])[i]
                if changed:
                    edits[k] = changed
        self.applied = dict(edits)
        self.panel.set_data(items, shipped, edits, labels)
        self._changed()

    def _changed(self) -> None:
        dirty = self.panel.edits != self.applied
        self.state.configure(text="not applied" if dirty else "", foreground=CHANGED)

    def apply(self) -> None:
        m, key, edits = self.view.manager, self.current, dict(self.panel.edits)
        if m is None or key is None:
            return
        season = self.teams[key][2]

        def work():
            with m.grouped(f"Edit {self.teams[key][1].name}"):
                m.roster.rename_team(key, edits.get("name", ""), edits.get("short_name", ""))
                if season:
                    m.set_season_teams({**m.values["season_teams"], key: {
                        "power": edits.get("power"),
                        "starters": [edits.get("starter0"), edits.get("starter1")]}})
        self.view.run(work, "Team changed. Save to play it.")


# --------------------------------------------------------------------------
# value pages
# --------------------------------------------------------------------------

def settings_page(parent, view, section: str, title: str, table, blurb: str, presets=None
                  ) -> ValuesPage:
    items = [Item(s.key, getattr(s, "group", "Settings"), s.label,
                  "enum" if s.kind == "bool" else s.kind,
                  None if s.kind in ("enum", "bool") else s.low,
                  None if s.kind in ("enum", "bool") else s.high,
                  ("True", "False") if s.kind == "bool" else getattr(s, "choices", ()),
                  s.unit, s.note + (f" PG1 used {s.pg1}." if getattr(s, "pg1", "") else ""))
             for s in table]
    labels = {i.key: pg2campaign.AI_LEVEL_LABELS for i in items
              if i.choices == pg2campaign.AI_CHOICES}
    lengths = [i.key for i in items if i.choices and i.choices[0] == "MatchTime_0"]

    def data():
        m = view.manager
        if lengths:
            minutes = pg2campaign.length_labels({**m.shipped_values("rules"), **m.values["rules"]})
            labels.update(dict.fromkeys(lengths, minutes))
        return items, m.shipped_values(section), m.values[section], labels

    def apply(edits):
        count = view.manager.set_values(section, edits)
        if section == "rules" and not view.season.dirty():
            view.season.invalidate()            # it shows the match lengths set here
        return count

    return ValuesPage(parent, view, title, blurb, data, apply, presets)


def camera_page(parent, view, cam: str) -> ValuesPage:
    spec = pg2config.CAMERAS[cam]

    def data():
        shipped = pg2config.read_camera(view.manager.reader, cam)
        items = [Item(k, "Camera", k) for k in shipped]
        items += [Item(k, "Set in code", k, note="The shipped number cannot be read.")
                  for k in spec.extra if k not in shipped]
        return items, shipped, view.manager.camera[cam], {}

    return ValuesPage(
        parent, view, spec.label,
        "One of the two match cameras. FieldOfView is the zoom in degrees (larger is wider).",
        data, lambda edits: view.manager.set_camera(cam, edits),
        lambda: pg2config.camera_presets(view.manager.reader, cam))


def tips_page(parent, view) -> ValuesPage:
    def data():
        shipped = view.manager.shipped_values("tips")
        return ([Item(k, "Tips", f"Tip {i}") for i, k in enumerate(shipped, 1)], shipped,
                view.manager.values["tips"], {})

    return ValuesPage(parent, view, "Loading tips",
                      "The tips shown on loading screens and the menu.", data,
                      lambda edits: view.manager.set_values("tips", edits))


class PG2Sliders(ValuesPage):
    def __init__(self, parent, view):
        items = [Item(s.id, c.title, s.label, s.kind, s.minimum, s.maximum, (), s.unit, s.note)
                 for c in gp.CATEGORIES for s in c.sliders]

        def data():
            m = view.manager
            self.options = dict(m.slider_options)
            return items, m.shipped_values("sliders"), m.values["sliders"], {}

        self.options: dict = {}
        super().__init__(
            parent, view, "Gameplay sliders",
            "The shipped CPU numbers shown are the Regular difficulty's. A CPU slider you set is "
            "used on every difficulty ticked below; the others keep their own numbers.",
            data, self._stage, lambda: gp.presets(view.manager.reader), keep_equal=True)
        ttk.Button(self.tools, text="Load set...", command=self.load_set).pack(side="right")
        ttk.Button(self.tools, text="Save set...", command=self.save_set).pack(side="right",
                                                                               padx=4)
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(0, 4), before=self.panel)
        ttk.Label(row, text="CPU sliders apply to").pack(side="left")
        self.levels = {}
        for level in gp.AI_LEVELS:
            var = self.levels[level] = tk.BooleanVar(value=True)
            ttk.Checkbutton(row, text=gp.LEVEL_LABELS[level], variable=var,
                            command=self._changed).pack(side="left", padx=4)
        self.season = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="and Season's own CPUs", variable=self.season,
                        command=self._changed).pack(side="left", padx=8)
        self.shown_options = None
        self.real = tk.BooleanVar(value=False)
        ttk.Checkbutton(self, text=REAL_LABEL, variable=self.real,
                        command=self.toggle_real).pack(anchor="w", before=self.panel)

    def toggle_real(self) -> None:
        m, on = self.view.manager, self.real.get()
        if m is not None:
            self.view.worker.submit(
                lambda: m.set_real_player(on),
                lambda _: self.view.set_status(
                    f"Real Player % is {'on' if on else 'off'}. Save to play it."),
                self.view.report_error)

    def _chosen(self) -> dict:
        levels = [x for x in gp.AI_LEVELS if self.levels[x].get()]
        out = {} if len(levels) == len(gp.AI_LEVELS) else {"levels": levels}
        return {**out, "season": True} if self.season.get() else out

    def load(self) -> None:
        if not self.loaded:
            self.shown_options = None
            if self.view.manager is not None:
                self.real.set(self.view.manager.real_player)
        super().load()

    def _changed(self) -> None:
        if self.shown_options is None:                  # just loaded from the store
            self.shown_options = self.options
            for level, var in self.levels.items():
                var.set(level in self.options.get("levels", gp.AI_LEVELS))
            self.season.set(bool(self.options.get("season")))
        super()._changed()

    def dirty(self) -> bool:
        return super().dirty() or bool(self.panel.edits) and self._chosen() != self.options

    def apply(self) -> None:
        self.staged = self._chosen()
        if self.staged.get("levels") == [] and any(
                gp.ALL_SLIDERS[k].group == gp.GROUP_AI for k in self.panel.edits):
            messagebox.showinfo(TITLE, "Tick at least one difficulty for the CPU sliders.")
            return
        super().apply()

    def _stage(self, edits) -> int:
        return self.view.manager.set_sliders(edits, self.staged.get("levels"),
                                             bool(self.staged.get("season")))

    def save_set(self) -> None:
        path = self.loaded and filedialog.asksaveasfilename(
            title="Save slider set", defaultextension=".json",
            filetypes=[("PG2 slider set", "*.json")])
        if path:
            gp.save_set(path, self.panel.edits, preset=self.preset.get(),
                        season=self.season.get())
            self.view.set_status(f"Saved {Path(path).name}.")

    def load_set(self) -> None:
        path = self.loaded and filedialog.askopenfilename(
            title="Load slider set", filetypes=[("PG2 slider set", "*.json")])
        if not path:
            return
        try:
            values, meta = gp.load_set(path)
        except gp.PG2GameplayError as exc:
            messagebox.showerror(TITLE, str(exc))
            return
        self.panel.edits = values
        self.panel.fill()
        self._changed()
        self.view.set_status(f"Loaded {Path(path).name}. Press Apply to use it.")
