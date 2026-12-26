"""Clothes tab of PG2: make clothes from your own pictures, beside the game's."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

from PIL import Image, ImageTk

from nbapg import pg2clothes, pg2tex
from ui.values import QUIET

IMAGE_TYPES = [("Images", "*.png *.tga *.bmp *.jpg *.jpeg"), ("All files", "*.*")]
HOME, AWAY = "home", "away"
SPOTS = {"Front": "front", "Back": "back", "Side": "side"}
VIEW = (250, 340)
HELP = ("1. Pick what to start from; the new piece keeps its shape. 2. Give it a colour, or save "
        "the template, paint over it and load it back. 3. Add logos and slide them into place. "
        "4. Name it and add it. Nothing in the game is replaced. After Save it is in the closet "
        "of every player who can change clothes, and on the PG1 side under Import, Clothes.")


class Design:
    """What one kit looks like: a sheet, and the logos printed on it."""

    def __init__(self, sheet: Image.Image, logos=()):
        self.sheet, self.logos = sheet, [dict(row) for row in logos]

    def picture(self, archive, base) -> Image.Image:
        out = self.sheet
        for row in self.logos:
            out = pg2clothes.stamp(archive, base, out, row["image"], row["place"],
                                   row["x"], row["y"], row["size"])
        return out


class PG2Clothes(ttk.Frame):
    def __init__(self, parent, view):
        super().__init__(parent, padding=10)
        self.view = view
        self.loaded = False
        self.bases: list = []
        self.kits: dict[str, Design] = {}
        self.photos: list = []
        self._due = None
        self._turn = 0

        left = ttk.LabelFrame(self, text="Clothes you added", padding=6)
        left.pack(side="left", fill="y")
        self.mine = tk.Listbox(left, width=26, height=20, exportselection=False)
        self.mine.pack(fill="both", expand=True)
        ttk.Button(left, text="Remove", command=self.remove).pack(anchor="w", pady=(6, 0))

        right = ttk.Frame(self)
        right.pack(side="right", fill="both", expand=True, padx=(12, 0))
        self.preview = ttk.Label(right)
        self.preview.pack(anchor="n")
        self.caption = ttk.Label(right, foreground=QUIET, text="Front and back")
        self.caption.pack()

        form = ttk.LabelFrame(self, text="Make a new piece", padding=8)
        form.pack(side="left", fill="y", padx=(12, 0))
        ttk.Label(form, text=HELP, wraplength=360, justify="left",
                  foreground=QUIET).pack(anchor="w", pady=(0, 8))
        self.base = tk.StringVar()
        self.base_box = self._row(form, "Start from", lambda p: ttk.Combobox(
            p, textvariable=self.base, state="readonly", width=32))
        self.base_box.bind("<<ComboboxSelected>>", lambda e: self.start())
        self.kit = tk.StringVar(value=HOME)
        kits = self._row(form, "Kit", ttk.Frame)
        for value, text in ((HOME, "Home"), (AWAY, "Away")):
            ttk.Radiobutton(kits, text=text, value=value, variable=self.kit,
                            command=self.show_kit).pack(side="left", padx=(0, 8))
        self.kit_note = ttk.Label(kits, foreground=QUIET)
        self.kit_note.pack(side="left")
        sheet = self._row(form, "Picture", ttk.Frame)
        for text, command in (("Save template...", self.save_template),
                              ("Load picture...", self.load_picture),
                              ("One colour...", self.one_colour)):
            ttk.Button(sheet, text=text, command=command).pack(side="left", padx=(0, 4))
        logo = self._row(form, "Logos", ttk.Frame)
        ttk.Button(logo, text="Add logo...", command=self.add_logo).pack(side="left", padx=(0, 4))
        self.drop = ttk.Button(logo, text="Remove logo", command=self.drop_logo)
        self.drop.pack(side="left")
        self.logo = ttk.Combobox(logo, state="readonly", width=12)
        self.logo.pack(side="left", padx=4)
        self.logo.bind("<<ComboboxSelected>>", lambda e: self.show_logo())
        self.place = tk.StringVar(value="Front")
        self.place_box = self._row(form, "Printed on", lambda p: ttk.Combobox(
            p, textvariable=self.place, state="readonly", width=12, values=list(SPOTS)))
        self.place_box.bind("<<ComboboxSelected>>", lambda e: self.moved())
        self.where = {}
        for key, text, start in (("x", "Across", 0.5), ("y", "Down", 0.35), ("size", "Size", 0.35)):
            var = self.where[key] = tk.DoubleVar(value=start)
            self._row(form, text, lambda p, v=var: ttk.Scale(
                p, from_=0.03, to=1.0, variable=v, length=240, command=lambda _: self.moved()))
        self.name = tk.StringVar()
        self._row(form, "Name", lambda p: ttk.Entry(p, textvariable=self.name, width=32))
        self.add_button = ttk.Button(form, text="Add to the game", command=self.add)
        self.add_button.pack(anchor="w", pady=(10, 0))

    @staticmethod
    def _row(parent, text, make):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=text, width=10).pack(side="left")
        widget = make(row)
        widget.pack(side="left")
        return widget

    # ------------------------------------------------------------- showing

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        m = self.view.manager
        if m is None or self.loaded:
            return
        self.loaded = True
        self.mine.delete(0, "end")
        for r in m.made_clothes:
            self.mine.insert("end", f"{r.name}  ({r.kind.lower()})")
        if self.bases:
            return

        def done(bases):
            self.bases = bases
            self.base_box.configure(values=[b.name for b in bases])
            self.base.set(bases[0].name)
            self.start()

        def failed(exc, detail=""):
            self.loaded = False
            self.view.report_error(exc, detail)
        self.view.set_status("Looking through PG2's clothes...")
        self.view.worker.submit(lambda: pg2clothes.bases(m.archive), done, failed)

    @property
    def chosen(self):
        return next((b for b in self.bases if b.name == self.base.get()), None)

    @property
    def design(self) -> Design:
        return self.kits.get(self.kit.get()) or self.kits[HOME]

    def own_design(self) -> Design:
        """The kit being worked on; the away kit starts as a copy of the home one."""
        kit = self.kit.get()
        if kit not in self.kits:
            home = self.kits[HOME]
            self.kits[kit] = Design(home.sheet, home.logos)
        return self.kits[kit]

    def start(self) -> None:
        base, m = self.chosen, self.view.manager
        if base is None or m is None:
            return

        def done(sheet):
            if self.chosen is base:
                self.kits = {HOME: Design(sheet)}
                self.kit.set(HOME)
                self.show_kit()
        self.view.worker.submit(
            lambda: m.archive.texture(base.sheets["Diffuse"]).convert("RGBA"), done,
            self.view.report_error)

    def show_kit(self) -> None:
        self.kit_note.configure(text="" if AWAY in self.kits else "Away looks the same as home.")
        logos = self.design.logos if self.kits else []
        self.logo.configure(values=[f"Logo {i + 1}" for i in range(len(logos))])
        self.logo.set(f"Logo {len(logos)}" if logos else "")
        self.show_logo()

    def _logo_index(self) -> int:
        return self.logo.current()

    def show_logo(self) -> None:
        i = self._logo_index()
        if self.kits and i >= 0:
            row = self.design.logos[i]
            for key, var in self.where.items():
                var.set(row[key])
            self.place.set(next(t for t, p in SPOTS.items() if p == row["place"]))
        self.draw_soon()

    def draw_soon(self) -> None:
        if self._due:
            self.after_cancel(self._due)
        self._due = self.after(250, self.draw)

    def draw(self) -> None:
        self._due = None
        base, m = self.chosen, self.view.manager
        if base is None or m is None or not self.kits:
            return
        self._turn += 1
        turn, design = self._turn, Design(self.design.sheet, self.design.logos)

        def done(pictures):
            if turn != self._turn:
                return
            sheet = Image.new("RGB", (VIEW[0] * 2, VIEW[1]), "#222428")
            for i, art in enumerate(pictures):
                sheet.paste(art, (i * VIEW[0] + (VIEW[0] - art.width) // 2,
                                  (VIEW[1] - art.height) // 2), art)
            self.photos = [ImageTk.PhotoImage(sheet)]
            self.preview.configure(image=self.photos[0])
        self.view.worker.submit(
            lambda: pg2clothes.previews(m.archive, base, design.picture(m.archive, base),
                                        VIEW[0] - 20, VIEW[1] - 20),
            done, self.view.report_error)

    # ------------------------------------------------------------- working on it

    def save_template(self) -> None:
        base, m = self.chosen, self.view.manager
        folder = base and filedialog.askdirectory(title="Save the pictures to paint over in")
        if not folder:
            return

        def work():
            stem = base.asset.rsplit("/", 1)[-1]
            for name, image in pg2clothes.template(m.archive, base).items():
                if name in ("Diffuse", "Guide"):
                    image.save(Path(folder) / f"{stem}_{name}.png")
            return stem
        self.view.run(work, "Saved {}_Diffuse.png to paint, and _Guide.png with the cloth outlined.",
                      reload=False)

    def _open_image(self, title: str) -> Image.Image | None:
        path = filedialog.askopenfilename(title=title, filetypes=IMAGE_TYPES)
        if not path:
            return None
        try:
            with Image.open(path) as image:
                return image.convert("RGBA")
        except OSError as exc:
            messagebox.showerror("Clothes", f"That picture could not be opened: {exc}")
            return None

    def load_picture(self) -> None:
        if self.kits and (image := self._open_image("The painted template")):
            self._set_sheet(image)

    def one_colour(self) -> None:
        if self.kits:
            colour = colorchooser.askcolor(title="Colour of the cloth")[0]
            if colour:
                self._set_sheet(Image.new("RGBA", self.design.sheet.size,
                                          (*map(int, colour), 255)))

    def _set_sheet(self, image: Image.Image) -> None:
        design = self.own_design()
        if image.size != design.sheet.size:
            image = pg2tex.resize(image, *design.sheet.size)
        design.sheet = image
        self.show_kit()

    def add_logo(self) -> None:
        if self.kits and (image := self._open_image("A logo, best with a see-through background")):
            image.thumbnail((1024, 1024))
            shoe = self.chosen.kind == "Shoes"
            spot = {"x": 0.66, "y": 0.74, "size": 0.18, "place": "side"} if shoe else \
                {"x": 0.5, "y": 0.35, "size": 0.35, "place": "front"}
            self.own_design().logos.append({"image": image, **spot})
            self.show_kit()

    def drop_logo(self) -> None:
        i = self._logo_index()
        if self.kits and i >= 0:
            self.own_design().logos.pop(i)
            self.show_kit()

    def moved(self) -> None:
        i = self._logo_index()
        if self.kits and i >= 0:
            self.own_design().logos[i].update({k: round(v.get(), 3) for k, v in self.where.items()},
                                              place=SPOTS[self.place.get()])
            self.kit_note.configure(text="" if AWAY in self.kits
                                    else "Away looks the same as home.")
            self.draw_soon()

    def add(self) -> None:
        m, base, name = self.view.manager, self.chosen, self.name.get().strip()
        if m is None or not self.kits:
            return
        if not name:
            messagebox.showinfo("Clothes", "Give the clothing a name first.")
            return
        home, away = self.kits[HOME], self.kits.get(AWAY)

        def work():
            images = {"Diffuse": home.picture(m.archive, base)}
            other = {"Diffuse": away.picture(m.archive, base)} if away else None
            return m.add_clothes(base.asset, name, images, other).name
        self.view.set_status(f"Making {name}...")
        self.view.run(work, "{} added. Save to have it in the game.")
        self.name.set("")

    def remove(self) -> None:
        picked, m = self.mine.curselection(), self.view.manager
        if not picked or m is None:
            return
        record = m.made_clothes[picked[0]]
        if messagebox.askyesno("Clothes", f"Remove {record.name}? Players wearing it in PG2 go "
                                          "back to other clothes. PG1 players who already have it "
                                          "on keep it."):
            self.view.run(lambda: m.remove_clothes(record.item_id),
                          f"{record.name} removed. Save to take it out of the game.")
