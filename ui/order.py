"""The list the Teams tab uses to set the order of a team's players.

Drag a player, or move the selected ones with the buttons. Nothing is staged
until "Use this order"; an order started on one team waits while another is
looked at.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ui import theme as ui_theme

QUIET = ui_theme.QUIET
CHANGED = ui_theme.CHANGED


class OrderBox(ttk.LabelFrame):
    """`on_apply(team, keys)` gets the new order; an empty list means the game's own."""

    def __init__(self, parent, on_apply, title="In the order the game shows them",
                 height: int = 8):
        super().__init__(parent, text=title, padding=8)
        self.on_apply = on_apply
        self.team = ""
        self.names: dict[str, str] = {}
        self.applied: list[str] = []
        self.shipped: list[str] = []
        self.ratings: dict[str, float] = {}
        self.keys: list[str] = []
        self.drafts: dict[str, list[str]] = {}
        self._dragged: int | None = None

        row = ttk.Frame(self)
        row.pack(side="bottom", fill="x", pady=(6, 0))
        middle = ttk.Frame(self)
        middle.pack(fill="both", expand=True)
        bar = ttk.Scrollbar(middle)
        self.list = tk.Listbox(middle, height=height, selectmode="extended",
                               exportselection=False, activestyle="none",
                               yscrollcommand=bar.set)
        bar.configure(command=self.list.yview)
        self.list.pack(side="left", fill="both", expand=True)
        bar.pack(side="left", fill="y")
        self.list.bind("<ButtonPress-1>", self._press, add="+")
        self.list.bind("<B1-Motion>", self._drag)
        self.list.bind("<Alt-Up>", lambda e: self.shift(-1))
        self.list.bind("<Alt-Down>", lambda e: self.shift(1))
        side = ttk.Frame(middle, padding=(8, 0, 0, 0))
        side.pack(side="left", fill="y")
        for text, command in (("To top", lambda: self.shift(-len(self.keys))),
                              ("Up", lambda: self.shift(-1)),
                              ("Down", lambda: self.shift(1)),
                              ("To bottom", lambda: self.shift(len(self.keys)))):
            ttk.Button(side, text=text, width=10, command=command).pack(pady=(0, 3))

        self.apply_button = ttk.Button(row, text="Use this order", command=self.apply)
        self.apply_button.pack(side="left")
        ttk.Button(row, text="A to Z", command=self.by_name).pack(side="left", padx=(6, 0))
        self.best_button = ttk.Button(row, text="Best first", command=self.by_rating)
        self.best_button.pack(side="left", padx=(6, 0))
        ttk.Button(row, text="Game's order", command=self.by_game).pack(side="left", padx=6)
        self.note = ttk.Label(row, foreground=QUIET)
        self.note.pack(side="left", padx=4)

    # ------------------------------------------------------------- content

    def set_team(self, team: str, players: list[tuple[str, str]], shipped: list[str],
                 ratings: dict[str, float] | None = None) -> None:
        """`players` as (key, name) in their current order; `shipped` is the game's order."""
        self.team = team
        self.names = dict(players)
        self.applied = [k for k, _ in players]
        self.shipped = list(shipped)
        self.ratings = dict(ratings or {})
        draft = self.drafts.get(team)
        if draft is not None and sorted(draft) != sorted(self.applied):
            draft = None                        # somebody joined or left since
        self.keys = list(draft or self.applied)
        self.best_button.configure(state="normal" if self.ratings else "disabled")
        self._fill()

    def forget_drafts(self) -> None:
        self.drafts.clear()

    def _fill(self, selected=()) -> None:
        top = self.list.yview()[0]
        self.list.delete(0, "end")
        for i, key in enumerate(self.keys):
            self.list.insert("end", f"{i + 1:>2}.  {self.names[key]}")
        self.list.yview_moveto(top)
        for i in selected:
            self.list.selection_set(i)
        if selected:
            self.list.see(min(selected))
        dirty = self.keys != self.applied
        if dirty:
            self.drafts[self.team] = list(self.keys)
        else:
            self.drafts.pop(self.team, None)
        self.apply_button.configure(state="normal" if dirty else "disabled")
        own = self.applied != self.shipped
        self.note.configure(text="not used yet" if dirty else "your own order" if own else "",
                            foreground=CHANGED if dirty or own else QUIET)

    # ------------------------------------------------------------- moving

    def shift(self, by: int) -> str:
        """Move the selected players together, keeping their order."""
        picked = list(self.list.curselection())
        if picked and by:
            by = max(-picked[0], min(by, len(self.keys) - 1 - picked[-1])) \
                if abs(by) < len(self.keys) else by
            moving = [self.keys[i] for i in picked]
            rest = [k for i, k in enumerate(self.keys) if i not in picked]
            if abs(by) >= len(self.keys):
                at = 0 if by < 0 else len(rest)
                self.keys = rest[:at] + moving + rest[at:]
                self._fill(range(at, at + len(moving)))
            elif by:
                places = [i + by for i in picked]
                for place, key in zip(places, moving):
                    rest.insert(place, key)
                self.keys = rest
                self._fill(places)
        return "break"

    def _press(self, event) -> None:
        plain = not event.state & 0x0005            # neither Shift nor Ctrl
        self._dragged = self.list.nearest(event.y) if plain and self.keys else None

    def _drag(self, event) -> str:
        """Carry one player to where the pointer is."""
        at = self._dragged
        if at is not None and self.keys:
            to = max(0, min(self.list.nearest(event.y), len(self.keys) - 1))
            if to != at:
                self.keys.insert(to, self.keys.pop(at))
                self._dragged = to
                self._fill([to])
            self.list.see(to)
        return "break"

    def by_name(self) -> None:
        self.keys.sort(key=lambda k: self.names[k].lower())
        self._fill()

    def by_rating(self) -> None:
        self.keys.sort(key=lambda k: (-self.ratings.get(k, 0), self.names[k].lower()))
        self._fill()

    def by_game(self) -> None:
        self.keys = list(self.shipped)
        self._fill()

    def apply(self) -> None:
        if self.team and self.keys != self.applied:
            keys = [] if self.keys == self.shipped else list(self.keys)
            self.drafts.pop(self.team, None)
            self.on_apply(self.team, keys)
