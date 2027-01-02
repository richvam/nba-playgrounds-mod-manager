"""Jersey creator, on the Clothes tab of PG2: any name and number on a team's uniform."""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from nbapg import pg2_numbers, pg2jersey, pg2letters
from ui.importer import Picker, _labelled
from ui.values import QUIET

TITLE = "Jersey creator"
NOBODY = ""
VIEW = (250, 400)
HELP = ("Pick a team's uniform and a player, and check the name and number. The player gets it "
        "as his team uniform, home and away, and it goes in the closet with the team's shorts for "
        "anyone to wear. Nothing in the game is replaced.")


class PG2Jersey(ttk.Frame):
    """Also the base of PG1's page (`ui.jersey`), which changes what is below and the
    methods under "the game's own way"."""
    HELP, NUMBERS, KITS_WIDE = HELP, pg2_numbers.PRINTED, 40
    REMOVE = "Remove {}? It leaves the closet, and whoever has it as his uniform gets his own back."

    def __init__(self, parent, view):
        super().__init__(parent, padding=10)
        self.view = view
        self.loaded = False
        self.kits: dict[str, pg2jersey.Kit] = {}
        self.players: dict[str, object] = {}
        self.dressed: set[str] = set()      # owned players in closet clothes, by uid
        self.made: list[dict] = []
        self.photo = None
        self._due = None
        self._turn = 0

        left = ttk.LabelFrame(self, text="Uniform", padding=6)
        left.pack(side="left", fill="y")
        self.kit = Picker(left, self.draw_soon, height=20, width=self.KITS_WIDE)
        self.kit.pack(fill="both", expand=True)

        middle = ttk.Frame(self)
        middle.pack(side="left", fill="y", padx=(12, 0))
        box = ttk.LabelFrame(middle, text="Player", padding=6)
        box.pack(fill="both", expand=True)
        self.player = Picker(box, self.picked, height=9, width=34)
        self.player.pack(fill="both", expand=True)
        form = ttk.LabelFrame(middle, text="On the jersey", padding=6)
        form.pack(fill="x", pady=(8, 0))
        self.name, self.number = tk.StringVar(), tk.StringVar()
        row = ttk.Frame(form)
        row.pack(fill="x")
        for text, var, width in (("Name", self.name, 18), ("Number", self.number, 4)):
            ttk.Label(row, text=text).pack(side="left", padx=(0, 4))
            ttk.Entry(row, textvariable=var, width=width).pack(side="left", padx=(0, 10))
            var.trace_add("write", lambda *_: self.draw_soon())
        self.add_button = ttk.Button(form, text="Add to the game", command=self.add)
        self.add_button.pack(anchor="w", pady=(8, 0))
        mine = ttk.LabelFrame(middle, text="Jerseys you made", padding=6)
        mine.pack(fill="both", expand=True, pady=(8, 0))
        self.mine = tk.Listbox(mine, height=5, exportselection=False, activestyle="none")
        self.mine.pack(fill="both", expand=True)
        ttk.Button(mine, text="Remove", command=self.remove).pack(anchor="w", pady=(6, 0))

        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        row = ttk.Frame(right)
        row.pack(anchor="w")
        self.side = tk.StringVar(value="home")
        for value, text in (("home", "Home"), ("away", "Away")):
            ttk.Radiobutton(row, text=text, value=value, variable=self.side,
                            command=self.draw_soon).pack(side="left", padx=(0, 8))
        self.preview = ttk.Label(right)
        self.preview.pack(anchor="w", pady=6)
        self.note = ttk.Label(right, foreground=QUIET, wraplength=VIEW[0] * 2, justify="left",
                              text=self.HELP)
        self.note.pack(anchor="w")

    # ------------------------------------------------------------- showing

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        m = self.view.manager
        if m is None or self.loaded:
            return
        self.loaded = True

        def work():
            return self.read(m, self._progress("Looking through the uniforms"))

        def done(result):
            kits, players, self.dressed = result
            self.kits = {k.key: k for k in kits}
            self.players = {p.asset: p for p in players}
            self.kit.set_rows([(k.key, self.kit_label(k)) for k in kits])
            self.player.set_rows(self.nobody() + _labelled(
                [(p.asset, p.name, p.file_name) for p in players]))
            self.mine.delete(0, "end")
            self.made = self.jerseys(m)
            for r in self.made:
                team = self.kits[r["kit"]].label if r["kit"] in self.kits else "?"
                who = self.players.get(r["player"])
                self.mine.insert("end", f"{r['name']} #{r['number']}, {team} - "
                                        + (who.name if who else "closet only"))
            self.view.set_status(f"{len(kits)} team uniforms.")
            self.say()

        def failed(exc, detail=""):
            self.loaded = False
            self.view.report_error(exc, detail)
        self.view.set_status("Looking through the uniforms...")
        self.view.worker.submit(work, done, failed)

    def _progress(self, text: str):
        """For the worker: how far a slow first read is."""
        def report(done, total):
            self.view.worker.post(self.view.set_status,
                                  f"{text} (first time only)... {done * 100 // max(total, 1)}%")
        return report

    @property
    def uniform(self) -> pg2jersey.Kit | None:
        return self.kits.get(self.kit.chosen[0]) if self.kit.chosen else None

    @property
    def wearer(self) -> str:
        return self.player.chosen[0] if self.player.chosen else NOBODY

    def picked(self) -> None:
        """Another player: his own name and number, to change if need be."""
        p = self.players.get(self.wearer)
        if p is not None:
            index = re.match(r"\d{3}", p.file_name)
            self.name.set(pg2letters.last_name(p.name))
            self.number.set(self.NUMBERS.get(index[0], "") if index else "")
        self.say()
        self.draw_soon()

    def say(self) -> None:
        p = self.players.get(self.wearer)
        self.note.configure(text=(p and self.warning(p)) or self.HELP)

    def draw_soon(self) -> None:
        if self._due:
            self.after_cancel(self._due)
        self._due = self.after(500, self.draw)

    def draw(self) -> None:
        self._due = None
        m, kit, side, player = self.view.manager, self.uniform, self.side.get(), self.wearer
        name, number = self.name.get(), self.number.get()
        self._turn += 1
        if m is None or kit is None or not name.strip() or not number.strip():
            return
        turn = self._turn

        def work():
            if turn != self._turn:          # already out of date
                return None
            return self.show(m, kit, side, name, number, player,
                             self._progress("Learning the letters of every jersey"))

        def done(pictures):
            if pictures is None or turn != self._turn:
                return
            sheet = Image.new("RGB", (VIEW[0] * 2, VIEW[1]))
            for i, art in enumerate(pictures):
                sheet.paste(art, (i * VIEW[0], 0))
            self.photo = ImageTk.PhotoImage(sheet)
            self.preview.configure(image=self.photo)
            self.view.set_status(f"{kit.label}, {side}.")

        def failed(exc, detail=""):
            if turn == self._turn:
                self.view.set_status(str(exc))  # most often a name or number still being typed
        self.view.set_status("Drawing the jersey...")
        self.view.worker.submit(work, done, failed)

    # ------------------------------------------------------------- working on it

    def add(self) -> None:
        m, kit = self.view.manager, self.uniform
        name, number, player = self.name.get().strip(), self.number.get().strip(), self.wearer
        if m is None:
            return
        if kit is None:
            messagebox.showinfo(TITLE, "Pick a uniform first.")
            return
        try:
            pg2jersey.checked(name, number)
        except ValueError as exc:
            messagebox.showinfo(TITLE, str(exc))
            return
        who = self.players[player].name if player in self.players else ""
        if not self.allowed(player, who):
            return
        progress = self._progress("Learning the letters of every jersey")
        self.view.set_status(f"Making {name} #{number}...")
        self.make(m, kit, name, number, player, who, progress)

    def remove(self) -> None:
        picked, m = self.mine.curselection(), self.view.manager
        if not picked or m is None:
            return
        row = self.made[picked[0]]
        title = f"{row['name']} #{row['number']}"
        if messagebox.askyesno(TITLE, self.REMOVE.format(title)):
            self.view.run(lambda: self.drop(m, row),
                          f"{title} removed. Save to take it out of the game.")

    # ------------------------------------------------------------- the game's own way

    def read(self, m, progress):
        """(uniforms, players, who has closet clothes on). On the worker."""
        kits = m.kits(progress)
        try:
            dressed = {uid for uid, worn in m.outfits_worn().items() if worn}
        except (OSError, ValueError):
            dressed = set()                 # no save to read: nothing to warn about
        return kits, m.roster.players(), dressed

    def kit_label(self, kit) -> str:
        return f"{kit.label}  ({kit.colours})"

    def nobody(self) -> list[tuple[str, str]]:
        return [(NOBODY, "(nobody: closet only)")]

    def jerseys(self, m) -> list[dict]:
        return list(m.jerseys)

    def warning(self, player) -> str:
        return (f"{player.name} has clothes from the closet on, and they hide the uniform. Use "
                "Dress players, Back to the uniform, to have this one show."
                if player.uid in self.dressed else "")

    def show(self, m, kit, side, name, number, player, progress):
        return m.show_jersey(kit, side, name, number, *VIEW, progress)

    def allowed(self, player: str, who: str) -> bool:
        return True

    def make(self, m, kit, name, number, player, who, progress) -> None:
        self.view.run(lambda: m.add_jersey(kit, name, number, player, progress)["name"],
                      f"{{}} #{number} is in the closet" + (f" and is {who}'s uniform" if who else "")
                      + ". Save to have it in the game.")

    def drop(self, m, row: dict) -> None:
        m.remove_jersey(row["shirt"])
