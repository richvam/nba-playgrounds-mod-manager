"""Bring players, clothes and moves over from the other game.

One tab serves both games. A `Side` says how: `ToPG1` reads NBA 2K Playgrounds 2
and changes NBA Playgrounds, `ToPG2` does the reverse. The other game is only
ever read. Everything is an ordinary edit: Undo takes it back and Save puts it
in the game.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from PIL import ImageTk

from nbapg import crossmoves, gamepath, lookview, pg1look, pg2, pg2closet, pg2clothes, pg2look
from ui_values import CHANGED, QUIET

TITLE = "Import"
NEW, REPLACE = "new", "replace"
SOME, ALL = "some", "all"
BACKGROUND = "#222428"
CLOTH_NOTE = ("Loose cloth such as capes and scarves moves with the body here; its own swing "
              "does not come across.")


# --------------------------------------------------------------------------
# the two directions
# --------------------------------------------------------------------------

class Side:
    """What the pages need to know about the two games. Runs on the worker."""
    here = there = ""
    clothes = False

    def __init__(self, app):
        self.app = app
        self._games: dict[int, crossmoves.Game] = {}

    @property
    def manager(self):
        return self.app.manager

    def _game(self, archive) -> crossmoves.Game:
        if id(archive) not in self._games:
            self._games = {id(archive): crossmoves.Game(archive)}
        return self._games[id(archive)]

    def game_moves(self) -> crossmoves.Game:
        return self.manager.game_moves()


class ToPG1(Side):
    here, there = "NBA Playgrounds", "NBA 2K Playgrounds 2"
    clothes = True

    def __init__(self, app):
        super().__init__(app)
        self._archive = None
        self._root = None

    def source(self):
        root = pg2.resolve_pg2_root()
        if root is None:
            raise ValueError("NBA 2K Playgrounds 2 was not found. Switch to it at the top of "
                             "the window and choose its folder first.")
        if self._archive is None or self._root != root:
            if self._archive is not None:
                self._archive.close()
            self._archive, self._root = pg2.PG2Archive(root), root
            self._seen = None
        # Clothes the user added to PG2 are offered here as well.
        store = gamepath.app_data_dir() / "pg2" / "mods"
        state = store / "state.json"
        seen = state.stat().st_mtime_ns if state.is_file() else 0
        if self._seen != seen:
            files, self._made = pg2clothes.stored(store)
            self._wardrobe = pg2clothes.Wardrobe(self._archive, files) if files else self._archive
            self._seen = seen
        return self._wardrobe

    def source_moves(self) -> crossmoves.Game:
        return self._game(self.source())

    def source_players(self) -> list[tuple[str, str]]:
        return _labelled([(p.parameters, p.name, p.folder) for p in self.source().players()
                          if p.head_mesh and p.parameters])

    def players(self) -> list[tuple[str, str]]:
        return _labelled([(p.asset, p.name, _stem(p.asset)) for p in self.manager.players()])

    def look(self, player: str):
        archive = self.source()
        return pg2look.player_look(archive, player), pg2look.Painter(archive, 512)

    def dressed(self, asset: str, items: list[str]):
        """A PG1 player as they look now, with PG2 clothes on."""
        archive, m = self.source(), self.manager
        worn = m.imported_looks().get(asset, {}).get("recipe", {})
        painter = pg2closet.Painter(archive, m.read_effective)
        painter.two.limit = 512
        if worn.get("player"):
            look = pg2look.player_look(archive, worn["player"])
        else:
            look = pg1look.player_look(m.undressed, asset)
        chosen = [pg2look.read_item(archive, i) for i in items]
        return pg2closet.wear(archive, look, look, chosen)[0], painter

    def closet(self) -> list[tuple[str, str]]:
        archive = self.source()
        items = [pg2look.read_item(archive, a) for a in pg2look.item_assets(archive)]
        made = {r.asset: f"{r.name} (yours, {r.kind.lower()})" for r in self._made}
        names = _labelled([(i.asset, made.get(i.asset) or pg2look.item_name(i), _stem(i.asset))
                           for i in items])
        order = {i.asset: (pg2look.KINDS.index(i.kind), i.asset) for i in items}
        return sorted(names, key=lambda n: order[n[0]])

    def wear(self, asset: str, player: str, card: bool, progress) -> None:
        self.manager.wear_pg2_player(asset, self.source(), player, card=card, progress=progress)

    def put_on(self, asset: str, items: list[str], progress) -> None:
        self.manager.wear_pg2_player(asset, self.source(), items=items, progress=progress)

    def add(self, players: list[str], progress) -> None:
        m, archive = self.manager, self.source()
        try:
            for player in players:
                m.add_pg2_player(archive, player, apply=False, progress=progress)
        finally:
            m.rebuild_mod_pak()

    def worn(self) -> dict[str, str]:
        return {a: look.get("label") or "an imported look"
                for a, look in self.manager.imported_looks().items()}

    def take_off(self, asset: str) -> None:
        self.manager.take_off_look(asset)

    def changed(self) -> None:
        self.app.roster_tab.invalidate()
        self.app.teams_tab.invalidate()
        self.app.models_tab.invalidate()
        self.app.refresh_mod_state()


class ToPG2(Side):
    here, there = "NBA 2K Playgrounds 2", "NBA Playgrounds"

    @property
    def one(self):
        """PG1's manager, which the app opens at the start."""
        m = self.app.app.manager
        if m is None:
            raise ValueError("NBA Playgrounds is not open. Switch to it at the top of the "
                             "window and choose its folder first.")
        return m

    def source_moves(self) -> crossmoves.Game:
        return self.one.game_moves()

    def source_players(self) -> list[tuple[str, str]]:
        return _labelled([(p.asset, p.name, _stem(p.asset)) for p in self.one.players()])

    def players(self) -> list[tuple[str, str]]:
        return _labelled([(p.asset, p.name, _stem(p.asset))
                          for p in self.manager.roster.players()])

    def _read(self, player: str):
        """The player as they look in PG1 now, inherited parts as they were."""
        m = self.one
        return lambda a: m.read_effective(a) if a == player else m.undressed(a)

    def look(self, player: str):
        read = self._read(player)
        return pg1look.player_look(read, player), pg1look.Painter(read)

    def wear(self, asset: str, player: str, card: bool, progress) -> None:
        self.manager.wear_pg1_player(asset, self._read(player), player, card=card,
                                     progress=progress)

    def add(self, players: list[str], progress) -> None:
        with self.manager.grouped(f"Import {len(players)} player(s)"):
            for player in players:
                self.manager.add_pg1_player(self._read(player), player, progress=progress)

    def worn(self) -> dict[str, str]:
        return {a: row["label"] for a, row in self.manager.looks.items()}

    def take_off(self, asset: str) -> None:
        self.manager.take_off_look(asset)

    def changed(self) -> None:
        self.app.reload()


