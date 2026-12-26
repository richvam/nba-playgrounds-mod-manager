"""Rules page - game length, shot clock, winning score and points per shot.

Like the camera, the rules are keys in `DefaultGame.ini`, so they reach the
game through the player's own `Game.ini` rather than the mod pak, and this page
has its own Restore. Only rules that differ from the shipped values are
written. The three-point contest has its own copies of these keys and is left
alone.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from nbapg import gameconfig

from ui import theme as ui_theme

CHANGED_COLOUR = ui_theme.CHANGED
QUIET_COLOUR = ui_theme.QUIET


class RulesPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.loaded = False
        self.shipped: dict[str, str] = {}
        self.applied: dict[str, str] = {}
        self.vars: dict[str, tk.StringVar] = {}
        self.hints: dict[str, ttk.Label] = {}
        self._build_ui()

    def _build_ui(self) -> None:
        ttk.Label(self, text="Match rules", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(self, foreground=QUIET_COLOUR, wraplength=640, justify="left",
                  text="Written to your own Game.ini (next to the save), not the mod "
                       "pak, and read when the game starts - close the game first. "
                       "The three-point contest keeps its own rules.").pack(
            anchor="w", pady=(2, 8))

        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 8))
        ttk.Label(top, text="Preset:").pack(side="left")
        self.preset = tk.StringVar(value="Shipped")
        box = ttk.Combobox(top, textvariable=self.preset, state="readonly", width=32,
                           values=list(gameconfig.RULE_PRESETS))
        box.pack(side="left", padx=6)
        box.bind("<<ComboboxSelected>>", lambda e: self._load_preset())

        grid = ttk.Frame(self)
        grid.pack(fill="x")
        for row, rule in enumerate(gameconfig.RULES):
            ttk.Label(grid, text=rule.label, width=18, anchor="w").grid(
                row=row, column=0, sticky="w", pady=2)
            var = tk.StringVar()
            var.trace_add("write", lambda *_: self._refresh())
            self.vars[rule.key] = var
            ttk.Spinbox(grid, from_=rule.low, to=rule.high, textvariable=var,
                        width=8, justify="right").grid(row=row, column=1, sticky="w")
            ttk.Label(grid, text=rule.unit, foreground=QUIET_COLOUR).grid(
                row=row, column=2, sticky="w", padx=(4, 12))
            hint = ttk.Label(grid, text=rule.note, foreground=QUIET_COLOUR,
                             wraplength=360, justify="left")
            hint.grid(row=row, column=3, sticky="w")
            self.hints[rule.key] = hint

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", pady=(12, 0))
        self.btn_apply = ttk.Button(buttons, text="Apply to Game", command=self._apply)
        self.btn_apply.pack(side="left")
        self.btn_restore = ttk.Button(buttons, text="Restore shipped rules",
                                      command=self._restore)
        self.btn_restore.pack(side="left", padx=6)
        self.state_label = ttk.Label(buttons, text="", foreground=QUIET_COLOUR)
        self.state_label.pack(side="left", padx=8)

    # ------------------------------------------------------------- loading

    def load(self) -> None:
        if self.loaded or self.app.manager is None:
            return
        manager = self.app.manager

        def work():
            return manager.shipped_rules(), manager.effective_rules()

        def done(result):
            self.shipped, self.applied = result
            self.loaded = True
            self._show(self.applied)

        self.app.worker.submit(work, done, self.app.report_error)

    def invalidate(self) -> None:
        self.loaded = False

    # ------------------------------------------------------------- editing

    def _values(self) -> dict[str, str]:
        return {k: v.get().strip() for k, v in self.vars.items()}

    def _show(self, values: dict[str, str]) -> None:
        for key, var in self.vars.items():
            var.set(values.get(key, self.shipped.get(key, "")))
        self._refresh()

    def _load_preset(self) -> None:
        values = dict(self.shipped)
        values.update(gameconfig.RULE_PRESETS.get(self.preset.get(), {}))
        self._show(values)

    def _refresh(self) -> None:
        if not self.loaded:
            return
        for rule in gameconfig.RULES:
            value = self.vars[rule.key].get().strip()
            shipped = self.shipped.get(rule.key, "")
            if value != shipped:
                self.hints[rule.key].configure(
                    text=f"changed (shipped {shipped})", foreground=CHANGED_COLOUR)
            else:
                self.hints[rule.key].configure(text=rule.note, foreground=QUIET_COLOUR)
        installed = self._values() == {k: self.applied.get(k, "") for k in self.vars}
        modded = self.applied != self.shipped
        self.state_label.configure(
            text=("Installed" if installed else "Not applied yet")
                 + (" - custom rules active" if modded else " - shipped rules"))

    # -------------------------------------------------------------- writing

    def _apply(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        values = self._values()
        try:
            gameconfig.validate_rules(values)
        except gameconfig.ConfigError as exc:
            messagebox.showerror("Match rules", str(exc))
            return

        def work():
            path = manager.apply_rules(values)
            return path, manager.effective_rules()

        def done(result):
            path, self.applied = result
            self._refresh()
            self.app.set_status(f"Match rules written to {path}." if path else
                                "Rules match the shipped game; override removed.")

        self.app.worker.submit(work, done, self.app.report_error)

    def _restore(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return

        def work():
            manager.restore_rules()
            return manager.effective_rules()

        def done(effective):
            self.applied = effective
            self.preset.set("Shipped")
            self._show(effective)
            self.app.set_status("Shipped match rules restored.")

        self.app.worker.submit(work, done, self.app.report_error)
