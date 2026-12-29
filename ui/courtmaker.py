"""The Courts tab: add courts to a game, bring them over, and edit them.

One tab serves both games. A court is a draft here until "Keep this court",
which builds it and stages it like any other edit: Undo takes it back and Save
puts it in the game.
"""

from __future__ import annotations

import copy
import re
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageTk

from nbapg import courtedit, courtstore, courtview
from ui.importer import Picker
from ui.values import CHANGED, QUIET

TITLE = "Courts"
FILES = [("Court file", "*" + courtstore.SHARE)]
PICTURES = [("Images", "*.png *.tga *.bmp *.jpg *.jpeg"), ("All files", "*.*")]
SIZE = (720, 405)
AS_IS = "As the court has it"
PIECES = "One of NBA 2K Playgrounds 2's..."
PICKED = {1: "NBA Playgrounds", 2: "NBA 2K Playgrounds 2"}


def hex_of(colour) -> str:
    return "#%02x%02x%02x" % tuple(int(c) for c in colour)


class CourtsTab(ttk.Frame):
    """`game` is 1 or 2. `host` has `manager`, `worker`, `set_status` and
    `report_error`; `changed()` is called after an edit."""

    def __init__(self, parent, host, game: int, changed):
        super().__init__(parent, padding=8)
        self.host, self.game, self.changed = host, game, changed
        self.loaded = False
        self.games: courtstore.Games | None = None
        self.draft: courtstore.Court | None = None
        self.bases: list[courtstore.Base] = []
        self.pieces: dict[str, list[courtedit.Piece]] = {}
        self._photo = self._view = None
        self._view_key = None
        self._ask = 0
        self.buttons: list[ttk.Button] = []

        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        box = ttk.LabelFrame(left, text="Courts you added", padding=6)
        box.pack(fill="both", expand=True)
        self.list = tk.Listbox(box, height=14, width=30, exportselection=False, activestyle="none")
        self.list.pack(fill="both", expand=True)
        self.list.bind("<<ListboxSelect>>", lambda e: self.pick())
        for text, command in (("New court...", self.new), (f"Bring over from {PICKED[3 - game]}...", self.bring),
                              ("Load a court file...", self.load_file), ("Share as a file...", self.share),
                              ("Remove", self.remove)):
            self._button(box, text, command).pack(fill="x", pady=(4, 0))
        ttk.Label(left, foreground=QUIET, wraplength=230, justify="left", text=(
            "Added courts stand after the game's own when you choose a court for an exhibition "
            "match. The game's own courts are never changed.")).pack(anchor="w", pady=(8, 0))

        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        top = ttk.Frame(right)
        top.pack(fill="x")
        ttk.Label(top, text="Name").pack(side="left")
        self.name = tk.StringVar()
        self.name_box = ttk.Entry(top, textvariable=self.name, width=30)
        self.name_box.pack(side="left", padx=(4, 12))
        self.start = ttk.Label(top, foreground=QUIET, text="Pick a court, or make a new one.")
        self.start.pack(side="left")
        self.picture = ttk.Label(right)
        self.picture.pack(anchor="w", pady=(6, 2))
        row = ttk.Frame(right)
        row.pack(fill="x")
        self.angle = tk.StringVar(value="Game")
        for name in courtview.VIEWS:
            ttk.Radiobutton(row, text=name, value=name, variable=self.angle,
                            command=self.draw).pack(side="left", padx=(0, 10))
        ttk.Label(row, foreground=QUIET, text="The hoops and the crowd are not drawn here."
                  ).pack(side="left")

        grid = ttk.LabelFrame(right, text="Court editor", padding=6)
        grid.pack(fill="x", pady=(6, 0))
        self.rows: dict[str, tuple] = {}
        for i, choice in enumerate(courtedit.CHOICES):
            r, c = divmod(i, 2)
            cell = ttk.Frame(grid)
            cell.grid(row=r, column=c, sticky="ew", padx=(0, 16), pady=1)
            grid.columnconfigure(c, weight=1)
            ttk.Label(cell, text=courtedit.LABELS[choice], width=16).pack(side="left")
            now = ttk.Label(cell, text=AS_IS, width=30)
            now.pack(side="left")
            button = ttk.Menubutton(cell, text="Change")
            menu = tk.Menu(button, tearoff=False)
            menu.add_command(label=PIECES, command=lambda k=choice: self.choose(k))
            if choice not in courtedit.PG2_ONLY:
                menu.add_command(label="A colour...", command=lambda k=choice: self.colour(k))
                if choice != courtedit.LINES:
                    menu.add_command(label="My own picture...", command=lambda k=choice: self.own(k))
            menu.add_separator()
            menu.add_command(label=AS_IS, command=lambda k=choice: self.set(k, None))
            button.configure(menu=menu)
            button.pack(side="left", padx=(3, 0))
            self.rows[choice] = (now, button, menu)
        row = ttk.Frame(right)
        row.pack(fill="x", pady=(6, 0))
        self.snow = tk.BooleanVar()
        self.snow_box = ttk.Checkbutton(row, text="Falling snow", variable=self.snow, command=self._snow)
        self.snow_box.pack(side="left")
        self._button(row, "Keep this court", self.keep).pack(side="left", padx=(16, 0))
        self.note = ttk.Label(right, foreground=CHANGED, wraplength=760, justify="left")
        self.note.pack(anchor="w", pady=(4, 0))
        self._states()

    # ------------------------------------------------------------------ plumbing

    @property
    def manager(self):
        return self.host.manager

    def _button(self, parent, text, command) -> ttk.Button:
        b = ttk.Button(parent, text=text, command=command)
        self.buttons.append(b)
        return b

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        if self.loaded or self.manager is None:
            return
        self.loaded = True

        def work():
            if self.games is None:
                self.games = courtstore.Games.open()
            two = self.games.sources[2]
            return self.games.all_bases(), {c: courtedit.pieces(two.archive, c)
                                            for c in courtedit.CHOICES} if two else {}

        def done(result):
            self.bases, self.pieces = result
            self.fill()
        self.host.worker.submit(work, done, self.host.report_error)

    def fill(self) -> None:
        courts = list(self.manager.courts)
        self.list.delete(0, "end")
        self.list.insert("end", *(c.name for c in courts))
        stems = [c.stem for c in courts]
        if self.draft is not None and self.draft.stem in stems:
            self.list.selection_set(stems.index(self.draft.stem))
        self.host.set_status(f"{len(courts)} added court(s)." if courts else
                             "No added courts yet. Make one with New court.")

    def pick(self) -> None:
        at = self.list.curselection()
        if at:
            self.show(copy.deepcopy(self.manager.courts.courts[at[0]]))

    def base_name(self, key: str) -> str:
        base = next((b for b in self.bases if b.key == key), None)
        if base is None:
            return "a court this computer does not have"
        return base.name if not base.game else f"{base.name} ({PICKED[base.game]})"

    def show(self, court: courtstore.Court | None) -> None:
        self.draft = court
        self.name.set(court.name if court else "")
        self.snow.set(bool(court and court.snow))
        self.start.configure(text=f"Starts from {self.base_name(court.base)}" if court else
                             "Pick a court, or make a new one.")
        self._states()
        self.draw()

    def _states(self) -> None:
        court, two = self.draft, bool(self.games and self.games.sources[2])
        for choice, (now, button, menu) in self.rows.items():
            only = choice in courtedit.PG2_ONLY and self.game == 1
            seats = choice != courtedit.CROWD or bool(court and courtstore.seats(court.base))
            pick = (court.edit if court else {}).get(choice)
            now.configure(text="Only in 2K Playgrounds 2" if only else
                          "Only on the Court Editor street" if court and not seats else self._said(choice, pick))
            usable = court is not None and not only and seats
            button.state(["!disabled" if usable else "disabled"])
            menu.entryconfigure(PIECES, state="normal" if two else "disabled")
        self.snow_box.state(["!disabled" if court else "disabled"])
        self.name_box.state(["!disabled" if court else "disabled"])

    def _said(self, choice: str, pick: dict | None) -> str:
        if not pick:
            return "White, over the new floor" if choice == courtedit.LINES and self.draft \
                and courtedit.hides_lines(self.draft.edit) else AS_IS
        if "colour" in pick:
            return f"Colour {pick['colour']}"
        if "picture" in pick:
            return "Your picture"
        return next((p.name for p in self.pieces.get(choice, ()) if p.id == pick["piece"]), pick["piece"])[:26]

    # ------------------------------------------------------------------ preview

    def draw(self) -> None:
        self._ask += 1
        ask, court, angle = self._ask, copy.deepcopy(self.draft), self.angle.get()
        self.picture.configure(image="", text="Drawing the court..." if court else "")
        self.note.configure(text="")
        if court is None:
            return

        def say(done, total, text):
            self.host.worker.post(self.host.set_status, f"{text} the court... {done * 100 // max(total, 1)}%")

        def work():
            if ask != self._ask:
                return None
            key = (court.base, repr(sorted(court.edit.items())))
            try:
                if self._view_key != key:
                    self._view, self._view_key = None, None
                    design = self.manager.courts.design(court, self.games, 2048, say)
                    self._notes = list(design.notes)
                    self._view, self._view_key = courtview.View(design), key
                return self._view.draw(courtview.VIEWS[angle], *SIZE)
            except (ValueError, KeyError, OSError) as exc:      # only the picture is lost
                return f"No picture: {exc}"

        def done(result):
            if result is None or ask != self._ask:
                return
            if isinstance(result, str):
                self.picture.configure(image="", text=result)
                return
            self._photo = ImageTk.PhotoImage(result)
            self.picture.configure(image=self._photo, text="")
            other = court.base[:1] == str(3 - self.game)
            self.note.configure(text="Brought over from the other game. Moving figures stay behind."
                                if other and self._notes else "")
            self.host.set_status(court.name)
        self.host.worker.submit(work, done, self.host.report_error)

    # ------------------------------------------------------------------ the editor

    def set(self, choice: str, pick: dict | None) -> None:
        if self.draft is None:
            return
        self.draft.edit.pop(choice, None)
        if pick:
            self.draft.edit[choice] = pick
        self._states()
        if choice != courtedit.HOOP:
            self.draw()

    def _snow(self) -> None:
        if self.draft is not None:
            self.draft.snow = self.snow.get()

    def colour(self, choice: str) -> None:
        now = self.draft.edit.get(choice, {}).get("colour", "#ffffff")
        picked = colorchooser.askcolor(now, parent=self, title=courtedit.LABELS[choice])[1]
        if picked:
            self.set(choice, {"colour": picked.lower()})

    def own(self, choice: str) -> None:
        path = filedialog.askopenfilename(parent=self, title=f"A picture for: {courtedit.LABELS[choice]}",
                                          filetypes=PICTURES)
        if not path:
            return
        try:
            with Image.open(path) as image:
                image.load()
                digest = self.manager.courts.add_picture(image)
        except (OSError, ValueError) as exc:
            messagebox.showerror(TITLE, f"That picture cannot be read:\n{exc}", parent=self)
            return
        self.set(choice, {"picture": digest})

    def choose(self, choice: str) -> None:
        PieceDialog(self, choice, self.pieces[choice])

    # ------------------------------------------------------------------ courts

    def new(self) -> None:
        if not self.bases:
            return
        rows = [(b.key, b.name if not b.game else f"{b.name}  ({PICKED[b.game]})") for b in self.bases]
        dialog = BaseDialog(self, "New court", "Start from", rows)
        if dialog.picked:
            base = next(b for b in self.bases if b.key == dialog.picked[0])
            name = base.name if base.game != self.game else f"{base.name} 2"
            self.list.selection_clear(0, "end")
            self.show(self.manager.courts.new(name, base.key))
            self.host.set_status("Change what you like, then press Keep this court.")

    def bring(self) -> None:
        missing = self.games.missing(self.game) if self.games else []
        have = {c.base for c in self.manager.courts}
        rows = [(b.key, b.name + ("  (added)" if b.key in have else "")) for b in missing]
        if not rows:
            messagebox.showinfo(TITLE, f"{PICKED[3 - self.game]} was not found, so there is nothing to bring over.",
                                parent=self)
            return
        dialog = BaseDialog(self, "Bring courts over", f"Courts only {PICKED[3 - self.game]} has", rows, many=True)
        if dialog.picked:
            self._keep([self.manager.courts.new(next(b.name for b in missing if b.key == k), k)
                        for k in dialog.picked])

    def keep(self) -> None:
        court = self.draft
        if court is None:
            messagebox.showinfo(TITLE, "Pick a court, or make a new one, first.", parent=self)
            return
        name = " ".join(self.name.get().split())
        if not name or len(name) > 40:
            messagebox.showinfo(TITLE, "Give the court a name of up to 40 characters.", parent=self)
            return
        court.name = name
        self._keep([court])

    def _keep(self, courts: list) -> None:
        """Build and stage. New ones get their numbers one after another."""
        store, manager = self.manager.courts, self.manager
        for b in self.buttons:
            b.state(["disabled"])

        def work():
            kept = []
            for i, court in enumerate(courts):
                def say(done, total, text, name=court.name, n=i):
                    self.host.worker.post(self.host.set_status, f"{text} {name} ({n + 1} of {len(courts)})... "
                                          f"{done * 100 // max(total, 1)}%")
                say(0, 1, "Building")
                if court.stem not in [c.stem for c in store]:
                    court = store.new(court.name, court.base, court.edit, court.snow)
                manager.put_court(court, self.games, say)
                kept.append(court)
            return kept

        def finish():
            for b in self.buttons:
                b.state(["!disabled"])
            self.changed()
            self.fill()

        def done(kept):
            self.draft = copy.deepcopy(kept[-1])
            finish()
            self.show(self.draft)
            text = f"{', '.join(c.name for c in kept)} added. Save to play there."
            self.host.worker.submit(lambda: text, self.host.set_status)

        def failed(exc, detail=""):
            finish()
            self.host.report_error(exc, detail)
        self.host.worker.submit(work, done, failed)

    def remove(self) -> None:
        at = self.list.curselection()
        if not at:
            messagebox.showinfo(TITLE, "Pick a court you added first.", parent=self)
            return
        court = self.manager.courts.courts[at[0]]
        if not messagebox.askyesno(TITLE, f"Remove {court.name}? Undo brings it back.", parent=self):
            return

        def done(_):
            self.changed()
            self.show(None)
            self.fill()
            self.host.set_status(f"{court.name} removed. Save to update the game.")
        self.host.worker.submit(lambda: self.manager.remove_court(court.stem), done, self.host.report_error)

    # ------------------------------------------------------------------ files

    def share(self) -> None:
        at = self.list.curselection()
        if not at:
            messagebox.showinfo(TITLE, "Pick a court you added first.", parent=self)
            return
        court = self.manager.courts.courts[at[0]]
        path = filedialog.asksaveasfilename(parent=self, title="Share a court", filetypes=FILES,
                                            defaultextension=courtstore.SHARE,
                                            initialfile=re.sub(r'[\\/:*?"<>|]', "", court.name))
        if path:
            self.host.worker.submit(lambda: self.manager.courts.share(court, path),
                                    lambda _: self.host.set_status(f"{court.name} written to {path}."),
                                    self.host.report_error)

    def load_file(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="Load a court", filetypes=FILES)
        if not path:
            return
        try:
            court = self.manager.courts.shared(path)
        except ValueError as exc:
            messagebox.showerror(TITLE, str(exc), parent=self)
            return
        self.list.selection_clear(0, "end")
        self.show(court)
        self.host.set_status("Loaded. Press Keep this court to add it.")