def _stem(asset: str) -> str:
    return asset.rsplit("/", 1)[-1].removesuffix(".uasset")


def _labelled(rows: list[tuple[str, str, str]]) -> list[tuple[str, str]]:
    """(key, name, file name) as (key, label); equal names also show the file name."""
    count: dict[str, int] = {}
    for _, name, _ in rows:
        count[name] = count.get(name, 0) + 1
    return sorted(((key, name if count[name] == 1 else f"{name}  [{stem}]")
                   for key, name, stem in rows), key=lambda r: r[1].lower())


# --------------------------------------------------------------------------
# widgets
# --------------------------------------------------------------------------

class Picker(ttk.Frame):
    """A searchable list. What is picked stays picked while the search changes."""

    def __init__(self, parent, on_change=None, many=False, height=8, width=34):
        super().__init__(parent)
        self.rows: list[tuple[str, str]] = []
        self.shown: list[str] = []
        self.chosen: list[str] = []
        self.many, self.on_change = many, on_change or (lambda: None)
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.fill())
        row = ttk.Frame(self)
        row.pack(fill="x", pady=(0, 3))
        ttk.Label(row, text="Search").pack(side="left")
        ttk.Entry(row, textvariable=self.search, width=16).pack(side="left", padx=(4, 0),
                                                              fill="x", expand=True)
        box = ttk.Frame(self)
        box.pack(fill="both", expand=True)
        self.list = tk.Listbox(box, height=height, width=width, exportselection=False,
                               activestyle="none", selectmode="multiple" if many else "browse")
        bar = ttk.Scrollbar(box, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=bar.set)
        self.list.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.list.bind("<<ListboxSelect>>", lambda e: self._picked())

    def set_rows(self, rows: list[tuple[str, str]]) -> None:
        self.rows = rows
        known = {k for k, _ in rows}
        self.chosen = [k for k in self.chosen if k in known]
        self.fill()

    def fill(self) -> None:
        needle, at = self.search.get().strip().lower(), self.list.yview()[0]
        rows = [r for r in self.rows if needle in r[1].lower()]
        self.shown = [k for k, _ in rows]
        self.list.delete(0, "end")
        self.list.insert("end", *(label for _, label in rows))
        for i, key in enumerate(self.shown):
            if key in self.chosen:
                self.list.selection_set(i)
        self.list.yview_moveto(at)

    def _picked(self) -> None:
        now = [self.shown[i] for i in self.list.curselection()]
        hidden = [k for k in self.chosen if k not in self.shown] if self.many else []
        self.chosen = hidden + now
        self.on_change()

    def pick(self, *keys: str) -> None:
        self.chosen = list(keys)
        self.fill()
        if keys and keys[-1] in self.shown:
            self.list.see(self.shown.index(keys[-1]))
        self.on_change()

    def label(self, key: str) -> str:
        return next((label for k, label in self.rows if k == key), key)


