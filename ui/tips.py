"""Loading tips page - rewrite the 30 tips shown on the match loading screen.

The tips live in `NBDefaultContent`, beside the roster list and the campaign,
so they go into the mod pak and are staged until Save like other mods.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from nbapg import tips as tips_mod

from ui import theme as ui_theme

CHANGED = ui_theme.CHANGED
QUIET = ui_theme.QUIET


class TipsPage(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=10)
        self.app = app
        self.loaded = False
        self.shipped: list[str] = []
        self.current: list[str] = []      # what is applied
        self.draft: list[str] = []        # what the page shows

        ttk.Label(self, text="Loading tips", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(self, foreground=QUIET, wraplength=700, justify="left",
                  text="The game shows one of these 30 tips on each match loading "
                       "screen. Pick a tip, rewrite it, then Apply. Save to play it.").pack(
            anchor="w", pady=(2, 8))

        self.tree = ttk.Treeview(self, columns=("n", "tip"), show="headings", height=14,
                                 selectmode="browse")
        self.tree.heading("n", text="#")
        self.tree.heading("tip", text="Tip")
        self.tree.column("n", width=40, anchor="e", stretch=False)
        self.tree.column("tip", width=760)
        self.tree.tag_configure("changed", foreground=CHANGED)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show())

        edit = ttk.LabelFrame(self, text="Selected tip", padding=8)
        edit.pack(fill="x", pady=(8, 0))
        self.text = tk.Text(edit, height=3, wrap="word")
        self.text.pack(fill="x")
        self.text.bind("<KeyRelease>", lambda e: self._typed())
        row = ttk.Frame(edit)
        row.pack(fill="x", pady=(6, 0))
        self.shipped_label = ttk.Label(row, foreground=QUIET, wraplength=520, justify="left")
        self.shipped_label.pack(side="left", fill="x", expand=True)
        self.count_label = ttk.Label(row, foreground=QUIET)
        self.count_label.pack(side="right")
        ttk.Button(row, text="Shipped tip", command=self._reset_one).pack(side="right", padx=6)

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Apply", command=self._apply).pack(side="left")
        ttk.Button(buttons, text="Restore all shipped tips",
                   command=self._restore_all).pack(side="left", padx=6)
        self.state_label = ttk.Label(buttons, foreground=QUIET)
        self.state_label.pack(side="left", padx=8)

    # ------------------------------------------------------------- loading

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        manager = self.app.manager
        if manager is None or self.loaded:
            return

        def done(result):
            self.shipped, self.current = result
            self.draft = list(self.current)
            self.loaded = True
            self._fill()

        self.app.worker.submit(lambda: (manager.shipped_tips(), manager.loading_tips()),
                               done, self.app.report_error)

    def _fill(self) -> None:
        selected = self._index()
        self.tree.delete(*self.tree.get_children())
        for i, tip in enumerate(self.draft):
            tags = ("changed",) if tip != self.shipped[i] else ()
            self.tree.insert("", "end", iid=str(i), values=(i + 1, tip), tags=tags)
        target = str(selected if selected is not None else 0)
        if self.tree.exists(target):
            self.tree.selection_set(target)
        self._state()

    def _index(self) -> int | None:
        sel = self.tree.selection()
        return int(sel[0]) if sel else None

    def _show(self) -> None:
        i = self._index()
        if i is None:
            return
        self.text.delete("1.0", "end")
        self.text.insert("1.0", self.draft[i])
        self.shipped_label.configure(text=f"Shipped: {self.shipped[i]}")
        self._count()

    def _count(self) -> None:
        n = len(self.text.get("1.0", "end").strip())
        self.count_label.configure(text=f"{n}/{tips_mod.MAX_LENGTH}",
                                   foreground=CHANGED if n > tips_mod.MAX_LENGTH else QUIET)

    def _typed(self) -> None:
        i = self._index()
        if i is None:
            return
        text = " ".join(self.text.get("1.0", "end").split())
        self._count()
        if text:
            self.draft[i] = text
            self.tree.item(str(i), values=(i + 1, text),
                           tags=("changed",) if text != self.shipped[i] else ())
            self._state()

    def _reset_one(self) -> None:
        i = self._index()
        if i is None:
            return
        self.draft[i] = self.shipped[i]
        self._fill()
        self._show()

    def _state(self) -> None:
        changed = sum(1 for a, b in zip(self.draft, self.shipped) if a != b)
        pending = self.draft != self.current
        self.state_label.configure(
            text=f"{changed} tip(s) differ from shipped" + ("  -  not applied" if pending else ""),
            foreground=CHANGED if pending else QUIET)

    # ------------------------------------------------------------- actions

    def _apply(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        edits = {i: t for i, t in enumerate(self.draft) if t != self.shipped[i]}

        def done(count):
            self.loaded = False
            self.app.set_status(f"{count} loading tip(s) changed. Save to play it.")
            if hasattr(self.app, "refresh_mod_state"):
                self.app.refresh_mod_state()
            self.load()

        self.app.worker.submit(lambda: manager.set_loading_tips(edits), done,
                               self.app.report_error)

    def _restore_all(self) -> None:
        self.draft = list(self.shipped)
        self._fill()
        self._show()
        self._apply()