# --------------------------------------------------------------------------
# dialogs
# --------------------------------------------------------------------------

class BaseDialog(tk.Toplevel):
    """Pick one court, or several. `picked` holds the keys, empty when closed."""

    def __init__(self, parent, title: str, label: str, rows, many: bool = False):
        super().__init__(parent)
        self.title(title)
        self.transient(parent.winfo_toplevel())
        self.picked: list[str] = []
        box = ttk.Frame(self, padding=10)
        box.pack(fill="both", expand=True)
        ttk.Label(box, text=label).pack(anchor="w", pady=(0, 4))
        self.picker = Picker(box, many=many, height=18, width=44)
        self.picker.pack(fill="both", expand=True)
        self.picker.set_rows(rows)
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(8, 0))
        ttk.Button(row, text="Add" if many else "Start", command=self.ok).pack(side="left")
        if many:
            ttk.Button(row, text="Pick all", command=lambda: self.picker.pick(*(k for k, _ in rows))
                       ).pack(side="left", padx=6)
        ttk.Button(row, text="Cancel", command=self.destroy).pack(side="right")
        if not many:
            self.picker.list.bind("<Double-1>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.grab_set()
        self.wait_window()

    def ok(self) -> None:
        self.picked = list(self.picker.chosen)
        if self.picked:
            self.destroy()


class PieceDialog(tk.Toplevel):
    """PG2's own pieces for a choice, as pictures. A click tries one on."""
    CELL, ACROSS = (118, 92), 6

    def __init__(self, tab: CourtsTab, choice: str, rows):
        super().__init__(tab)
        self.tab, self.choice = tab, choice
        self.photos: list = []
        self.title(f"{courtedit.LABELS[choice]} - NBA 2K Playgrounds 2")
        self.transient(tab.winfo_toplevel())
        w, h = self.CELL
        self.canvas = tk.Canvas(self, width=w * self.ACROSS, height=h * 6, background="#222428",
                                highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set,
                              scrollregion=(0, 0, w * self.ACROSS, h * ((len(rows) - 1) // self.ACROSS + 1)))
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-e.delta // 120, "units"))
        self.bind("<Escape>", lambda e: self.destroy())
        for i, piece in enumerate(rows):
            x, y = (i % self.ACROSS) * w, (i // self.ACROSS) * h
            tag = f"p{i}"
            self.canvas.create_rectangle(x + 2, y + 2, x + w - 2, y + h - 2, fill="#30343a", outline="#30343a",
                                         activeoutline="#ffb74d", tags=(tag,))
            self.canvas.create_text(x + w / 2, y + h - 11, text=piece.name[:18], fill="#e8e8e8",
                                    font=("Segoe UI", 8), tags=(tag,))
            self.canvas.tag_bind(tag, "<Button-1>", lambda e, p=piece: self.take(p))
        for start in range(0, len(rows), self.ACROSS):          # a row at a time, so others get a turn
            part = list(enumerate(rows))[start:start + self.ACROSS]
            tab.host.worker.submit(lambda part=part: self._icons(part), self._show, tab.host.report_error)

    def _icons(self, part) -> list:
        source, out = self.tab.games.sources[2], []
        for i, piece in part:
            try:
                image = source.picture(piece.icon) if piece.icon else None
            except (ValueError, KeyError):
                image = None
            if image is not None:
                image = image.convert("RGBA")
                image.thumbnail((self.CELL[0] - 12, self.CELL[1] - 28), Image.LANCZOS)
                out.append((i, image))
        return out

    def _show(self, icons) -> None:
        if not self.winfo_exists():
            return
        w, h = self.CELL
        for i, image in icons:
            photo = ImageTk.PhotoImage(image, master=self)
            self.photos.append(photo)
            self.canvas.create_image((i % self.ACROSS) * w + w / 2, (i // self.ACROSS) * h + (h - 18) / 2 + 2,
                                     image=photo, tags=(f"p{i}",), state="normal")

    def take(self, piece) -> None:
        self.tab.set(self.choice, {"piece": piece.id})
        self.destroy()