class Page(ttk.Frame):
    """Shared duties: run work with the buttons off, and show a picture."""

    def __init__(self, parent, tab):
        super().__init__(parent, padding=8)
        self.tab, self.side = tab, tab.side
        self.loaded = False
        self.buttons: list[ttk.Button] = []
        self._photo = None
        self._ask = 0

    def invalidate(self) -> None:
        self.loaded = False

    def button(self, parent, text, command) -> ttk.Button:
        b = ttk.Button(parent, text=text, command=command)
        self.buttons.append(b)
        return b

    def fetch(self, work, done) -> None:
        self.side.app.worker.submit(work, done, self.side.app.report_error)

    def run(self, work, said: str) -> None:
        """Do an edit on the worker, then refresh both the tab and the app."""
        app = self.side.app
        for b in self.buttons:
            b.state(["disabled"])

        def say(text):
            app.worker.post(app.set_status, text + "...")

        def finish():
            for b in self.buttons:
                b.state(["!disabled"])
            self.side.changed()
            self.tab.invalidate()
            self.tab.load()

        def done(notes):
            finish()
            text = said + "".join(f" {n}" for n in notes or ())
            app.worker.submit(lambda: text, app.set_status)      # after the tabs' own

        def failed(exc, detail=""):
            finish()
            app.report_error(exc, detail)
        app.worker.submit(lambda: work(say), done, failed)

    def draw(self, label: ttk.Label, make) -> None:
        """Show `make()`'s picture, unless something newer was asked for meanwhile."""
        self._ask += 1
        ask = self._ask
        label.configure(image="", text="Drawing...")

        def work():
            if ask != self._ask:
                return None
            try:
                return make()
            except Exception as exc:             # only the picture is lost
                return f"No picture: {exc}"

        def done(result):
            if result is None or ask != self._ask:
                return
            if isinstance(result, str):
                label.configure(image="", text=result)
                return
            self._photo = ImageTk.PhotoImage(result)
            label.configure(image=self._photo, text="")
        self.fetch(work, done)


