"""Physics page - ball, rim and player keys the Sliders tab does not reach.

Like the rules, these are keys in the packaged `DefaultGame.ini`, so they reach
the game through the player's own `Game.ini` and are read when the game
starts. Only settings that differ from shipped are written.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from nbapg import gameconfig

from ui import theme as ui_theme

CHANGED = ui_theme.CHANGED
QUIET = ui_theme.QUIET


def _same(a: str, b: str) -> bool:
    try:
        return float(a) == float(b)
    except ValueError:
        return a.strip() == b.strip()


class PhysicsPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.loaded = False
        self.shipped: dict[str, str] = {}
        self.applied: dict[str, str] = {}
        self.vars: dict[str, tk.StringVar] = {}
        self.hints: dict[str, ttk.Label] = {}

        ttk.Label(self, text="Physics", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(self, foreground=QUIET, wraplength=760, justify="left",
                  text="Ball, rim and player settings the Sliders tab does not reach. "
                       "Written to your own Game.ini, read when the game starts - close "
                       "the game first.").pack(anchor="w", pady=(2, 8))

        canvas = tk.Canvas(self, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        grid = ttk.Frame(canvas)
        grid.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=grid, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-e.delta // 120, "units")
                        if str(e.widget).startswith(str(canvas)) else None)

        row, group = 0, None
        for s in gameconfig.PHYSICS:
            if s.group != group:
                group = s.group
                ttk.Label(grid, text=group, font=("Segoe UI", 10, "bold")).grid(
                    row=row, column=0, columnspan=4, sticky="w", pady=(8 if row else 0, 2))
                row += 1
            ttk.Label(grid, text=s.label, width=30, anchor="w").grid(
                row=row, column=0, sticky="w", pady=1)
            var = tk.StringVar()
            var.trace_add("write", lambda *_: self._refresh())
            self.vars[s.key] = var
            ttk.Entry(grid, textvariable=var, width=10, justify="right").grid(
                row=row, column=1, sticky="w")
            ttk.Label(grid, text=s.unit, foreground=QUIET, width=7).grid(
                row=row, column=2, sticky="w", padx=(4, 8))
            hint = ttk.Label(grid, text=s.note, foreground=QUIET, wraplength=380,
                             justify="left")
            hint.grid(row=row, column=3, sticky="w")
            self.hints[s.key] = hint
            row += 1

        buttons = ttk.Frame(self)
        buttons.pack(side="bottom", fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Apply to Game", command=self._apply).pack(side="left")
        ttk.Button(buttons, text="Restore shipped physics",
                   command=self._restore).pack(side="left", padx=6)
        self.state_label = ttk.Label(buttons, foreground=QUIET)
        self.state_label.pack(side="left", padx=8)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        manager = self.app.manager
        if self.loaded or manager is None:
            return

        def work():
            shipped = manager.shipped_physics()
            return shipped, {**shipped, **manager.user_physics()}

        def done(result):
            self.shipped, self.applied = result
            self.loaded = True
            self._show(self.applied)

        self.app.worker.submit(work, done, self.app.report_error)

    def _values(self) -> dict[str, str]:
        return {k: v.get().strip() for k, v in self.vars.items()}

    def _show(self, values: dict[str, str]) -> None:
        for key, var in self.vars.items():
            var.set(values.get(key, ""))
        self._refresh()

    def _refresh(self) -> None:
        if not self.loaded:
            return
        for s in gameconfig.PHYSICS:
            value, shipped = self.vars[s.key].get().strip(), self.shipped.get(s.key, "")
            if not _same(value, shipped):
                self.hints[s.key].configure(text=f"changed (shipped {shipped})",
                                            foreground=CHANGED)
            else:
                self.hints[s.key].configure(text=s.note, foreground=QUIET)
        values = self._values()
        installed = all(_same(values[k], self.applied.get(k, "")) for k in values)
        changed = sum(1 for k in values if not _same(values[k], self.shipped.get(k, "")))
        self.state_label.configure(
            text=("Installed" if installed else "Not applied yet")
                 + (f" - {changed} setting(s) differ from shipped" if changed else
                    " - shipped physics"),
            foreground=QUIET if installed else CHANGED)

    def _apply(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        values = self._values()
        try:
            gameconfig.validate_physics(values)
        except gameconfig.ConfigError as exc:
            messagebox.showerror("Physics", str(exc))
            return

        def work():
            path = manager.apply_physics(values)
            return path, {**self.shipped, **manager.user_physics()}

        def done(result):
            path, self.applied = result
            self._refresh()
            self.app.set_status("Physics settings written. Save to play them." if path else
                                "Physics match the shipped game; override removed.")

        self.app.worker.submit(work, done, self.app.report_error)

    def _restore(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return

        def work():
            manager.restore_physics()
            return dict(self.shipped)

        def done(values):
            self.applied = values
            self._show(values)
            self.app.set_status("Shipped physics restored.")

        self.app.worker.submit(work, done, self.app.report_error)
