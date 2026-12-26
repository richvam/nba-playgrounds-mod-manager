"""Camera page - the match camera, on the Gameplay tab.

Unlike everything else in this app, the camera does not ship in the mod pak.
The game ignores an overridden `DefaultGame.ini` from a later pak, so a camera
change goes into the player's own `Game.ini`, which UE4 merges over the
packaged config. That is stated on screen, because it also means "Restore All"
on the mod side does not touch it - this page has its own restore.

The form is built from the shipped values rather than a table of ranges: a
number gets a typed field, a `(X=..,Y=..,Z=..)` gets one field per component,
a True/False gets a tick. Nothing here invents a sensible minimum or maximum
for `XSpeed`, because nothing in the game's data says what one would be.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from nbapg import gameconfig

from ui.roster import ScrollableFrame
from ui import theme as ui_theme

CHANGED_COLOUR = ui_theme.CHANGED
QUIET_COLOUR = ui_theme.QUIET


class CameraRow:
    """One camera key: label, the fields its value needs, and a reset."""

    def __init__(self, parent, key: str, value: str, row: int, page: "CameraPage"):
        self.key = key
        self.page = page
        self.kind = gameconfig.value_kind(value)
        self.vars: list[tk.StringVar] = []
        self.names: list[str] = []
        self.syncing = False

        self.label = ttk.Label(parent, text=key, width=30, anchor="w")
        self.label.grid(row=row, column=0, sticky="w", padx=(2, 6), pady=1)

        holder = ttk.Frame(parent, width=230)
        holder.grid(row=row, column=1, sticky="w", pady=1)
        holder.grid_propagate(False)

        if self.kind == "bool":
            var = tk.StringVar()
            self.vars.append(var)
            self.check = ttk.Checkbutton(holder, variable=var, onvalue="True",
                                         offvalue="False", command=self._changed)
            self.check.pack(side="left")
        elif self.kind == "vector":
            for name, part in gameconfig.parse_vector(value):
                ttk.Label(holder, text=name, foreground=QUIET_COLOUR).pack(side="left")
                var = tk.StringVar()
                entry = ttk.Entry(holder, textvariable=var, width=8, justify="right")
                entry.pack(side="left", padx=(2, 8))
                var.trace_add("write", lambda *_: self._changed())
                self.vars.append(var)
                self.names.append(name)
        else:
            var = tk.StringVar()
            width = 12 if self.kind == "number" else 28
            entry = ttk.Entry(holder, textvariable=var, width=width,
                              justify="right" if self.kind == "number" else "left")
            entry.pack(side="left")
            var.trace_add("write", lambda *_: self._changed())
            self.vars.append(var)

        self.hint = ttk.Label(parent, text="", foreground=CHANGED_COLOUR,
                              width=30, anchor="w")
        self.hint.grid(row=row, column=2, sticky="w", padx=(8, 4))

        self.reset_btn = ttk.Button(parent, text="Reset", width=6, command=self.reset)
        self.reset_btn.grid(row=row, column=3, sticky="w")

    # -- model <-> widgets

    def show(self, value: str, shipped: str) -> None:
        self.syncing = True
        try:
            if self.kind == "vector":
                parts = gameconfig.parse_vector(value)
                for var, (_, part) in zip(self.vars, parts):
                    var.set(part)
            else:
                self.vars[0].set(value)
        finally:
            self.syncing = False
        self.mark(value, shipped)

    def read(self) -> str:
        if self.kind == "vector":
            return gameconfig.format_vector(
                list(zip(self.names, (v.get().strip() for v in self.vars))))
        return self.vars[0].get().strip()

    def mark(self, value: str, shipped: str) -> None:
        changed = value != shipped
        self.label.configure(foreground=CHANGED_COLOUR if changed else "")
        self.hint.configure(text=f"game ships {shipped}" if changed else "")

    def reset(self) -> None:
        self.page.reset_key(self.key)

    def _changed(self) -> None:
        if self.syncing:
            return
        self.page.set_value(self.key, self.read(), self)


class CameraPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.loaded = False

        self.shipped: dict[str, str] = {}
        self.values: dict[str, str] = {}
        self.applied: dict[str, str] = {}     # what the game will read right now
        self.presets: dict[str, dict[str, str]] = {}
        self.rows: dict[str, CameraRow] = {}

        self.preset_var = tk.StringVar(value=gameconfig.BROADCAST)
        self.blurb_var = tk.StringVar(value="")
        self.state_var = tk.StringVar(value="")
        self.where_var = tk.StringVar(value="")

        self._build_ui()

    # ------------------------------------------------------------------ ui

    def _build_ui(self) -> None:
        top = ttk.LabelFrame(self, text="Match camera", padding=6)
        top.pack(fill="x")

        row1 = ttk.Frame(top)
        row1.pack(fill="x")
        ttk.Label(row1, text="Preset").pack(side="left")
        self.preset_box = ttk.Combobox(row1, textvariable=self.preset_var,
                                       state="readonly", width=20)
        self.preset_box.pack(side="left", padx=(4, 6))
        self.preset_box.bind("<<ComboboxSelected>>", lambda e: self._load_preset())
        self.btn_preset = ttk.Button(row1, text="Load preset",
                                     command=self._load_preset)
        self.btn_preset.pack(side="left")

        self.btn_apply = ttk.Button(row1, text="Apply to Game", command=self._apply)
        self.btn_apply.pack(side="right")
        self.btn_restore = ttk.Button(row1, text="Restore Stock Camera",
                                      command=self._restore)
        self.btn_restore.pack(side="right", padx=6)

        row2 = ttk.Frame(top)
        row2.pack(fill="x", pady=(6, 0))
        ttk.Label(row2, textvariable=self.blurb_var, foreground=QUIET_COLOUR,
                  wraplength=760, justify="left").pack(side="left")

        row3 = ttk.Frame(top)
        row3.pack(fill="x", pady=(6, 0))
        ttk.Label(row3, textvariable=self.state_var,
                  foreground=CHANGED_COLOUR).pack(side="left")

        row4 = ttk.Frame(top)
        row4.pack(fill="x", pady=(4, 0))
        ttk.Label(row4, textvariable=self.where_var, foreground=QUIET_COLOUR,
                  wraplength=760, justify="left").pack(side="left")

        self.form = ScrollableFrame(self)
        self.form.pack(fill="both", expand=True, pady=(8, 0))
        # The value column keeps its natural width so the "game ships ..."
        # hint and Reset sit next to what they belong to rather than being
        # pushed to the far edge of a wide window.
        self.form.inner.columnconfigure(4, weight=1)

    # ------------------------------------------------------------- loading

    def load(self) -> None:
        if self.loaded or self.app.manager is None:
            return
        manager = self.app.manager
        self._enable(False)

        def work():
            return (manager.camera_presets(), manager.effective_camera(),
                    manager.camera_preset_name())

        def done(result):
            self.presets, self.applied, preset = result
            self.shipped = dict(self.presets[gameconfig.BROADCAST])
            self.values = dict(self.applied)
            self.preset_box.configure(
                values=list(self.presets) + [gameconfig.CUSTOM])
            self.preset_var.set(preset)
            self.loaded = True
            self._enable(True)
            self._render()
            self._refresh_header()

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def invalidate(self) -> None:
        self.loaded = False

    def _enable(self, on: bool) -> None:
        state = "normal" if on else "disabled"
        for widget in (self.btn_preset, self.btn_apply, self.btn_restore):
            widget.configure(state=state)
        self.preset_box.configure(state="readonly" if on else "disabled")

    # --------------------------------------------------------------- model

    def set_value(self, key: str, value: str, row: CameraRow | None = None) -> None:
        self.values[key] = value
        if row is not None:
            row.mark(value, self.shipped.get(key, value))
        if self.preset_var.get() != gameconfig.CUSTOM and self._preset_of(
                self.values) != self.preset_var.get():
            self.preset_var.set(gameconfig.CUSTOM)
            self.blurb_var.set(gameconfig.PRESET_BLURBS[gameconfig.CUSTOM])
        self._refresh_state()

    def reset_key(self, key: str) -> None:
        shipped = self.shipped.get(key)
        if shipped is None:
            return
        self.values[key] = shipped
        row = self.rows.get(key)
        if row is not None:
            row.show(shipped, shipped)
        self._refresh_state()

    def _preset_of(self, values: dict[str, str]) -> str:
        for name, preset in self.presets.items():
            if preset == values:
                return name
        return gameconfig.CUSTOM

    def _changed_from_shipped(self) -> dict[str, str]:
        return {key: value for key, value in self.values.items()
                if value != self.shipped.get(key)}

    # ------------------------------------------------------------ rendering

    def _render(self) -> None:
        for child in self.form.inner.winfo_children():
            child.destroy()
        self.rows.clear()
        if not self.loaded:
            return
        for index, key in enumerate(gameconfig.CAMERA_KEYS):
            if key not in self.shipped:
                continue
            row = CameraRow(self.form.inner, key, self.shipped[key], index, self)
            self.rows[key] = row
            row.show(self.values.get(key, self.shipped[key]), self.shipped[key])
        self.form.canvas.yview_moveto(0)

    def _refresh_rows(self) -> None:
        for key, row in self.rows.items():
            row.show(self.values.get(key, self.shipped[key]), self.shipped[key])

    def _refresh_header(self) -> None:
        self.blurb_var.set(gameconfig.PRESET_BLURBS.get(self.preset_var.get(), ""))
        path = self.app.manager.user_camera_path() if self.app.manager else ""
        self.where_var.set(
            f"Camera settings are merged over the game's own config from "
            f"{path} - they are not in the mod pak, so \"Restore All\" on the "
            f"other tabs leaves them alone.")
        self._refresh_state()

    def _refresh_state(self) -> None:
        changed = self._changed_from_shipped()
        installed = self.values == self.applied
        if not changed:
            text = "Stock camera"
        else:
            text = f"{len(changed)} setting(s) changed from the shipped camera"
        if not installed:
            text += "  -  not applied yet"
        elif changed:
            text += "  -  applied"
        self.state_var.set(text)

    # ------------------------------------------------------------- actions

    def _load_preset(self) -> None:
        if not self.loaded:
            return
        name = self.preset_var.get()
        preset = self.presets.get(name)
        if preset is None:                     # "Custom" is not a set to load
            self.blurb_var.set(gameconfig.PRESET_BLURBS.get(name, ""))
            return
        self.values = dict(preset)
        self._refresh_rows()
        self.blurb_var.set(gameconfig.PRESET_BLURBS.get(name, ""))
        self._refresh_state()
        self.app.set_status(f"Loaded the {name} camera. Apply to Game to install it.")

    def _apply(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        values = dict(self.values)
        self._enable(False)
        self.app.set_status("Writing the camera settings...")

        def work():
            path = manager.apply_user_camera(values)
            return path, manager.effective_camera()

        def done(result):
            path, effective = result
            self.applied = effective
            self._enable(True)
            self._refresh_state()
            if path is None:
                self.app.set_status(
                    "That is the game's own camera, so the override was removed.")
            else:
                self.app.set_status(
                    f"Camera applied ({len(self._changed_from_shipped())} setting(s)). "
                    "Restart the game to see it.")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def _restore(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        if not manager.user_camera_active():
            messagebox.showinfo("Camera", "The camera is already the game's own.")
            return
        self._enable(False)

        def work():
            manager.restore_user_camera()
            return manager.effective_camera()

        def done(effective):
            self.applied = effective
            self.values = dict(effective)
            self.preset_var.set(gameconfig.BROADCAST)
            self._enable(True)
            self._refresh_rows()
            self._refresh_header()
            self.app.set_status("Put the game's own camera back.")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)