# --------------------------------------------------------------------------
# players
# --------------------------------------------------------------------------

class PlayersPage(Page):
    def __init__(self, parent, tab):
        super().__init__(parent, tab)
        side = self.side
        left = ttk.LabelFrame(self, text=f"Players of {side.there}", padding=6)
        left.pack(side="left", fill="y")
        self.source = Picker(left, self.show, many=True, height=24)
        self.source.pack(fill="both", expand=True)
        ttk.Label(left, foreground=QUIET, text="Click to pick; pick several to add them all."
                  ).pack(anchor="w", pady=(4, 0))
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.header = ttk.Label(right, text="Pick a player.", font=("Segoe UI", 12, "bold"))
        self.header.pack(anchor="w")
        self.view = ttk.Label(right)
        self.view.pack(anchor="w", pady=6)
        box = ttk.LabelFrame(right, text=f"In {side.here}", padding=8)
        box.pack(fill="both", expand=True)
        self.mode = tk.StringVar(value=NEW)
        ttk.Radiobutton(box, variable=self.mode, value=NEW, command=self.show_mode,
                        text="Add as a new player, with their name, team and ratings").pack(
                            anchor="w")
        ttk.Radiobutton(box, variable=self.mode, value=REPLACE, command=self.show_mode,
                        text="Replace how someone looks. They keep their name, ratings and moves"
                        ).pack(anchor="w")
        self.target_box = ttk.Frame(box)
        self.target = Picker(self.target_box, self.show_mode, height=5, width=40)
        self.target.pack(side="left", fill="both", expand=True)
        more = ttk.Frame(self.target_box)
        more.pack(side="left", fill="y", padx=(10, 0))
        self.card = tk.BooleanVar(value=True)
        ttk.Checkbutton(more, text="Card pictures too", variable=self.card).pack(anchor="w")
        self.worn = ttk.Label(more, foreground=CHANGED, wraplength=220, justify="left")
        self.worn.pack(anchor="w", pady=6)
        self.off = self.button(more, "Give their own look back", self.take_off)
        row = ttk.Frame(box)
        row.pack(side="bottom", fill="x", pady=(8, 0))
        self.go = self.button(row, "Import", self.bring)
        self.go.pack(side="left")
        ttk.Label(row, foreground=QUIET, text=(
            "A new player can be removed again on the Roster tab.")
                  ).pack(side="left", padx=8)
        self.looks: dict[str, str] = {}
        self.show_mode()

    def load(self) -> None:
        if self.loaded:
            return
        self.loaded = True
        side = self.side

        def done(result):
            theirs, ours, self.looks = result
            self.source.set_rows(theirs)
            self.target.set_rows(ours)
            self.show_mode()
            side.app.set_status(f"{len(theirs)} players can be brought over from {side.there}.")
        self.fetch(lambda: (side.source_players(), side.players(), side.worn()), done)

    def show(self) -> None:
        picked = self.source.chosen
        self.header.configure(text=self.source.label(picked[-1]) if len(picked) == 1 else
                              f"{len(picked)} players picked" if picked else "Pick a player.")
        if picked:
            self.draw(self.view, lambda: lookview.picture(*self.side.look(picked[-1])))
        else:
            self._ask += 1
            self.view.configure(image="", text="")

    def show_mode(self) -> None:
        if self.mode.get() == NEW:
            self.target_box.pack_forget()
            return
        self.target_box.pack(fill="both", expand=True, pady=(6, 0))
        look = self.looks.get(self.target.chosen[0], "") if self.target.chosen else ""
        self.worn.configure(text=f"Now wears: {look}" if look else "")
        if look:
            self.off.pack(anchor="w")
        else:
            self.off.pack_forget()

    def bring(self) -> None:
        picked, side = list(self.source.chosen), self.side
        names = ", ".join(self.source.label(p) for p in picked[:4])
        if not picked:
            messagebox.showinfo(TITLE, "Pick a player to bring over first.")
        elif self.mode.get() == NEW:
            if len(picked) > 4 and not messagebox.askyesno(
                    TITLE, f"Add {len(picked)} players to {side.here}?"):
                return
            self.run(lambda say: side.add(picked, say),
                     f"{names if len(picked) < 5 else f'{len(picked)} players'} added. Save to "
                     "play it.")
        elif len(picked) != 1 or not self.target.chosen:
            messagebox.showinfo(TITLE, "Pick one player to bring over, and one whose look to "
                                       "replace.")
        else:
            target, card = self.target.chosen[0], self.card.get()
            self.run(lambda say: side.wear(target, picked[0], card, say),
                     f"{self.target.label(target)} now looks like {names}. Save to play it.")

    def take_off(self) -> None:
        target = self.target.chosen[0]
        self.run(lambda say: self.side.take_off(target),
                 f"{self.target.label(target)} has their own look back.")


