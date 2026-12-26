"""Modes page - one click sets rules, CPU sliders and camera together.

Built-in modes plus any loaded from a `.pgmode` file. Save writes the selected
mode out so it can be shared. Applying rebuilds the mod pak (sliders) and
writes the user Game.ini (rules, camera), so the game must be restarted.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from nbapg import modes

from ui import theme as ui_theme

QUIET_COLOUR = ui_theme.QUIET
FILE_TYPES = [("Game mode", "*" + modes.FILE_SUFFIX), ("All files", "*.*")]


class ModesPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.modes: list[modes.Mode] = list(modes.BUILT_IN)

        ttk.Label(self, text="Game modes", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(self, foreground=QUIET_COLOUR, wraplength=640, justify="left",
                  text="A mode sets the match rules, the CPU sliders and the camera in "
                       "one step. Close the game first; changes are read at startup. "
                       "Game time and target score come from Match Options in game."
                  ).pack(anchor="w", pady=(2, 8))

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.listbox = tk.Listbox(body, height=10, width=28, exportselection=False)
        self.listbox.pack(side="left", fill="y")
        self.listbox.bind("<<ListboxSelect>>", lambda e: self._show())
        self.detail = ttk.Label(body, text="", wraplength=420, justify="left")
        self.detail.pack(side="left", fill="both", expand=True, padx=12, anchor="n")

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Apply mode", command=self._apply).pack(side="left")
        ttk.Button(buttons, text="Load mode file...", command=self._load).pack(
            side="left", padx=6)
        ttk.Button(buttons, text="Save mode file...", command=self._save).pack(side="left")
        self._fill()

    def load(self) -> None:          # tab opened; nothing to read up front
        pass

    def invalidate(self) -> None:
        pass

    def _fill(self, select: int = 0) -> None:
        self.listbox.delete(0, "end")
        for mode in self.modes:
            self.listbox.insert("end", mode.name)
        self.listbox.selection_set(select)
        self._show()

    def _current(self) -> modes.Mode | None:
        sel = self.listbox.curselection()
        return self.modes[sel[0]] if sel else None

    def _show(self) -> None:
        mode = self._current()
        if mode is None:
            self.detail.configure(text="")
            return
        self.detail.configure(text="\n".join([mode.blurb, ""] + mode.describe()))

    def _apply(self) -> None:
        mode, manager = self._current(), self.app.manager
        if mode is None or manager is None:
            return
        if not messagebox.askyesno("Game modes", f"Apply \"{mode.name}\"?\n\n"
                                   + "\n".join(mode.describe())):
            return
        self.app.set_status(f"Applying {mode.name}...")

        def done(parts):
            self.app.set_status(f"{mode.name} applied: {', '.join(parts)}. "
                                "Restart the game to play it.")
            for page in ("rules_page", "camera_page", "sliders_tab"):
                widget = getattr(self.app, page, None)
                if widget is not None and hasattr(widget, "invalidate"):
                    widget.invalidate()

        self.app.worker.submit(lambda: manager.apply_mode(mode), done,
                               self.app.report_error)

    def _load(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Load game mode",
                                          filetypes=FILE_TYPES)
        if not path:
            return
        try:
            mode = modes.load(path)
        except (OSError, modes.ModeError) as exc:
            messagebox.showerror("Game modes", f"Could not load the mode:\n{exc}")
            return
        self.modes = [m for m in self.modes if m.name != mode.name] + [mode]
        self._fill(len(self.modes) - 1)

    def _save(self) -> None:
        mode = self._current()
        if mode is None:
            return
        path = filedialog.asksaveasfilename(
            parent=self, title="Save game mode", defaultextension=modes.FILE_SUFFIX,
            initialfile=mode.name + modes.FILE_SUFFIX, filetypes=FILE_TYPES)
        if path:
            modes.save(mode, path)
            self.app.set_status(f"Saved {path}.")
