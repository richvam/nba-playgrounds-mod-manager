"""PG2's "Dress players" tab: put clothes from the closet on the players you own.

It fills in the same list the game's own Customize screen does, in the save file.
Like every edit it is staged: Undo takes it back and Save writes it.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from nbapg import lookview, pg2look, pg2manager, pg2save
from ui.importer import Page, Picker, Side, _labelled, _stem
from ui.values import QUIET

TITLE = "Dress players"
UNIFORM = "the uniform"


class Dress(Side):
    here = there = "NBA 2K Playgrounds 2"

    def changed(self) -> None:
        self.app.reload()

    def read(self):
        """Everything the page shows: closet and owned players, by name, and who wears what."""
        m = self.manager
        closet, worn = m.closet(), m.outfits_worn()
        rank = {k: i for i, k in enumerate(pg2look.KINDS)}
        items = sorted(((uid, g.name) for uid, g in closet.items()),
                       key=lambda r: (rank[closet[r[0]].item.kind], r[1]))
        names = {p.uid: p.name for p in m.roster.players()}
        items = [(uid, name + self._rule(closet[uid], names)) for uid, name in items]
        owned = [p for p in m.roster.players() if p.uid in worn]
        players = _labelled([(p.uid, p.name, _stem(p.asset)) for p in owned])
        return (items, players, worn, {p.uid: p.asset for p in owned}, closet,
                m.experience())

    @staticmethod
    def _rule(g, names) -> str:
        if g.only:
            return f" - {names.get(g.only[0], g.only[0])} only"
        return f" - {pg2save.LEVEL_NAMES[g.level - 1].lower()}" if g.level > 1 else ""


class PG2Dress(Page):
    def __init__(self, parent, view):
        self.side = Dress(view)
        super().__init__(parent, self)          # it is its own tab: see `Page`
        self.names: dict[str, str] = {}
        self.xp: dict[str, int] = {}
        self.closet: dict = {}
        self.worn: dict[str, list[str]] = {}
        self.assets: dict[str, str] = {}
        self.items_all: list[tuple[str, str]] = []
        self.players_all: list[tuple[str, str]] = []

        left = ttk.LabelFrame(self, text="Players you own", padding=6)
        left.pack(side="left", fill="y")
        self.dressed_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(left, text="Only those in other clothes", variable=self.dressed_only,
                        command=self.fill).pack(anchor="w", pady=(0, 4))
        self.players = Picker(left, self.show, many=True, height=22, width=34)
        self.players.pack(fill="both", expand=True)
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Pick all listed",
                   command=lambda: self.players.pick(*self.players.shown)).pack(side="left")
        ttk.Button(row, text="Clear", command=lambda: self.players.pick()).pack(side="left",
                                                                                padx=6)

        middle = ttk.LabelFrame(self, text="Closet", padding=6)
        middle.pack(side="left", fill="y", padx=(12, 0))
        row = ttk.Frame(middle)
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text="Kind").pack(side="left")
        self.kind = tk.StringVar(value="All")
        kinds = ttk.Combobox(row, textvariable=self.kind, state="readonly", width=14,
                             values=["All", *pg2look.KINDS])
        kinds.pack(side="left", padx=(4, 0))
        kinds.bind("<<ComboboxSelected>>", lambda e: self.fill())
        self.items = Picker(middle, self.show, many=True, height=22, width=34)
        self.items.pack(fill="both", expand=True)
        row = ttk.Frame(middle)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Clear", command=lambda: self.items.pick()).pack(side="left")

        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.header = ttk.Label(right, text="Pick a player.", font=("Segoe UI", 12, "bold"),
                                wraplength=560, justify="left")
        self.header.pack(anchor="w")
        self.now = ttk.Label(right, foreground=QUIET, wraplength=560, justify="left")
        self.now.pack(anchor="w")
        self.view = ttk.Label(right)
        self.view.pack(anchor="w", pady=6)
        row = ttk.Frame(right)
        row.pack(fill="x")
        self.button(row, "Put on", self.put_on).pack(side="left")
        self.button(row, "Back to the uniform", self.take_off).pack(side="left", padx=6)
        ttk.Label(right, foreground=QUIET, wraplength=560, justify="left", text=(
            "Pick up to one piece each for the chest, legs and feet. An outfit is all three, "
            "often with a hat or mask. It takes the place of what is there; the rest stays on. "
            "Pick several players to dress them all alike.\n"
            "Save puts it in your save file, after a backup. A piece you had not unlocked is "
            "unlocked with it. You can still change clothes in the game, under Cards "
            "Collection > Customize. Some pieces are for one player, or need a silver or gold "
            "one, as in the game.")).pack(anchor="w", pady=(8, 0))

    def load(self) -> None:
        if self.loaded or self.side.manager is None:
            return
        self.loaded = True
        app = self.side.app
        app.set_status("Reading the closet...")

        def done(result):
            self.items_all, self.players_all, self.worn, self.assets, self.closet, \
                self.xp = result
            self.names = dict(self.items_all)
            self.fill()
            self.show()
            app.set_status(
                f"{len(self.items_all)} pieces of clothing, {len(self.players_all)} players."
                if self.players_all else
                "There is no PG2 save with players in it yet: start the game once.")

        def failed(exc, detail=""):
            self.loaded = False
            app.report_error(exc, detail)
        app.worker.submit(self.side.read, done, failed)

    def fill(self) -> None:
        kind = self.kind.get()
        self.items.set_rows([r for r in self.items_all if kind == "All"
                             or self.closet[r[0]].item.kind == kind or r[0] in self.items.chosen])
        self.players.set_rows([r for r in self.players_all if not self.dressed_only.get()
                               or self.worn[r[0]] or r[0] in self.players.chosen])

    def _said(self, items) -> str:
        return ", ".join(self.names.get(i, i) for i in items) or UNIFORM

    def show(self) -> None:
        """The first picked player, in what they would wear."""
        players, items = self.players.chosen, list(self.items.chosen)
        if not players:
            self._ask += 1
            self.header.configure(text="Pick a player.")
            self.now.configure(text="")
            self.view.configure(image="", text="")
            return
        first, m = players[0], self.side.manager
        worn = self.worn.get(first, [])
        more = f" and {len(players) - 1} more" if len(players) > 1 else ""
        self.header.configure(text=f"{self.players.label(first)}{more}")
        self.now.configure(text=f"Now wears: {self._said(worn)}")
        try:
            wear = m.with_clothes(worn, items, self.closet) if items else worn
            why = m.cannot_wear(first, items, self.closet, self.xp)
        except pg2manager.PG2ManagerError as exc:
            why = str(exc)
        if why:
            self._ask += 1
            self.view.configure(image="", text=why)
            return
        self.draw(self.view, lambda: lookview.picture(*m.dressed(self.assets[first], wear)))

    def _who(self, players) -> str:
        return self.players.label(players[0]) if len(players) == 1 else f"{len(players)} players"

    def put_on(self) -> None:
        players, items = list(self.players.chosen), list(self.items.chosen)
        if not players or not items:
            messagebox.showinfo(TITLE, "Pick a player and some clothes first.")
            return
        self.run(lambda say: self.side.manager.dress(players, items) and None,
                 f"{self._who(players)}: {self._said(items)}. Save to play it.")

    def take_off(self) -> None:
        players = list(self.players.chosen)
        if not players:
            messagebox.showinfo(TITLE, "Pick a player first.")
            return
        self.run(lambda say: self.side.manager.dress(players, []) and None,
                 f"{self._who(players)}: back to {UNIFORM}. Save to play it.")