# --------------------------------------------------------------------------
# clothes
# --------------------------------------------------------------------------

class ClothesPage(Page):
    def __init__(self, parent, tab):
        super().__init__(parent, tab)
        side = self.side
        left = ttk.LabelFrame(self, text=f"Clothes of {side.there}", padding=6)
        left.pack(side="left", fill="y")
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text="Kind").pack(side="left")
        self.kind = tk.StringVar(value="All")
        kinds = ttk.Combobox(row, textvariable=self.kind, state="readonly", width=14,
                             values=["All", *pg2look.KINDS])
        kinds.pack(side="left", padx=(4, 0))
        kinds.bind("<<ComboboxSelected>>", lambda e: self.fill())
        self.items = Picker(left, self.show, many=True, height=22)
        self.items.pack(fill="both", expand=True)
        ttk.Label(left, foreground=QUIET, wraplength=240, justify="left", text=(
            "Pick up to one for the chest, legs and feet each. An outfit is all three, often "
            "with a hat or mask.")).pack(anchor="w", pady=(4, 0))
        middle = ttk.LabelFrame(self, text=f"Player of {side.here}", padding=6)
        middle.pack(side="left", fill="y", padx=(12, 0))
        self.player = Picker(middle, self.show, height=24, width=28)
        self.player.pack(fill="both", expand=True)
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.header = ttk.Label(right, text="Pick clothes and a player.",
                                font=("Segoe UI", 12, "bold"), wraplength=560, justify="left")
        self.header.pack(anchor="w")
        self.view = ttk.Label(right)
        self.view.pack(anchor="w", pady=6)
        row = ttk.Frame(right)
        row.pack(fill="x")
        self.button(row, "Put on", self.put_on).pack(side="left")
        self.off = self.button(row, "Give their own look back", self.take_off)
        self.button(row, "Clear picks", lambda: self.items.pick()).pack(side="left", padx=6)
        ttk.Label(right, foreground=QUIET, wraplength=560, justify="left", text=(
            "The rest of the player's own clothes stay on. To dress someone brought over from "
            f"{side.there}, import them first, then pick them here. " + CLOTH_NOTE)
                  ).pack(anchor="w", pady=(8, 0))
        self.closet: list[tuple[str, str]] = []
        self.looks: dict[str, str] = {}

    def load(self) -> None:
        if self.loaded:
            return
        self.loaded = True
        side = self.side

        def done(result):
            self.closet, ours, self.looks = result
            self.player.set_rows(ours)
            self.fill()
            self.show()
            side.app.set_status(f"{len(self.closet)} pieces of clothing in {side.there}.")
        self.fetch(lambda: (self.closet or side.closet(), side.players(), side.worn()), done)

    def fill(self) -> None:
        kind = self.kind.get()
        self.items.set_rows([r for r in self.closet
                             if kind == "All" or r[1].startswith(kind) or r[0] in self.items.chosen])

    def show(self) -> None:
        items, player = list(self.items.chosen), self.player.chosen
        look = self.looks.get(player[0], "") if player else ""
        if look:
            self.off.pack(side="left", padx=6)
        else:
            self.off.pack_forget()
        if not items or not player:
            self._ask += 1
            self.view.configure(image="", text=f"Now wears: {look}" if look else "")
            self.header.configure(text="Pick clothes and a player.")
            return
        self.header.configure(text=f"{self.player.label(player[0])}: "
                              + ", ".join(self.items.label(i) for i in items))
        self.draw(self.view, lambda: lookview.picture(*self.side.dressed(player[0], items)))

    def put_on(self) -> None:
        items, player = list(self.items.chosen), list(self.player.chosen)
        if not items or not player:
            messagebox.showinfo(TITLE, "Pick clothes and a player first.")
            return
        self.run(lambda say: self.side.put_on(player[0], items, say),
                 f"{self.player.label(player[0])} is dressed. Save to play it.")

    def take_off(self) -> None:
        player = self.player.chosen[0]
        self.run(lambda say: self.side.take_off(player),
                 f"{self.player.label(player)} has their own look back.")


