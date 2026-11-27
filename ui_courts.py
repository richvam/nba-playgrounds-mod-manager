"""The Court filter the Textures and Models tabs share.

Picking a court narrows a list to the textures or meshes that court is built
from (see `nbapg.courts`). The membership is worked out from the game's maps
the first time it is needed - about twenty seconds after an install or a game
update, instantly after that - so the work runs on the app's worker and the
list refreshes when it is done.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from nbapg import courts

ALL = "All"


class CourtFilter:
    """A labelled combobox; `allows(asset)` says whether a row passes."""

    def __init__(self, parent, app, on_change):
        self.app = app
        self.on_change = on_change
        self.members: dict[str, frozenset[str]] | None = None
        self.loading = False
        ttk.Label(parent, text="Court").pack(side="left")
        self.var = tk.StringVar(value=ALL)
        self.box = ttk.Combobox(parent, textvariable=self.var, state="readonly", width=14,
                                values=[ALL, *courts.COURT_NAMES])
        self.box.pack(side="left", padx=(4, 12))
        self.box.bind("<<ComboboxSelected>>", lambda _e: self._picked())

    @property
    def court(self) -> str:
        return self.var.get()

    def allows(self, asset: str) -> bool:
        court = self.var.get()
        if court == ALL or self.members is None:
            return True
        return asset in self.members.get(court, frozenset())

    def _picked(self) -> None:
        if self.var.get() == ALL or self.members is not None:
            self.on_change()
            return
        manager = self.app.manager
        if manager is None or self.loading:
            return
        self.loading = True
        self.app.set_status("Working out which textures and meshes each court uses "
                            "(once per game install)...")

        def done(members):
            self.loading = False
            self.members = members
            self.on_change()

        def failed(exc, *rest):
            self.loading = False
            self.var.set(ALL)
            self.app.report_error(exc, *rest)

        self.app.worker.submit(manager.court_assets, done, failed)