# --------------------------------------------------------------------------
# moves
# --------------------------------------------------------------------------

class MovesPage(Page):
    SIZE = 300

    def __init__(self, parent, tab):
        super().__init__(parent, tab)
        side = self.side
        self.moves: list[crossmoves.Move] = []
        self.ours: list[crossmoves.Move] = []
        self.names: dict[str, str] = {}
        self._film, self._timer = None, None

        left = ttk.LabelFrame(self, text=f"Moves of {side.there}", padding=6)
        left.pack(side="left", fill="both", expand=True)
        row = ttk.Frame(left)
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text="Search").pack(side="left")
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.fill())
        ttk.Entry(row, textvariable=self.search, width=16).pack(side="left", padx=(4, 8))
        self.kind = tk.StringVar(value="All")
        kinds = ttk.Combobox(row, textvariable=self.kind, state="readonly", width=22,
                             values=["All", *crossmoves.KINDS.values()])
        kinds.pack(side="left")
        kinds.bind("<<ComboboxSelected>>", lambda e: self.fill())
        self.fresh = tk.BooleanVar(value=True)
        ttk.Checkbutton(row, text=f"Not in {side.here}", variable=self.fresh,
                        command=self.fill).pack(side="left", padx=8)
        box = ttk.Frame(left)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("kind", "name", "when", "who"), show="headings",
                                 selectmode="browse", height=14)
        for col, text, width in (("kind", "Kind", 120), ("name", "Move", 190),
                                 ("when", "When it plays", 140), ("who", "Whose", 130)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, stretch=col != "kind")
        bar = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", lambda e: self.show())
        done = ttk.LabelFrame(left, text="Imported moves", padding=6)
        done.pack(fill="x", pady=(8, 0))
        self.done = ttk.Treeview(done, columns=("name", "for"), show="headings", height=5,
                                 selectmode="extended")
        self.done.heading("name", text="Move")
        self.done.heading("for", text="Who does it")
        self.done.column("name", width=200, stretch=False)
        self.done.column("for", width=340)
        self.done.pack(side="left", fill="both", expand=True)
        self.button(done, "Remove", self.remove).pack(side="left", anchor="n", padx=(6, 0))

        right = ttk.Frame(self)
        right.pack(side="left", fill="y", padx=(12, 0))
        self.header = ttk.Label(right, text="Pick a move.", font=("Segoe UI", 12, "bold"),
                                wraplength=330, justify="left")
        self.header.pack(anchor="w")
        self.canvas = tk.Canvas(right, width=self.SIZE, height=self.SIZE, background=BACKGROUND,
                                highlightthickness=0)
        self.canvas.pack(anchor="w", pady=6)
        box = ttk.LabelFrame(right, text=f"In {side.here}", padding=8)
        box.pack(fill="both", expand=True)
        self.mode = tk.StringVar(value=SOME)
        ttk.Radiobutton(box, text="Give it to the players picked here", variable=self.mode,
                        value=SOME, command=self.show_mode).pack(anchor="w")
        ttk.Radiobutton(box, text="Everyone does it, in place of another move",
                        variable=self.mode, value=ALL, command=self.show_mode).pack(anchor="w")
        self.some = ttk.Frame(box)
        self.players = Picker(self.some, many=True, height=8)
        self.players.pack(fill="both", expand=True)
        row = ttk.Frame(self.some)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="How often").pack(side="left")
        self.share = tk.StringVar(value="Often")
        ttk.Combobox(row, textvariable=self.share, state="readonly", width=16,
                     values=list(crossmoves.SHARES)).pack(side="left", padx=(4, 0))
        self.every = ttk.Frame(box)
        self.instead = Picker(self.every, height=8)
        self.instead.pack(fill="both", expand=True)
        self.button(box, "Import", self.bring).pack(side="bottom", anchor="w", pady=(8, 0))
        self.show_mode()

    def load(self) -> None:
        if self.loaded:
            return
        self.loaded = True
        side = self.side
        side.app.set_status("Reading both games' moves...")

        def work():
            theirs = self.moves or side.source_moves().moves()
            ours = self.ours or side.game_moves().moves()
            return theirs, ours, side.players(), side.manager.imported_moves()

        def done(result):
            self.moves, self.ours, players, rows = result
            self.players.set_rows(players)
            self.names = {_stem(k): label for k, label in players}
            self.done.delete(*self.done.get_children())
            for r in rows:
                self.done.insert("", "end", iid=r["id"], values=(r["label"], self._whose(r)))
            self.fill()
            side.app.set_status(f"{len(self.moves)} moves in {side.there}.")
        self.fetch(work, done)

    def _whose(self, row: dict) -> str:
        if "replaces" in row:
            return f"Everyone, in place of {_stem(row['replaces'])}"
        names = [self.names.get(_stem(p), _stem(p)) for p in row["players"]]
        often = next((k for k, v in crossmoves.SHARES.items() if v == row["share"]), "")
        return ", ".join(names) + (f" ({often.lower()})" if often else "")

    def fill(self) -> None:
        needle, kind = self.search.get().strip().lower(), self.kind.get()
        have = {m.name.lower() for m in self.ours} if self.fresh.get() else set()
        keep = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        for i, m in enumerate(self.moves):
            who = ", ".join(pg2.pretty_name(p) for p in m.players) or (
                "Anyone" if m.common else "Unused")
            if m.name.lower() in have or kind not in ("All", crossmoves.KINDS[m.kind]) \
                    or needle not in f"{m.name} {who}".lower():
                continue
            self.tree.insert("", "end", iid=str(i), values=(
                crossmoves.KINDS[m.kind], m.name, crossmoves.situation(m.kind, m.row), who))
        self.tree.selection_set([k for k in keep if self.tree.exists(k)])

    def current(self) -> crossmoves.Move | None:
        picked = self.tree.selection()
        return self.moves[int(picked[0])] if picked else None

    def show_mode(self) -> None:
        some = self.mode.get() == SOME
        (self.every if some else self.some).pack_forget()
        (self.some if some else self.every).pack(fill="both", expand=True, pady=(6, 0))

    def show(self) -> None:
        move = self.current()
        self.stop()
        if move is None:
            return
        self.header.configure(text=move.name)
        alike = [m for m in self.ours if m.kind == move.kind and m.common]
        alike.sort(key=lambda m: (crossmoves.situation(m.kind, m.row)
                                  != crossmoves.situation(move.kind, move.row), m.name))
        self.instead.set_rows([(m.key, f"{m.name}  ({crossmoves.situation(m.kind, m.row)})")
                               for m in alike])
        self._ask += 1
        ask = self._ask

        def work():
            try:
                return lookview.figure(self.side.source_moves(), move) \
                    if ask == self._ask else None
            except (crossmoves.CrossError, KeyError, ValueError):
                return None                     # it can still be imported

        def done(film):
            if film is not None and ask == self._ask:
                self._film = film
                self._play(0)
        self.fetch(work, done)

    def stop(self) -> None:
        if self._timer is not None:
            self.after_cancel(self._timer)
        self._timer = self._film = None
        self.canvas.delete("all")

    def _play(self, frame: int) -> None:
        self._timer = None
        if self._film is None or not self.winfo_viewable():
            return
        points, length = self._film
        self.canvas.delete("all")
        for i, limb in enumerate(points[frame] * self.SIZE):
            colour = ("#e8e8e8", "#ffb74d", "#4fc3f7", "#ffb74d", "#4fc3f7")[i]
            self.canvas.create_line(*limb.reshape(-1).tolist(), fill=colour, width=4,
                                    capstyle="round", joinstyle="round")
        x, y = points[frame][0][-1] * self.SIZE
        self.canvas.create_oval(x - 8, y - 14, x + 8, y + 4, fill="#e8e8e8", outline="")
        pause = 500 if frame == len(points) - 1 else 0
        self._timer = self.after(max(15, int(1000 * length / len(points))) + pause, self._play,
                                 (frame + 1) % len(points))

    def bring(self) -> None:
        move, side = self.current(), self.side
        players, instead = list(self.players.chosen), self.instead.chosen
        if move is None:
            messagebox.showinfo(TITLE, "Pick a move first.")
        elif self.mode.get() == SOME:
            if not players:
                messagebox.showinfo(TITLE, "Pick the players who should do it.")
                return
            share = crossmoves.SHARES[self.share.get()]
            self.run(lambda say: side.manager.import_move(side.source_moves(), move, players,
                                                          share),
                     f"{move.name} given to {len(players)} player(s). Save to play it.")
        elif not instead:
            messagebox.showinfo(TITLE, "Pick the move it should replace.")
        else:
            old = next(m for m in self.ours if m.key == instead[0] and m.kind == move.kind)
            self.run(lambda say: side.manager.import_move(side.source_moves(), move,
                                                          instead_of=old),
                     f"{move.name} now plays in place of {old.name}. Save to play it.")

    def remove(self) -> None:
        picked = self.done.selection()
        if picked:
            self.run(lambda say: [self.side.manager.remove_move(i) for i in picked] and None,
                     f"{len(picked)} imported move(s) removed.")


# --------------------------------------------------------------------------
# the tab
# --------------------------------------------------------------------------

class ImportTab(ttk.Frame):
    def __init__(self, parent, side: Side):
        super().__init__(parent, padding=4)
        self.side = side
        self.book = ttk.Notebook(self)
        self.book.pack(fill="both", expand=True)
        self.players = PlayersPage(self.book, self)
        self.clothes = ClothesPage(self.book, self) if side.clothes else None
        self.moves = MovesPage(self.book, self)
        self.pages = {"Players": self.players, "Clothes": self.clothes, "Moves": self.moves}
        self.pages = {k: p for k, p in self.pages.items() if p is not None}
        for text, page in self.pages.items():
            self.book.add(page, text=f"  {text}  ")
        self.book.bind("<<NotebookTabChanged>>", lambda e: self.load())

    def invalidate(self) -> None:
        for page in self.pages.values():
            page.invalidate()

    def load(self) -> None:
        if self.side.manager is not None and self.winfo_viewable():
            self.book.nametowidget(self.book.select()).load()
