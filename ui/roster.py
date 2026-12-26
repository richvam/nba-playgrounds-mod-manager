"""Roster editor tab - edit player ratings, height, weight and XP.

Ratings live in the game's own assets and ship as an override pak. XP does not:
it is progression, so it lives in the user's save file and is written straight
into it, with a timestamped backup kept of whatever was there before.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from nbapg import animations, appearance, roster, rosteradd, savegame

from ui import theme as ui_theme
from ui.card import CardEditor

CHECK = "✓"
ADDED = "+"
SAME_AS_DONOR = "Same as the donor"
LOCKED_NOTE = "not stored in this asset"
STOCK_ANIMATIONS = "Shipped set (no copy)"
UNLOCK_TEXT = (
    "The game does not accept a save that players were added to, so they are won in "
    "packs instead, only much faster.\n\n"
    "Every level you gain gives 20 packs of five players you do not have yet, and an "
    "Exhibition match gives at least 1,000 XP, win or lose. On a new save, one match "
    "unlocked 330 players.\n\n"
    "Press Save, play an Exhibition match and open the packs. Packs come up to level 50. "
    "Players from a DLC stay locked. Untick this when you have everybody.")


class ScrollableFrame(ttk.Frame):
    """A vertically scrollable container for the editor form."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self.scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.canvas.configure(yscrollcommand=self.scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scroll.pack(side="right", fill="y")

        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.canvas.bind("<Enter>", lambda e: self._bind_wheel(True))
        self.canvas.bind("<Leave>", lambda e: self._bind_wheel(False))

    def _on_inner(self, _event):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas(self, event):
        self.canvas.itemconfigure(self._window, width=event.width)

    def _bind_wheel(self, on: bool):
        if on:
            self.canvas.bind_all("<MouseWheel>", self._wheel)
        else:
            self.canvas.unbind_all("<MouseWheel>")

    def _wheel(self, event):
        self.canvas.yview_scroll(-int(event.delta / 120), "units")


class FieldRow:
    """One editable attribute: label, spinbox, and provenance note."""

    def __init__(self, parent, spec: roster.FieldSpec, row: int):
        self.spec = spec
        self.var = tk.StringVar()
        self.original: float | None = None
        self.stored = False

        ttk.Label(parent, text=spec.label).grid(row=row, column=0, sticky="w", padx=(2, 8), pady=1)
        increment = 1 if spec.kind == "int" else 0.1
        self.spin = ttk.Spinbox(parent, textvariable=self.var, width=10,
                                from_=spec.minimum, to=spec.maximum, increment=increment)
        self.spin.grid(row=row, column=1, sticky="w", pady=1)
        self.note = ttk.Label(parent, text="", foreground=ui_theme.QUIET)
        self.note.grid(row=row, column=2, sticky="w", padx=(8, 2))

    def load(self, resolved: roster.ResolvedField):
        self.original = resolved.value
        self.stored = resolved.stored
        self.var.set(self._format(resolved.value))
        if resolved.stored:
            self.spin.configure(state="normal")
            self.note.configure(text=self.spec.note, foreground=ui_theme.QUIET)
        else:
            self.spin.configure(state="disabled")
            if resolved.source == roster.ENGINE_DEFAULT:
                text = "not stored - class default"
            else:
                text = f"inherited from {resolved.source.rsplit('/', 1)[-1].removesuffix('.uasset')}"
            self.note.configure(text=text, foreground=ui_theme.CHANGED)

    def _format(self, value) -> str:
        if value is None:
            return ""
        if self.spec.kind == "int":
            return str(int(value))
        return f"{float(value):g}"

    def current(self) -> float | None:
        """Parsed current value, or None when blank or invalid."""
        text = self.var.get().strip()
        if not text:
            return None
        try:
            return int(round(float(text))) if self.spec.kind == "int" else float(text)
        except ValueError:
            return None

    def changed(self) -> bool:
        if not self.stored:
            return False
        value = self.current()
        if value is None or self.original is None:
            return False
        return not roster.same_value(self.spec.kind, value, self.original)

    def reset(self):
        self.var.set(self._format(self.original))


class IdentityRow:
    """A name, team or trivia field: entry, dropdown or multi-line text."""

    def __init__(self, parent, key: str, label: str, row: int, widget: str = "entry",
                 values: list[str] | None = None):
        self.key = key
        self.widget_kind = widget
        self.original = ""
        self.stored = False

        anchor = "nw" if widget == "text" else "w"
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky=anchor,
                                           padx=(2, 8), pady=2)
        if widget == "text":
            self.text = tk.Text(parent, height=4, width=30, wrap="word",
                                font=("Segoe UI", 9))
            self.text.grid(row=row, column=1, columnspan=2, sticky="ew", pady=2)
            self.var = None
        elif widget == "combo":
            self.var = tk.StringVar()
            self.combo = ttk.Combobox(parent, textvariable=self.var, state="readonly",
                                      values=values or [], width=24)
            self.combo.grid(row=row, column=1, columnspan=2, sticky="w", pady=2)
        else:
            self.var = tk.StringVar()
            self.entry = ttk.Entry(parent, textvariable=self.var, width=26)
            self.entry.grid(row=row, column=1, columnspan=2, sticky="w", pady=2)
        self.note = ttk.Label(parent, text="", foreground=ui_theme.CHANGED)
        self.note.grid(row=row + 1, column=1, columnspan=2, sticky="w", padx=2)

    @property
    def _widget(self):
        return getattr(self, "text", None) or getattr(self, "combo", None) or self.entry

    def set_values(self, values: list[str]):
        if self.widget_kind == "combo":
            self.combo.configure(values=values)

    def load(self, value: str, stored: bool):
        self.original = value or ""
        self.stored = stored
        if self.widget_kind == "text":
            self.text.configure(state="normal")
            self.text.delete("1.0", "end")
            self.text.insert("1.0", self.original)
            self.text.configure(state="normal" if stored else "disabled")
        else:
            self.var.set(self.original)
            if self.widget_kind == "combo":
                self.combo.configure(state="readonly" if stored else "disabled")
            else:
                self.entry.configure(state="normal" if stored else "disabled")
        self.note.configure(text="" if stored else LOCKED_NOTE)

    def current(self) -> str:
        if self.widget_kind == "text":
            return self.text.get("1.0", "end-1c")
        return self.var.get()

    def changed(self) -> bool:
        return self.stored and self.current() != self.original

    def reset(self):
        self.load(self.original, self.stored)


class CopyDialog(tk.Toplevel):
    """Pick a source player and which groups of attributes to copy."""

    def __init__(self, parent, players, target_name: str):
        super().__init__(parent)
        self.title("Copy attributes")
        self.transient(parent)
        self.resizable(False, False)
        self.result = None

        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"Copy attributes onto {target_name} from:").pack(anchor="w")

        self.labels = [f"{p.name}  ({p.file_name})" for p in players]
        self.players = players
        self.source = tk.StringVar(value=self.labels[0] if self.labels else "")
        combo = ttk.Combobox(body, textvariable=self.source, values=self.labels,
                             width=48, state="readonly")
        combo.pack(fill="x", pady=(4, 10))

        ttk.Label(body, text="Include:").pack(anchor="w")
        self.groups = {}
        for title, specs, _ in roster.FIELD_GROUPS:
            var = tk.BooleanVar(value=True)
            self.groups[title] = (var, specs)
            ttk.Checkbutton(body, text=title, variable=var).pack(anchor="w", padx=8)
        self.include_identity = tk.BooleanVar(value=False)
        ttk.Checkbutton(body, text="Name, team and trivia as well",
                        variable=self.include_identity).pack(anchor="w", padx=8, pady=(6, 0))

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text="Copy", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

        self.grab_set()
        self.wait_visibility()
        self.focus_set()

    def _ok(self):
        try:
            index = self.labels.index(self.source.get())
        except ValueError:
            self.destroy()
            return
        keys = []
        for var, specs in self.groups.values():
            if var.get():
                keys.extend(s.key for s in specs)
        self.result = (self.players[index], keys, self.include_identity.get())
        self.destroy()


class AddPlayerDialog(tk.Toplevel):
    """Create a roster slot the game never had, and decide what stands in it.

    A donor supplies everything not chosen here - ratings, animations, trivia -
    but the head, the build and the outfit are picked independently of it, and
    the preview shows the three of them assembled before anything is written.

    Giving the player their own art copies the donor's materials and textures
    into a folder of the new player's own, so repainting the face afterwards
    touches only this player. Without it the new player shares the donor's
    textures, and repainting one would repaint both.
    """

    PREVIEW = (232, 300)

    def __init__(self, tab, donors, teams, cut_players, slot, parts,
                 preferred_donor=None):
        super().__init__(tab)
        self.title("Add player")
        self.transient(tab)
        self.resizable(False, False)
        self.result = None
        self.tab = tab
        self.app = tab.app
        self.parts = parts
        self.donor_look = {}
        self._outfit_choices = []
        self.cut_players = [c for c, taken in cut_players if not taken]
        self._preview_job = None
        self._preview_busy = False
        self._preview_pending = False
        self._photo = None
        self._camera = None

        outer = ttk.Frame(self, padding=12)
        outer.pack(fill="both", expand=True)
        body = ttk.Frame(outer)
        body.grid(row=0, column=0, sticky="nw")
        side = ttk.Frame(outer)
        side.grid(row=0, column=1, sticky="n", padx=(14, 0))

        # ---------------------------------------------------------- identity
        self.mode = tk.StringVar(value="new")
        ttk.Radiobutton(body, text="A new player", value="new", variable=self.mode,
                        command=self._mode_changed).grid(row=0, column=0, columnspan=2,
                                                         sticky="w")
        cut_button = ttk.Radiobutton(body, text="Bring back a player the game cut",
                                     value="cut", variable=self.mode,
                                     command=self._mode_changed)
        cut_button.grid(row=1, column=0, columnspan=2, sticky="w")
        if not self.cut_players:
            cut_button.configure(state="disabled")

        self.cut_labels = [f"{c.full_name}  (#{c.index:03d})" for c in self.cut_players]
        self.cut_var = tk.StringVar(value=self.cut_labels[0] if self.cut_labels else "")
        self.cut_box = ttk.Combobox(body, textvariable=self.cut_var, width=40,
                                    state="disabled", values=self.cut_labels)
        self.cut_box.grid(row=2, column=0, columnspan=2, sticky="ew", padx=(22, 0))
        self.cut_box.bind("<<ComboboxSelected>>", lambda e: self._cut_picked())
        self.cut_note = ttk.Label(body, text="", foreground=ui_theme.QUIET, wraplength=330,
                                  justify="left")
        self.cut_note.grid(row=3, column=0, columnspan=2, sticky="w", padx=(22, 0),
                           pady=(2, 8))

        self.first = tk.StringVar()
        self.last = tk.StringVar()
        self.short = tk.StringVar()
        self.team = tk.StringVar(value=teams[0] if teams else "")
        self.slot = tk.IntVar(value=slot)

        row = 4
        for label, var in (("First name", self.first), ("Last name", self.last),
                           ("Short name", self.short)):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Entry(body, textvariable=var, width=30).grid(row=row, column=1,
                                                             sticky="ew", pady=2)
            row += 1

        ttk.Label(body, text="Team").grid(row=row, column=0, sticky="w", pady=2)
        ttk.Combobox(body, textvariable=self.team, values=teams, state="readonly",
                     width=28).grid(row=row, column=1, sticky="ew", pady=2)
        row += 1
        ttk.Label(body, text="Slot").grid(row=row, column=0, sticky="w", pady=2)
        ttk.Spinbox(body, textvariable=self.slot, from_=0, to=rosteradd.SLOT_LIMIT,
                    width=8).grid(row=row, column=1, sticky="w", pady=2)
        row += 1

        # ------------------------------------------------------------- donor
        ttk.Separator(body, orient="horizontal").grid(row=row, column=0, columnspan=2,
                                                      sticky="ew", pady=8)
        row += 1
        ttk.Label(body, text="Copy stats from").grid(row=row, column=0, sticky="w",
                                                     pady=2)
        self.donor_labels = [f"{p.name}  ({p.file_name})" for p in donors]
        self.donors = donors
        default = 0
        if preferred_donor is not None:
            for i, p in enumerate(donors):
                if p.asset == preferred_donor:
                    default = i
                    break
        self.donor = tk.StringVar(
            value=self.donor_labels[default] if self.donor_labels else "")
        donor_box = ttk.Combobox(body, textvariable=self.donor, values=self.donor_labels,
                                 state="readonly", width=28)
        donor_box.grid(row=row, column=1, sticky="ew", pady=2)
        donor_box.bind("<<ComboboxSelected>>", lambda e: self._donor_changed())
        row += 1

        # -------------------------------------------------------- appearance
        ttk.Separator(body, orient="horizontal").grid(row=row, column=0, columnspan=2,
                                                      sticky="ew", pady=8)
        row += 1
        ttk.Label(body, text="Appearance", font=("", 9, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w")
        row += 1

        self.heads = parts["heads"]
        self.builds = parts["builds"]
        self.head_var = tk.StringVar(value=SAME_AS_DONOR)
        self.build_var = tk.StringVar(value=SAME_AS_DONOR)
        self.outfit_var = tk.StringVar(value=SAME_AS_DONOR)

        for label, var, values, handler in (
                ("Head", self.head_var, [SAME_AS_DONOR] + [p.label for p in self.heads],
                 self._appearance_changed),
                ("Build", self.build_var,
                 [SAME_AS_DONOR] + [p.label for p in self.builds],
                 self._build_changed)):
            ttk.Label(body, text=label).grid(row=row, column=0, sticky="w", pady=2)
            box = ttk.Combobox(body, textvariable=var, values=values,
                               state="readonly", width=28)
            box.grid(row=row, column=1, sticky="ew", pady=2)
            box.bind("<<ComboboxSelected>>", lambda e, h=handler: h())
            row += 1

        ttk.Label(body, text="Outfit").grid(row=row, column=0, sticky="w", pady=2)
        self.outfit_box = ttk.Combobox(body, textvariable=self.outfit_var,
                                       state="readonly", width=28)
        self.outfit_box.grid(row=row, column=1, sticky="ew", pady=2)
        self.outfit_box.bind("<<ComboboxSelected>>", lambda e: self._appearance_changed())
        row += 1

        self.own_art = tk.BooleanVar(value=True)
        ttk.Checkbutton(body, variable=self.own_art,
                        text="Give this player their own textures").grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(6, 0))
        row += 1
        ttk.Label(body, wraplength=340, foreground=ui_theme.QUIET, justify="left",
                  text=("Copies the donor's skin, jerseys, shoes and card art into "
                        "this player's own folder, where the Textures tab can "
                        "repaint them without touching the donor. Adds about "
                        "15 MB to the mod pak.")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(2, 0))
        row += 1

        ttk.Label(body, text="Own jersey number").grid(row=row, column=0, sticky="w",
                                                       pady=(6, 0))
        self.jersey_number = tk.StringVar()
        ttk.Entry(body, textvariable=self.jersey_number, width=4).grid(
            row=row, column=1, sticky="w", pady=(6, 0))
        row += 1
        ttk.Label(body, wraplength=340, foreground=ui_theme.QUIET, justify="left",
                  text=("Optional. Re-letters the team kit with this player's surname "
                        "and number, as a jersey of his own (a small material of his "
                        "own over the donor's; not yet tried in game).")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(2, 0))
        row += 1

        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="Add", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right",
                                                                     padx=6)
        body.columnconfigure(1, weight=1)

        # ----------------------------------------------------------- preview
        ttk.Label(side, text="Preview", font=("", 9, "bold")).pack(anchor="w")
        self.canvas = tk.Canvas(side, width=self.PREVIEW[0], height=self.PREVIEW[1],
                                highlightthickness=1, highlightbackground=ui_theme.QUIET,
                                background=ui_theme.PREVIEW)
        self.canvas.pack(pady=(4, 4))
        self.preview_note = ttk.Label(side, text="", foreground=ui_theme.QUIET,
                                      wraplength=self.PREVIEW[0], justify="left")
        self.preview_note.pack(anchor="w")
        ttk.Label(side, foreground=ui_theme.QUIET, wraplength=self.PREVIEW[0], justify="left",
                  text=("Heads, builds and outfits are the game's own. New geometry "
                        "cannot be imported: a skeletal mesh carries skin weights "
                        "against its skeleton, which a model file has no way to "
                        "supply.")).pack(anchor="w", pady=(8, 0))

        self._donor_changed()
        self.grab_set()
        self.wait_visibility()
        self.focus_set()

    # ------------------------------------------------------------- choices

    def _selected_donor(self):
        try:
            return self.donors[self.donor_labels.index(self.donor.get())]
        except ValueError:
            return None

    def _selected_head(self):
        return next((p for p in self.heads if p.label == self.head_var.get()), None)

    def _selected_build(self):
        return next((p for p in self.builds if p.label == self.build_var.get()), None)

    def _selected_outfit(self):
        return next((p for p in self._outfit_choices
                     if p.label == self.outfit_var.get()), None)

    def _mode_changed(self):
        cut = self.mode.get() == "cut"
        self.cut_box.configure(state="readonly" if cut else "disabled")
        if cut:
            self._cut_picked()
        else:
            self.cut_note.configure(text="")

    def _selected_cut(self):
        try:
            return self.cut_players[self.cut_labels.index(self.cut_var.get())]
        except ValueError:
            return None

    def _cut_picked(self):
        cut = self._selected_cut()
        if cut is None:
            return
        self.first.set(cut.first_name)
        self.last.set(cut.last_name)
        self.short.set(cut.short_name)
        self.team.set(cut.team)
        self.slot.set(cut.index)
        self.cut_note.configure(text=cut.note)

    def _donor_changed(self):
        """Re-read the donor's own appearance; the pickers fall back to it."""
        donor = self._selected_donor()
        self.donor_look = {}
        if donor is not None and self.app.manager is not None:
            try:
                self.donor_look = self.app.manager.player_appearance(donor.asset)
            except Exception:
                self.donor_look = {}
        self._refresh_outfits()
        self._appearance_changed()

    def _build_changed(self):
        # An outfit is modelled for one build, so changing the build changes
        # which outfits exist at all.
        self._refresh_outfits()
        self._appearance_changed()

    def _current_build(self):
        chosen = self._selected_build()
        if chosen is not None:
            return chosen
        return appearance.build_of(self.donor_look.get("body", ""), self.builds)

    def _refresh_outfits(self):
        build = self._current_build()
        self._outfit_choices = ([] if build is None else
                                appearance.outfits_for(self.parts["outfits"],
                                                       build.size, build.frame))
        labels = [SAME_AS_DONOR] + [p.label for p in self._outfit_choices]
        keep = self.outfit_var.get()
        self.outfit_box.configure(values=labels)
        if keep not in labels:
            self.outfit_var.set(SAME_AS_DONOR)

    def chosen_look(self) -> dict:
        """The appearance as it stands, with the donor filling every blank."""
        look = dict(self.donor_look)
        head, build, outfit = (self._selected_head(), self._selected_build(),
                               self._selected_outfit())
        if head is not None:
            look["head"] = head.asset
        if build is not None:
            look["body"] = build.asset
        if outfit is not None:
            look["outfit"] = outfit.asset
        elif build is not None and self._outfit_choices:
            # The donor's outfit is cut for the donor's build. Once the build
            # changes it no longer fits, so fall back to one that does.
            if all(p.asset != look.get("outfit", "") for p in self._outfit_choices):
                look["outfit"] = self._outfit_choices[0].asset
        return look

    # ------------------------------------------------------------- preview

    def _appearance_changed(self):
        if self._preview_job is not None:
            self.after_cancel(self._preview_job)
        self._preview_job = self.after(180, self._render_preview)

    def _render_preview(self):
        self._preview_job = None
        manager = self.app.manager
        if manager is None:
            return
        if self._preview_busy:
            self._preview_pending = True
            return
        look = self.chosen_look()
        if not look.get("body") and not look.get("head"):
            self.preview_note.configure(text="Nothing to preview.")
            return
        self._preview_busy = True
        self.preview_note.configure(text="Rendering...")

        def work():
            return manager.preview_figure(look, *self.PREVIEW, camera=self._camera)

        def done(result):
            self._preview_busy = False
            if not self.winfo_exists():
                return
            pixels, scene = result
            if self._camera is None:
                self._camera = manager.figure_camera(scene)
            self._photo = ImageTk.PhotoImage(Image.fromarray(pixels))
            self.canvas.delete("all")
            self.canvas.create_image(0, 0, anchor="nw", image=self._photo)
            self.preview_note.configure(text=self._describe_look())
            if self._preview_pending:
                self._preview_pending = False
                self._render_preview()

        def failed(exc, detail=""):
            self._preview_busy = False
            if self.winfo_exists():
                self.preview_note.configure(text=f"Preview unavailable: {exc}")

        self.app.worker.submit(work, done, failed)

    def _describe_look(self) -> str:
        look = self.chosen_look()

        def stem(path):
            return path.rsplit("/", 1)[-1].removesuffix(".uasset") or "-"

        build = self._current_build()
        head = self._selected_head()
        return (f"Head: {head.label if head else stem(look.get('head', ''))}"
                f"\nBuild: {build.label if build else '-'}"
                f"\nOutfit: {stem(look.get('outfit', ''))}")

    # ------------------------------------------------------------------ ok

    def _ok(self):
        try:
            slot = int(self.slot.get())
        except (tk.TclError, ValueError):
            messagebox.showerror("Add player", "The slot must be a number.", parent=self)
            return
        if not (self.first.get().strip() or self.last.get().strip()):
            messagebox.showerror("Add player", "Give the player a name.", parent=self)
            return
        donor = self._selected_donor()
        if donor is None:
            messagebox.showerror("Add player", "Choose a player to copy from.",
                                 parent=self)
            return
        number = self.jersey_number.get().strip()
        if number and not (number.isdigit() and len(number) <= 2):
            messagebox.showerror("Add player", "A jersey number is one or two digits.",
                                 parent=self)
            return
        look = self.chosen_look()
        self.result = {
            "jersey_number": number,
            "cut": self._selected_cut() if self.mode.get() == "cut" else None,
            "first_name": self.first.get().strip(),
            "last_name": self.last.get().strip(),
            "short_name": self.short.get().strip(),
            "team": self.team.get(),
            "index": slot,
            "donor": donor,
            "own_art": bool(self.own_art.get()),
            # Only send a part on when it actually differs, so anything left
            # alone keeps whatever the donor stored instead of being pinned.
            "head_mesh": look.get("head", "") if self._selected_head() else "",
            "body_mesh": look.get("body", "") if self._selected_build() else "",
            "outfit_mesh": (look.get("outfit", "")
                            if look.get("outfit") != self.donor_look.get("outfit")
                            else ""),
        }
        self.destroy()


class ApplyAllDialog(tk.Toplevel):
    """Set one attribute to one value across many players."""

    def __init__(self, parent, shown: int, total: int):
        super().__init__(parent)
        self.title("Apply to all players")
        self.transient(parent)
        self.resizable(False, False)
        self.result = None

        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)

        ttk.Label(body, text="Attribute").grid(row=0, column=0, sticky="w")
        self.specs = list(roster.ALL_FIELDS.values())
        self.labels = [f"{s.label}   ({s.minimum:g}-{s.maximum:g})" for s in self.specs]
        self.field = tk.StringVar(value=self.labels[0])
        ttk.Combobox(body, textvariable=self.field, values=self.labels, width=36,
                     state="readonly").grid(row=0, column=1, sticky="w", pady=3)

        ttk.Label(body, text="Value").grid(row=1, column=0, sticky="w")
        self.value = tk.StringVar()
        ttk.Entry(body, textvariable=self.value, width=14).grid(row=1, column=1,
                                                                sticky="w", pady=3)

        ttk.Label(body, text="Apply to").grid(row=2, column=0, sticky="nw", pady=(8, 0))
        self.scope = tk.StringVar(value="filtered")
        scope = ttk.Frame(body)
        scope.grid(row=2, column=1, sticky="w", pady=(8, 0))
        ttk.Radiobutton(scope, text=f"the {shown} player(s) currently listed",
                        variable=self.scope, value="filtered").pack(anchor="w")
        ttk.Radiobutton(scope, text=f"all {total} players",
                        variable=self.scope, value="all").pack(anchor="w")

        ttk.Label(body, foreground=ui_theme.QUIET, wraplength=380, justify="left",
                  text="Players whose asset does not store the attribute are skipped; "
                       "edit the base player they inherit from instead."
                  ).grid(row=3, column=0, columnspan=2, sticky="w", pady=(10, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="Apply", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

        self.grab_set()
        self.wait_visibility()
        self.focus_set()

    def _ok(self):
        try:
            spec = self.specs[self.labels.index(self.field.get())]
        except ValueError:
            self.destroy()
            return
        text = self.value.get().strip()
        if not text:
            messagebox.showerror("Apply to all", "Enter a value.", parent=self)
            return
        try:
            value = float(text)
        except ValueError:
            messagebox.showerror("Apply to all", f"{text!r} is not a number.", parent=self)
            return
        self.result = (spec, roster.clamp(spec, value), self.scope.get())
        self.destroy()


class SetAllXPDialog(tk.Toplevel):
    """Choose a level (or an exact XP total) to give many players at once."""

    def __init__(self, parent, thresholds, shown: int, total: int):
        super().__init__(parent)
        self.title("Set XP for all players")
        self.transient(parent)
        self.resizable(False, False)
        self.thresholds = thresholds
        self.result = None

        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)

        ttk.Label(body, text="Give every player").grid(row=0, column=0, columnspan=2,
                                                       sticky="w")
        self.choice = tk.StringVar(value=str(savegame.MAX_LEVEL))
        row = 1
        for level in range(1, savegame.MAX_LEVEL + 1):
            need = thresholds[level - 1]
            text = f"{savegame.level_name(level)}  -  {need:,} XP"
            if level == savegame.MAX_LEVEL:
                text += "  (max)"
            ttk.Radiobutton(body, text=text, variable=self.choice,
                            value=str(level)).grid(row=row, column=0, columnspan=2,
                                                   sticky="w", padx=8)
            row += 1

        ttk.Radiobutton(body, text="Exactly", variable=self.choice,
                        value="custom").grid(row=row, column=0, sticky="w", padx=8)
        self.custom = tk.StringVar(value=str(thresholds[-1]))
        entry = ttk.Entry(body, textvariable=self.custom, width=12)
        entry.grid(row=row, column=1, sticky="w")
        entry.bind("<FocusIn>", lambda e: self.choice.set("custom"))
        row += 1

        ttk.Label(body, text="Apply to").grid(row=row, column=0, sticky="nw", pady=(8, 0))
        self.scope = tk.StringVar(value="all")
        scope = ttk.Frame(body)
        scope.grid(row=row, column=1, sticky="w", pady=(8, 0))
        ttk.Radiobutton(scope, text=f"all {total} players",
                        variable=self.scope, value="all").pack(anchor="w")
        ttk.Radiobutton(scope, text=f"the {shown} player(s) currently listed",
                        variable=self.scope, value="filtered").pack(anchor="w")
        row += 1

        ttk.Label(body, foreground=ui_theme.QUIET, wraplength=380, justify="left",
                  text="This writes your save file. The save it replaces is copied "
                       "to the app's savegames folder first, and the game must be "
                       "closed - it rewrites the save when it exits."
                  ).grid(row=row, column=0, columnspan=2, sticky="w", pady=(10, 0))
        row += 1

        buttons = ttk.Frame(body)
        buttons.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="Apply", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

        self.grab_set()
        self.wait_visibility()
        self.focus_set()

    def _ok(self):
        choice = self.choice.get()
        if choice == "custom":
            text = self.custom.get().strip()
            try:
                value = int(float(text))
            except ValueError:
                messagebox.showerror("Set XP", f"{text!r} is not a number.", parent=self)
                return
            if value < 0:
                messagebox.showerror("Set XP", "XP cannot be negative.", parent=self)
                return
        else:
            value = self.thresholds[int(choice) - 1]
        self.result = (value, self.scope.get())
        self.destroy()


class RosterTab(ttk.Frame):
    COLUMNS = (
        ("mod", "Mod", 46, "center"),
        ("name", "Player", 190, "w"),
        ("team", "Team", 160, "w"),
        ("archetype", "Archetype", 150, "w"),
        ("slot", "No.", 50, "center"),
        ("fields", "Editable", 70, "center"),
        ("xp", "XP", 60, "center"),
        ("level", "Level", 66, "center"),
    )

    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.players: list[roster.PlayerEntry] = []
        self.view: list[roster.PlayerEntry] = []
        self.rows: dict[str, FieldRow] = {}
        self.identity: dict[str, IdentityRow] = {}
        self.current: roster.PlayerEntry | None = None
        self.experience: dict[str, int] = {}          # player UID -> XP in the save
        self.thresholds = savegame.DEFAULT_LEVEL_XP
        self.save_note = ""
        self._syncing_xp = False
        self.sort_column = "name"
        self.sort_reverse = False
        self._loaded = False
        self._build()

    # ------------------------------------------------------------------ UI

    def _build(self):
        left = ttk.Frame(self)
        left.pack(side="left", fill="both", expand=True)

        filters = ttk.Frame(left)
        filters.pack(fill="x", pady=(0, 6))
        ttk.Label(filters, text="Search").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        entry = ttk.Entry(filters, textvariable=self.search_var, width=22)
        entry.pack(side="left", padx=(4, 10))
        entry.bind("<Escape>", lambda e: self.search_var.set(""))

        ttk.Label(filters, text="Team").pack(side="left")
        self.team_var = tk.StringVar(value="All")
        self.team_box = ttk.Combobox(filters, textvariable=self.team_var, state="readonly",
                                     width=20, values=["All"])
        self.team_box.pack(side="left", padx=(4, 10))
        self.team_box.bind("<<ComboboxSelected>>", lambda e: self._apply_filter())

        self.modded_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(filters, text="Edited only", variable=self.modded_only,
                        command=self._apply_filter).pack(side="left")

        table = ttk.Frame(left)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLUMNS],
                                 show="headings", selectmode="browse")
        for key, heading, width, anchor in self.COLUMNS:
            self.tree.heading(key, text=heading, command=lambda k=key: self._sort_by(k))
            self.tree.column(key, width=width, anchor=anchor, stretch=(key == "name"))
        vsb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.tag_configure("modded", foreground=ui_theme.GOOD)
        self.tree.tag_configure("added", foreground=ui_theme.ADDED)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select())

        right = ttk.Frame(self, width=430)
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)

        actions = ttk.Frame(right)
        actions.pack(side="bottom", fill="x", pady=(8, 0))
        self.btn_save = ttk.Button(actions, text="Save changes", command=self._save)
        self.btn_save.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self.btn_reset = ttk.Button(actions, text="Reset fields", command=self._reset)
        self.btn_reset.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self.btn_restore = ttk.Button(actions, text="Restore this player", command=self._restore)
        self.btn_restore.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        self.btn_restore_all = ttk.Button(actions, text="Restore all players",
                                          command=self._restore_all)
        self.btn_restore_all.grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        self.btn_copy = ttk.Button(actions, text="Copy from player...",
                                   command=self._copy_from)
        self.btn_copy.grid(row=2, column=0, sticky="ew", padx=2, pady=2)
        self.btn_apply_all = ttk.Button(actions, text="Apply to all...",
                                        command=self._apply_all)
        self.btn_apply_all.grid(row=2, column=1, sticky="ew", padx=2, pady=2)
        self.btn_export = ttk.Button(actions, text="Export roster...",
                                     command=self._export_roster)
        self.btn_export.grid(row=3, column=0, sticky="ew", padx=2, pady=2)
        self.btn_import = ttk.Button(actions, text="Import roster...",
                                     command=self._import_roster)
        self.btn_import.grid(row=3, column=1, sticky="ew", padx=2, pady=2)
        self.btn_add = ttk.Button(actions, text="Add player...", command=self._add_player)
        self.btn_add.grid(row=4, column=0, sticky="ew", padx=2, pady=2)
        self.btn_ratings = ttk.Button(actions, text="Rating tools...",
                                      command=self._rating_tools)
        self.btn_ratings.grid(row=4, column=1, sticky="ew", padx=2, pady=2)
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        header = ttk.LabelFrame(right, text="Player", padding=6)
        header.pack(side="top", fill="x")
        self.header_var = tk.StringVar(value="Select a player.")
        ttk.Label(header, textvariable=self.header_var, justify="left", anchor="w",
                  wraplength=396).pack(fill="x")

        xp_box = ttk.LabelFrame(right, text="XP and level (save game)", padding=6)
        xp_box.pack(side="top", fill="x", pady=(8, 0))

        # Which save file all of this reads and writes. The game keeps one in
        # the user's profile, but a second one - a copy from another PC, a
        # backup, another Windows account's - is edited by pointing here.
        picker = ttk.Frame(xp_box)
        picker.pack(fill="x", pady=(0, 6))
        ttk.Label(picker, text="Save file").pack(side="left")
        self.btn_save_default = ttk.Button(picker, text="Use default", width=11,
                                           command=self._use_default_save)
        self.btn_save_default.pack(side="right", padx=(4, 0))
        self.btn_save_pick = ttk.Button(picker, text="Change...", width=10,
                                        command=self._choose_save)
        self.btn_save_pick.pack(side="right")
        self.save_path_var = tk.StringVar(value="-")
        self.save_path_label = ttk.Label(picker, textvariable=self.save_path_var,
                                         foreground=ui_theme.QUIET, anchor="w")
        self.save_path_label.pack(side="left", fill="x", expand=True, padx=(6, 6))

        line = ttk.Frame(xp_box)
        line.pack(fill="x")
        ttk.Label(line, text="XP").pack(side="left")
        self.xp_var = tk.StringVar()
        self.xp_var.trace_add("write", lambda *_: self._xp_typed())
        self.xp_spin = ttk.Spinbox(line, textvariable=self.xp_var, width=10,
                                   from_=0, to=999999, increment=100)
        self.xp_spin.pack(side="left", padx=(6, 12))
        ttk.Label(line, text="Level").pack(side="left")
        self.level_var = tk.StringVar()
        self.level_box = ttk.Combobox(line, textvariable=self.level_var, width=9,
                                      state="readonly", values=list(savegame.LEVEL_NAMES))
        self.level_box.pack(side="left", padx=6)
        self.level_box.bind("<<ComboboxSelected>>", lambda e: self._level_picked())

        self.xp_note = ttk.Label(xp_box, text="", foreground=ui_theme.QUIET, wraplength=396,
                                 justify="left")
        self.xp_note.pack(fill="x", pady=(4, 0))

        xp_buttons = ttk.Frame(xp_box)
        xp_buttons.pack(fill="x", pady=(6, 0))
        self.btn_xp_save = ttk.Button(xp_buttons, text="Save XP", command=self._save_xp)
        self.btn_xp_save.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self.btn_xp_max = ttk.Button(xp_buttons, text="Max this player",
                                     command=self._max_this_xp)
        self.btn_xp_max.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self.btn_xp_all = ttk.Button(xp_buttons, text="Max all players' XP",
                                     command=self._max_all_xp)
        self.btn_xp_all.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        self.btn_xp_set_all = ttk.Button(xp_buttons, text="Set XP for all...",
                                         command=self._set_all_xp)
        self.btn_xp_set_all.grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        self.btn_xp_restore = ttk.Button(xp_buttons, text="Restore a save backup...",
                                         command=self._restore_save)
        self.unlock_var = tk.BooleanVar(value=False)
        self.btn_unlock = ttk.Checkbutton(
            xp_buttons, text="Unlock players: level-ups give 20 packs of new players",
            variable=self.unlock_var, command=self._toggle_unlock)
        self.btn_unlock.grid(row=2, column=0, columnspan=2, sticky="ew",
                             padx=2, pady=2)
        self.btn_xp_restore.grid(row=3, column=0, columnspan=2, sticky="ew",
                                 padx=2, pady=2)
        xp_buttons.columnconfigure(0, weight=1)
        xp_buttons.columnconfigure(1, weight=1)

        # Signature animations: copy one action's whole move set (the
        # *Variations array on the blueprint) from any player who has one.
        anim_box = ttk.LabelFrame(right, text="Signature animations", padding=6)
        anim_box.pack(side="top", fill="x", pady=(8, 0))
        anim_line = ttk.Frame(anim_box)
        anim_line.pack(fill="x")
        self.anim_action_var = tk.StringVar(value="Dunk")
        self.anim_action_box = ttk.Combobox(anim_line, textvariable=self.anim_action_var,
                                            state="readonly", width=10,
                                            values=list(animations.ACTIONS))
        self.anim_action_box.pack(side="left")
        self.anim_action_box.bind("<<ComboboxSelected>>",
                                  lambda e: self._show_animations(self.current))
        ttk.Label(anim_line, text="from").pack(side="left", padx=4)
        self.anim_source_var = tk.StringVar(value=STOCK_ANIMATIONS)
        self.anim_source_box = ttk.Combobox(anim_line, textvariable=self.anim_source_var,
                                            state="readonly", width=24)
        self.anim_source_box.pack(side="left", fill="x", expand=True)
        self.btn_anim_apply = ttk.Button(anim_line, text="Apply", width=7,
                                         command=self._apply_animations)
        self.btn_anim_apply.pack(side="left", padx=(4, 0))
        self.btn_anim_pick = ttk.Button(anim_line, text="Pick moves...",
                                        command=self._pick_moves)
        self.btn_anim_pick.pack(side="left", padx=(4, 0))
        self.anim_note = ttk.Label(anim_box, text="", foreground=ui_theme.QUIET, wraplength=396,
                                   justify="left")
        self.anim_note.pack(fill="x", pady=(4, 0))
        self._anim_sources: dict[str, str] = {}      # combobox text -> player asset

        form_box = ttk.LabelFrame(right, text="Attributes", padding=4)
        form_box.pack(side="top", fill="both", expand=True, pady=(8, 0))
        self.form = ScrollableFrame(form_box)
        self.form.pack(fill="both", expand=True)
        self._build_form(self.form.inner)
        self._set_enabled(False)
        self._set_roster_tools_enabled(False)

        # The player's card, set out as the game's character select shows it,
        # between the list and the details; its values edit the form's fields.
        self.card_editor = CardEditor(self)
        self.card_editor.pack(side="right", anchor="n", padx=(10, 0))
        self.card_editor.bind_fields(self.rows, self.identity)

    def _build_form(self, parent):
        row = 0
        ttk.Label(parent, text="Player details", font=("", 9, "bold")).grid(
            row=row, column=0, columnspan=3, sticky="w", padx=2)
        row += 1
        ttk.Label(parent, text="Name, team and the trivia shown on the card.",
                  foreground=ui_theme.QUIET, wraplength=380).grid(
            row=row, column=0, columnspan=3, sticky="w", padx=2, pady=(0, 4))
        row += 1
        for key, label in roster.IDENTITY_FIELDS:
            kind = "entry"
            if key == roster.TEAM:
                kind = "combo"
            elif key in roster.TEXT_PROPERTIES:
                kind = "text"
            self.identity[key] = IdentityRow(parent, key, label, row, kind)
            row += 2                      # the row plus its note line

        for title, specs, blurb in roster.FIELD_GROUPS:
            if row:
                ttk.Separator(parent, orient="horizontal").grid(
                    row=row, column=0, columnspan=3, sticky="ew", pady=(10, 4))
                row += 1
            ttk.Label(parent, text=title, font=("", 9, "bold")).grid(
                row=row, column=0, columnspan=3, sticky="w", padx=2)
            row += 1
            ttk.Label(parent, text=blurb, foreground=ui_theme.QUIET, wraplength=380).grid(
                row=row, column=0, columnspan=3, sticky="w", padx=2, pady=(0, 4))
            row += 1
            for spec in specs:
                self.rows[spec.key] = FieldRow(parent, spec, row)
                row += 1
        parent.columnconfigure(2, weight=1)

    def _set_enabled(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        for btn in (self.btn_save, self.btn_reset, self.btn_restore, self.btn_copy,
                    self.btn_anim_apply, self.btn_anim_pick):
            btn.configure(state=state)
        self.anim_action_box.configure(state="readonly" if enabled else "disabled")
        self.anim_source_box.configure(state="readonly" if enabled else "disabled")
        self._set_xp_enabled(enabled and self.current is not None
                             and self.current.uid in self.experience)

    def _set_xp_enabled(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        self.xp_spin.configure(state=state)
        self.level_box.configure(state="readonly" if enabled else "disabled")
        for btn in (self.btn_xp_save, self.btn_xp_max):
            btn.configure(state=state)

    def _set_roster_tools_enabled(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        for btn in (self.btn_restore_all, self.btn_apply_all,
                    self.btn_export, self.btn_import, self.btn_add):
            btn.configure(state=state)
        have_save = enabled and bool(self.experience)
        for btn in (self.btn_xp_all, self.btn_xp_set_all):
            btn.configure(state="normal" if have_save else "disabled")
        self.btn_unlock.configure(state="normal" if enabled else "disabled")
        self.unlock_var.set(bool(enabled and self.app.manager.unlock_packs))
        for btn in (self.btn_xp_restore, self.btn_save_pick):
            btn.configure(state="normal" if enabled else "disabled")
        if enabled:
            self._refresh_save_path()                 # also sets "Use default"
        else:
            self.btn_save_default.configure(state="disabled")

    # --------------------------------------------------------------- load

    def load(self):
        """Populate the player list. Safe to call repeatedly."""
        manager = self.app.manager
        if manager is None or self._loaded:
            return
        self._loaded = True
        self.app.set_status("Reading roster...")

        def progress(done, total):
            self.app.worker.post(self.app.set_status, f"Reading roster... {done}/{total}")

        def work():
            players = manager.players(progress=progress)
            return players, self._read_save(manager)

        def done(result):
            players, (experience, thresholds, note) = result
            self.players = players
            self.experience = experience
            self.thresholds = thresholds
            self.save_note = note
            teams = ["All"] + sorted({p.team for p in players if p.team})
            self.team_box.configure(values=teams)
            self.identity[roster.TEAM].set_values(manager.teams())
            self._set_roster_tools_enabled(True)
            self._show_xp(None)
            self._apply_filter()
            self.app.set_status(f"{len(players)} players loaded.")

        self.app.worker.submit(work, done, self._failed)

    @staticmethod
    def _read_save(manager):
        """(experience, thresholds, note) - never raises, so the roster still loads."""
        thresholds = savegame.DEFAULT_LEVEL_XP
        try:
            thresholds = manager.level_thresholds()
        except Exception:
            pass
        try:
            save = manager.save_game(reload=True)
        except savegame.SaveError as exc:
            return {}, thresholds, str(exc).splitlines()[0]
        except Exception as exc:                       # a save we cannot read
            return {}, thresholds, f"The save file could not be read: {exc}"
        return (save.experience_map(), thresholds,
                f"User level XP: {save.player_experience:,}  |  "
                f"{len(save)} players in {manager.save_path}")

    def _failed(self, exc, detail):
        self._loaded = False
        self.app.report_error(exc, detail)

    def invalidate(self):
        """Forget the loaded roster; it reloads when the tab is next shown."""
        self._loaded = False
        self.players = []
        self.view = []
        self.experience = {}
        self.current = None
        self.tree.delete(*self.tree.get_children())
        self.header_var.set("Select a player.")
        self.card_editor.clear()
        self._set_enabled(False)
        self._set_roster_tools_enabled(False)

    # ------------------------------------------------------------- filter

    def _apply_filter(self):
        term = self.search_var.get().strip().lower()
        team = self.team_var.get()
        only = self.modded_only.get()
        manager = self.app.manager
        is_modded = manager.is_modded if manager else (lambda a: False)

        rows = []
        for p in self.players:
            if team != "All" and p.team != team:
                continue
            if term and term not in p.name.lower() and term not in p.file_name.lower():
                continue
            if only and not is_modded(p.asset):
                continue
            rows.append(p)
        self.view = rows
        self._sort_view()
        self._populate()

    def _sort_by(self, column):
        if self.sort_column == column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = column
            self.sort_reverse = False
        self._sort_view()
        self._populate()

    def _sort_view(self):
        manager = self.app.manager
        is_modded = manager.is_modded if manager else (lambda a: False)
        keys = {
            "mod": lambda p: (not is_modded(p.asset), p.sort_key),
            "name": lambda p: p.sort_key,
            "team": lambda p: (p.team.lower(), p.sort_key),
            "archetype": lambda p: (p.archetype.lower(), p.sort_key),
            "slot": lambda p: (p.slot, p.sort_key),
            "fields": lambda p: (p.stored_fields, p.sort_key),
            "xp": lambda p: (self.experience.get(p.uid, -1), p.sort_key),
            "level": lambda p: (self.experience.get(p.uid, -1), p.sort_key),
        }
        self.view.sort(key=keys[self.sort_column], reverse=self.sort_reverse)
        for key, heading, _, _ in self.COLUMNS:
            arrow = ("  v" if self.sort_reverse else "  ^") if key == self.sort_column else ""
            self.tree.heading(key, text=heading + arrow)

    def _populate(self):
        manager = self.app.manager
        is_modded = manager.is_modded if manager else (lambda a: False)
        keep = self.current.asset if self.current else None
        self.tree.delete(*self.tree.get_children())
        total = len(roster.ALL_FIELDS)
        for i, p in enumerate(self.view):
            modded = is_modded(p.asset)
            added = self._is_added(p.asset)
            xp = self.experience.get(p.uid)
            self.tree.insert("", "end", iid=str(i),
                             values=(ADDED if added else (CHECK if modded else ""),
                                     p.name, p.team,
                                     p.archetype, p.slot, f"{p.stored_fields}/{total}",
                                     "-" if xp is None else f"{xp:,}",
                                     self._level_text(xp)),
                             tags=self._row_tags(added, modded))
        self.app.set_status(f"Showing {len(self.view)} of {len(self.players)} players")
        if keep:
            for i, p in enumerate(self.view):
                if p.asset == keep:
                    self.tree.selection_set(str(i))
                    self.tree.see(str(i))
                    break

    def _refresh_row(self, entry):
        manager = self.app.manager
        if manager is None:
            return
        modded = manager.is_modded(entry.asset)
        added = self._is_added(entry.asset)
        for i, p in enumerate(self.view):
            if p.asset == entry.asset and self.tree.exists(str(i)):
                values = list(self.tree.item(str(i), "values"))
                values[0] = ADDED if added else (CHECK if modded else "")
                xp = self.experience.get(entry.uid)
                values[6] = "-" if xp is None else f"{xp:,}"
                values[7] = self._level_text(xp)
                self.tree.item(str(i), values=values,
                               tags=self._row_tags(added, modded))
                break

    def _is_added(self, asset: str) -> bool:
        record = self.app.manager.mod_record(asset) if self.app.manager else None
        return record is not None and record.is_added

    @staticmethod
    def _row_tags(added: bool, modded: bool) -> tuple:
        if added:
            return ("added",)
        return ("modded",) if modded else ()

    # ------------------------------------------------------------- select

    def _selected(self):
        sel = self.tree.selection()
        if not sel:
            return None
        try:
            return self.view[int(sel[0])]
        except (ValueError, IndexError):
            return None

    def _on_select(self):
        entry = self._selected()
        if entry is None or self.app.manager is None:
            return
        self.current = entry
        manager = self.app.manager

        def work():
            return manager.player_fields(entry.asset), manager.player_identity(entry.asset)

        def done(result):
            if self.current is not entry:
                return
            fields, identity = result
            for key, row in self.rows.items():
                row.load(fields[key])
            editable = identity["editable"]
            self.identity[roster.TEAM].set_values(manager.teams())
            for key, row in self.identity.items():
                if key == roster.FIRST_NAME:
                    row.load(identity["first_name"], editable["name"])
                elif key == roster.LAST_NAME:
                    row.load(identity["last_name"], editable["name"])
                elif key == roster.SHORT_NAME:
                    row.load(identity["short_name"], editable["short_name"])
                elif key == roster.TEAM:
                    row.load(identity["team"], editable["team"])
                elif key == "Facts":
                    row.load(identity["facts"], editable["facts"])
                elif key == "DidYouKnow":
                    row.load(identity["did_you_know"], editable["did_you_know"])
            self._describe(entry)
            self._show_xp(entry)
            self._set_enabled(True)
            self._show_animations(entry)
            any_editable = (any(r.stored for r in self.rows.values())
                            or any(r.stored for r in self.identity.values()))
            self.btn_save.configure(state="normal" if any_editable else "disabled")
            self.btn_reset.configure(state="normal" if any_editable else "disabled")
            self.btn_restore.configure(
                state="normal" if manager.is_modded(entry.asset) else "disabled")

        self.app.worker.submit(work, done, self.app.report_error)

    # --------------------------------------------------- animation sets

    def _show_animations(self, entry):
        """Fill the source list for the chosen action and say what he has now."""
        manager = self.app.manager
        if entry is None or manager is None:
            return
        action = self.anim_action_var.get()
        self.anim_note.configure(text="Reading animation sets...")

        def work():
            return manager.animation_sources(action), manager.player_animations(entry.asset)

        def done(result):
            if self.current is not entry or self.anim_action_var.get() != action:
                return
            sources, current = result
            self._anim_sources = {STOCK_ANIMATIONS: ""}
            for src in sources:
                if src.asset != entry.asset:
                    self._anim_sources[f"{src.name} ({src.team or 'no team'})"] = src.asset
            self.anim_source_box.configure(values=list(self._anim_sources))
            now = current.get(action, "")
            label = STOCK_ANIMATIONS
            if now == "picked":
                note = "Now: a set picked move by move."
            elif now and now != "own":
                label = next((k for k, v in self._anim_sources.items() if v == now),
                             STOCK_ANIMATIONS)
                note = f"Now: copied from {now.rsplit('/', 1)[-1].removesuffix('.uasset')}."
            elif now == "own":
                note = "Now: his own shipped signature set."
            else:
                note = "Now: the stock set every player inherits from _Default."
            self.anim_source_var.set(label)
            self.anim_note.configure(
                text=f"{note} {len(sources)} player(s) have their own {action} set. "
                     "The signature move is mixed in with the ordinary ones.")

        self.app.worker.submit(work, done, self.app.report_error)

    def _pick_moves(self):
        """Open the move-by-move editor for the chosen action."""
        entry = self.current
        manager = self.app.manager
        if entry is None or manager is None:
            return
        action = self.anim_action_var.get()

        def work():
            return manager.animation_moves(entry.asset, action), manager.move_pool(action)

        def done(result):
            from ui.moves import MovesDialog
            moves, pool = result
            dialog = MovesDialog(self.winfo_toplevel(), entry.name, action, moves, pool)
            self.wait_window(dialog)
            if dialog.result is None:
                return
            chosen = dialog.result or None          # [] means the shipped set
            name = entry.name

            def save():
                return manager.set_animation_moves(entry.asset, action, chosen)

            def saved(_record):
                what = (f"a picked {action} set ({len(chosen)} moves)" if chosen
                        else f"the shipped {action} set")
                self._reload_players(f"{name} now uses {what}.")
                self._show_animations(entry)

            self.app.worker.submit(save, saved, self.app.report_error)

        self.app.worker.submit(work, done, self.app.report_error)

    def _apply_animations(self):
        entry = self.current
        manager = self.app.manager
        if entry is None or manager is None:
            return
        action = self.anim_action_var.get()
        source = self._anim_sources.get(self.anim_source_var.get(), "")
        name = entry.name

        def work():
            return manager.copy_animation_set(entry.asset, source or None, [action])

        def done(_record):
            what = (f"{self.anim_source_var.get()}'s {action} set" if source
                    else f"the shipped {action} set")
            self._reload_players(f"{name} now uses {what}.")
            self._show_animations(entry)

        self.app.worker.submit(work, done, self.app.report_error)

    def _describe(self, entry):
        manager = self.app.manager
        record = manager.mod_record(entry.asset) if manager else None
        editable = sum(1 for r in self.rows.values() if r.stored)
        lines = [
            f"{entry.name}   (#{entry.slot})",
            f"{entry.team}  |  {entry.archetype or 'no archetype'}",
            f"{editable} of {len(self.rows)} attributes stored in this asset and editable.",
        ]
        if entry.is_variant:
            base = entry.parent.rsplit("/", 1)[-1].removesuffix(".uasset")
            lines.append(f"Alternate-team entry; inherits from {base}. "
                         "Editing that base player also changes this one.")
        if record is not None and record.is_added:
            donor = (record.added.get("donor") or "").rsplit("/", 1)[-1].removesuffix(".uasset")
            lines.append(f"ADDED by this app as {record.added.get('uid', '')}"
                         + (f", copied from {donor}." if donor else "."))
            owned = len(manager.added_companions(entry.asset))
            if owned:
                lines.append(f"Owns {owned} texture(s) and material(s) - repaint them "
                             "in the Textures tab, under Added Players.")
            else:
                lines.append("Shares the donor's textures; repainting them would "
                             "change the donor too.")
            lines.append('"Restore this player" removes them from the roster again.')
            if record.edits or record.identity:
                lines.append(f"Edited since - {record.summary}, {record.applied_text}")
        elif record is not None:
            lines.append(f"EDITED - {record.summary}, {record.applied_text}")
        else:
            lines.append("Unmodified.")
        self.header_var.set("\n".join(lines))
        self._show_card(entry)

    def _show_card(self, entry):
        """Put the player's card in the card editor."""
        manager = self.app.manager
        if manager is None:
            return
        xp = self.experience.get(entry.uid) if entry is not None else None
        rank = (savegame.level_of(xp, self.thresholds) - 1) if xp is not None else None

        def work():
            return manager.card_parts(entry.asset), manager.player_rarity(entry.asset)

        def done(result):
            if self.current is not entry:
                return
            parts, rarity = result
            self.card_editor.show(parts, rarity, rank)

        self.app.worker.submit(work, done, lambda *_: None)

    # ----------------------------------------------------------------- XP

    def _level_text(self, experience):
        if experience is None:
            return ""
        return savegame.level_name(savegame.level_of(experience, self.thresholds))

    def _show_xp(self, entry):
        """Load one player's XP into the panel, or clear it."""
        known = entry is not None and entry.uid in self.experience
        value = self.experience[entry.uid] if known else None
        self._syncing_xp = True
        try:
            self.xp_var.set("" if value is None else str(value))
            self.level_var.set(self._level_text(value))
        finally:
            self._syncing_xp = False
        self._set_xp_enabled(known)
        if known:
            self.xp_note.configure(
                text=savegame.describe_level(value, self.thresholds), foreground=ui_theme.QUIET)
        elif not self.experience:
            self.xp_note.configure(text=self.save_note or "No save file loaded.",
                                   foreground=ui_theme.CHANGED)
        elif entry is None:
            self.xp_note.configure(text=self.save_note, foreground=ui_theme.QUIET)
        else:
            self.xp_note.configure(
                text=f"{entry.name} is not in the save file yet - play a game with "
                     "them once and they will appear here.", foreground=ui_theme.CHANGED)

    def _current_xp(self):
        """The XP typed into the box, or None when it is blank or not a number."""
        text = self.xp_var.get().strip()
        if not text:
            return None
        try:
            return max(0, int(float(text)))
        except ValueError:
            return None

    def _xp_typed(self):
        if self._syncing_xp:
            return
        value = self._current_xp()
        self._syncing_xp = True
        try:
            if value is None:
                self.level_var.set("")
                self.xp_note.configure(text="Enter a whole number of XP.",
                                       foreground=ui_theme.CHANGED)
            else:
                self.level_var.set(self._level_text(value))
                self.xp_note.configure(
                    text=savegame.describe_level(value, self.thresholds),
                    foreground=ui_theme.QUIET)
        finally:
            self._syncing_xp = False

    def _level_picked(self):
        """Picking bronze, silver or gold fills in that level's XP total."""
        if self._syncing_xp:
            return
        try:
            level = list(savegame.LEVEL_NAMES).index(self.level_var.get()) + 1
        except ValueError:
            return
        self.xp_var.set(str(self.thresholds[level - 1]))

    def _write_xp(self, apply, message: str):
        """Run a save-file edit on the worker, then refresh what it changed."""
        manager = self.app.manager
        if manager is None:
            return

        def work():
            changed = apply(manager)
            return changed, self._read_save(manager)

        def done(result):
            changed, (experience, thresholds, note) = result
            self.experience = experience
            self.thresholds = thresholds
            self.save_note = note
            self._populate()
            self._show_xp(self.current)
            self.app.set_status(message.format(changed=changed))

        self.app.worker.submit(work, done, self.app.report_error)

    def _save_xp(self):
        entry = self.current
        manager = self.app.manager
        if entry is None or manager is None or entry.uid not in self.experience:
            return
        value = self._current_xp()
        if value is None:
            messagebox.showerror("Player XP", "Enter a whole number of XP.")
            return
        if value == self.experience[entry.uid]:
            messagebox.showinfo("Player XP", f"{entry.name} already has {value:,} XP.")
            return
        if not self._confirm_save_write(
                f"Set {entry.name}'s XP to {value:,} "
                f"({savegame.describe_level(value, self.thresholds)})?"):
            return
        self._write_xp(lambda m: m.set_character_experience(entry.uid, value),
                       f"{entry.name}: XP set to {value:,}.")

    def _max_this_xp(self):
        entry = self.current
        if entry is None or entry.uid not in self.experience:
            return
        top = self.thresholds[-1]
        if not self._confirm_save_write(
                f"Take {entry.name} to {savegame.level_name(savegame.MAX_LEVEL)} "
                f"({top:,} XP)?"):
            return
        self._write_xp(lambda m: m.set_character_experience(entry.uid, top),
                       f"{entry.name}: maxed out at {top:,} XP.")

    def _max_all_xp(self):
        if not self.experience:
            return
        top = self.thresholds[-1]
        if not self._confirm_save_write(
                f"Take all {len(self.experience)} players in the save to "
                f"{savegame.level_name(savegame.MAX_LEVEL)} ({top:,} XP)?"):
            return
        self._write_xp(lambda m: m.max_character_experience(),
                       "{changed} player(s) maxed out at " + f"{top:,} XP.")

    def _toggle_unlock(self):
        manager = self.app.manager
        if manager is None:
            return
        on = self.unlock_var.get()
        if on and not messagebox.askokcancel(
                "Unlock players", UNLOCK_TEXT, parent=self.winfo_toplevel()):
            self.unlock_var.set(False)
            return

        def done(_):
            self.app.set_status("Extra card packs are on. Save, then play one Exhibition "
                                "match." if on else "Card packs are back to normal.")
            if hasattr(self.app, "refresh_mod_state"):
                self.app.refresh_mod_state()

        def failed(exc, *rest):
            self.unlock_var.set(manager.unlock_packs)
            self.app.report_error(exc, *rest)

        self.app.worker.submit(lambda: manager.set_unlock_packs(on), done, failed)

    def _set_all_xp(self):
        if not self.experience:
            return
        dialog = SetAllXPDialog(self.winfo_toplevel(), self.thresholds,
                                len(self.view), len(self.experience))
        self.wait_window(dialog)
        if dialog.result is None:
            return
        value, scope = dialog.result
        uids = None
        if scope == "filtered":
            uids = [p.uid for p in self.view if p.uid in self.experience]
            if not uids:
                messagebox.showinfo(
                    "Player XP", "None of the listed players are in the save file.")
                return
        count = len(uids) if uids is not None else len(self.experience)
        if not self._confirm_save_write(
                f"Set XP to {value:,} "
                f"({savegame.describe_level(value, self.thresholds)}) "
                f"for {count} player(s)?"):
            return
        self._write_xp(lambda m: m.set_all_character_experience(value, uids),
                       "{changed} player(s) set to " + f"{value:,} XP.")

    def _confirm_save_write(self, question: str) -> bool:
        return messagebox.askyesno(
            "Player XP",
            question
            + "\n\nThis writes your save file, so close the game first - it "
              "rewrites the save when it exits.\n\nThe save being replaced is "
              "copied to the app's savegames folder, and "
              '"Restore a save backup..." puts it back.')

    def _restore_save(self):
        manager = self.app.manager
        if manager is None:
            return
        if not manager.save_game_backups():
            messagebox.showinfo("Player XP",
                                "There are no save backups yet - one is taken "
                                "automatically before every XP change.")
            return
        path = filedialog.askopenfilename(
            title="Restore a save backup", initialdir=str(manager.save_backups_dir),
            filetypes=[("Save files", "*.sav"), ("All files", "*.*")])
        if not path:
            return
        if not messagebox.askyesno(
                "Player XP",
                f"Put {path.replace(chr(92), '/').rsplit('/', 1)[-1]} back as your "
                "save file?\n\nThe save it replaces is copied aside as well. "
                "Close the game first."):
            return

        def work():
            manager.restore_save_game(path)
            return self._read_save(manager)

        def done(result):
            self.experience, self.thresholds, self.save_note = result
            self._populate()
            self._show_xp(self.current)
            self.app.set_status("Save file restored from backup.")

        self.app.worker.submit(work, done, self.app.report_error)

    # ----------------------------------------------------------- save file

    def _refresh_save_path(self):
        """Show which save file is being edited, and how it was chosen."""
        manager = self.app.manager
        if manager is None:
            self.save_path_var.set("-")
            return
        path = manager.configured_save_path
        text = str(path) if path else "none"
        if len(text) > 46:                              # keep the row one line
            text = "..." + text[-43:]
        if manager.using_default_save:
            text += "  (default)"
        elif path is not None and not path.is_file():
            text += "  (missing)"
        self.save_path_var.set(text)
        self.btn_save_default.configure(
            state="disabled" if manager.using_default_save else "normal")

    def _switch_save(self, path, status: str):
        """Point the app at `path` (None for the default) and reload the XP."""
        manager = self.app.manager
        if manager is None:
            return
        try:
            manager.set_save_path(path)
        except savegame.SaveError as exc:
            messagebox.showerror("Save file", str(exc))
            return
        except Exception as exc:
            messagebox.showerror("Save file", f"That file could not be read: {exc}")
            return
        self._refresh_save_path()
        self._reload_save(status)

    def _reload_save(self, status: str):
        """Re-read the current save file on the worker and refresh the tab."""
        manager = self.app.manager
        if manager is None:
            return

        def done(result):
            self.experience, self.thresholds, self.save_note = result
            self._populate()
            self._show_xp(self.current)
            self._set_roster_tools_enabled(True)
            self._refresh_save_path()
            self.app.set_status(status)

        self.app.worker.submit(lambda: self._read_save(manager), done,
                               self.app.report_error)

    def _choose_save(self):
        """Pick any NBA Playgrounds save file, wherever it is kept."""
        manager = self.app.manager
        if manager is None:
            return
        current = manager.configured_save_path
        start = current.parent if current else savegame.save_dir()
        path = filedialog.askopenfilename(
            title="Choose a save file to edit",
            initialdir=str(start if Path(start).is_dir() else Path.home()),
            filetypes=[("Save files", "*.sav"), ("All files", "*.*")])
        if not path:
            return
        if not savegame.looks_like_save(path):
            messagebox.showerror(
                "Save file",
                f"{Path(path).name} is not an Unreal save file.\n\n"
                "NBA Playgrounds saves are named NBAPlaygrounds.sav and start "
                'with "GVAS".')
            return
        self._switch_save(path, f"Editing {Path(path).name}.")

    def _use_default_save(self):
        self._switch_save(None, "Back to the game's own save file.")

    # ------------------------------------------------------------ actions

    def _save(self):
        entry = self.current
        manager = self.app.manager
        if entry is None or manager is None:
            return

        invalid = [r.spec.label for r in self.rows.values()
                   if r.stored and r.var.get().strip() and r.current() is None]
        if invalid:
            messagebox.showerror("Roster editor",
                                 "These fields are not valid numbers:\n\n" +
                                 "\n".join(invalid[:10]))
            return

        edits = {key: row.current() for key, row in self.rows.items() if row.changed()}
        identity = {}
        for key, row in self.identity.items():
            if not row.changed():
                continue
            if key == roster.FIRST_NAME:
                identity["first_name"] = row.current()
            elif key == roster.LAST_NAME:
                identity["last_name"] = row.current()
            elif key == roster.SHORT_NAME:
                identity["short_name"] = row.current()
            elif key == roster.TEAM:
                identity["team"] = row.current()
            elif key == "Facts":
                identity["facts"] = row.current()
            elif key == "DidYouKnow":
                identity["did_you_know"] = row.current()

        if not edits and not identity:
            messagebox.showinfo("Roster editor", "Nothing has been changed.")
            return

        clamped = [r.spec.label for k, r in self.rows.items()
                   if k in edits and roster.clamp(r.spec, edits[k]) != edits[k]]
        if clamped and not messagebox.askyesno(
                "Roster editor",
                "These values are outside the expected range and will be clamped:\n\n"
                + "\n".join(clamped[:10]) + "\n\nContinue?"):
            return

        name = entry.name

        def work():
            return manager.edit_player(entry.asset, edits, identity, label=name)

        def done(record):
            if record is None:
                message = f"{name}: values matched the original, mod removed."
            else:
                message = (f"{name}: {record.change_count} change(s) saved. "
                           f"{manager.roster_mod_count} player(s) edited.")
            self._reload_players(message)

        self.app.worker.submit(work, done, self.app.report_error)

    def _rating_tools(self):
        if self.app.manager is None:
            return
        from ui.ratings import RatingsWindow
        RatingsWindow(self.winfo_toplevel(), self.app,
                      on_change=lambda: self._reload_players())

    def _reload_players(self, status: str | None = None):
        """Re-read the roster after an edit, keeping the selection."""
        manager = self.app.manager
        keep = self.current.asset if self.current else None

        def done(players):
            self.players = players
            self._apply_filter()
            if keep:
                for i, p in enumerate(self.view):
                    if p.asset == keep:
                        self.tree.selection_set(str(i))
                        self.tree.see(str(i))
                        break
            self.app.refresh_mod_state()
            if status:
                self.app.set_status(status)

        self.app.worker.submit(manager.players, done, self.app.report_error)

    def _reset(self):
        for row in self.rows.values():
            row.reset()
        for row in self.identity.values():
            row.reset()
        self.app.set_status("Fields reset to their saved values.")

    def _restore(self):
        entry = self.current
        manager = self.app.manager
        if entry is None or manager is None or not manager.is_modded(entry.asset):
            return
        added = self._is_added(entry.asset)
        if added:
            owned = len(manager.added_companions(entry.asset))
            art = (f" Their {owned} own texture(s) and material(s) go with them."
                   if owned else "")
            question = (f"Remove {entry.name} from the roster?\n\n"
                        "The player and every edit made to them are deleted, and "
                        "the roster goes back to what it was before they were "
                        f"added.{art}\n\nIf your save already knows them, an empty, "
                        "hidden player keeps their slot: the game crashes without it.")
            done_text = f"{entry.name} removed from the roster."
        else:
            question = f"Restore the original attributes for {entry.name}?"
            done_text = f"{entry.name} restored."
        if not messagebox.askyesno("Roster editor", question):
            return

        def done(_):
            self.current = None
            self._reload_players(done_text)
            if added:
                self.app.invalidate_textures()

        self.app.worker.submit(lambda: manager.restore(entry.asset), done,
                               self.app.report_error)

    # --------------------------------------------------------- add a player

    def _add_player(self):
        manager = self.app.manager
        if manager is None or not self.players:
            return
        try:
            donors = manager.donor_candidates()
            teams = manager.teams()
            cuts = manager.cut_players()
            slot = manager.next_character_slot()
            parts = manager.appearance_parts()
        except Exception as exc:
            self.app.report_error(exc)
            return

        dialog = AddPlayerDialog(self, donors, teams, cuts, slot, parts,
                                 self.current.asset if self.current else None)
        self.wait_window(dialog)
        if not dialog.result:
            return
        choice = dialog.result
        cut = choice["cut"]
        donor = choice["donor"]

        def work():
            # A cut player contributes whatever art of theirs survived, but the
            # fields stay the dialog's, so anything renamed or moved there wins.
            # Their own art also rules out cloning the donor's over the top.
            number = choice.get("jersey_number", "")
            record = manager.add_player(
                donor.asset, choice["first_name"], choice["last_name"],
                short_name=choice["short_name"], team=choice["team"],
                index=choice["index"],
                models=cut.models if cut else None,
                icons=cut.icons if cut else None,
                head_mesh=choice["head_mesh"], body_mesh=choice["body_mesh"],
                outfit_mesh=choice["outfit_mesh"],
                own_art=choice["own_art"] and cut is None,
                apply=not number)
            if number:
                try:
                    manager.give_own_jersey(record.asset, number=number,
                                            name=choice["last_name"], apply=False)
                except Exception as exc:          # the player is added either way
                    record.added["jersey_error"] = str(exc)
                manager.rebuild_mod_pak()
            return record

        def done(record):
            name = record.label or "The new player"
            self.search_var.set("")
            self.team_var.set("All")
            self.modded_only.set(False)
            self.current = None
            extra = ""
            if record.added.get("own_art"):
                owned = len(manager.added_companions(record.asset))
                extra = (f" {owned} texture(s) and material(s) of their own are "
                         "in the Textures tab, under Added Players.")
            jersey = record.added.get("jersey")
            if jersey:
                extra += f" Own #{jersey.get('number')} jersey made."
            elif record.added.get("jersey_error"):
                extra += f" Own jersey not made: {record.added.pop('jersey_error')}"
            self._reload_players(
                f"{name} added as #{record.added.get('index', '?'):03d}. "
                f"Restart the game to see them.{extra}")
            self.app.invalidate_textures()
            self.after(200, lambda: self._select_asset(record.asset))

        self.app.worker.submit(work, done, self.app.report_error)

    def _select_asset(self, asset: str):
        for i, p in enumerate(self.view):
            if p.asset == asset:
                self.tree.selection_set(str(i))
                self.tree.see(str(i))
                break

    def _copy_from(self):
        entry = self.current
        manager = self.app.manager
        if entry is None or manager is None:
            messagebox.showinfo("Roster editor", "Select the player to copy onto first.")
            return
        others = [p for p in self.players if p.asset != entry.asset]
        if not others:
            return
        dialog = CopyDialog(self.winfo_toplevel(), others, entry.name)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        source, keys, include_identity = dialog.result
        if not keys and not include_identity:
            messagebox.showinfo("Roster editor", "Nothing selected to copy.")
            return

        def work():
            return manager.copy_player_attributes(source.asset, entry.asset, keys,
                                                  include_identity)

        def done(result):
            record, skipped = result
            note = f" {len(skipped)} not stored on the target." if skipped else ""
            if record is None:
                message = f"{entry.name} already matched {source.name}.{note}"
            else:
                message = (f"Copied {record.change_count} value(s) from {source.name} "
                           f"to {entry.name}.{note}")
            self._reload_players(message)

        self.app.worker.submit(work, done, self.app.report_error)

    def _apply_all(self):
        manager = self.app.manager
        if manager is None or not self.players:
            return
        dialog = ApplyAllDialog(self.winfo_toplevel(), len(self.view), len(self.players))
        self.wait_window(dialog)
        if dialog.result is None:
            return
        spec, value, scope = dialog.result
        targets = [p.asset for p in (self.view if scope == "filtered" else self.players)]
        if not messagebox.askyesno(
                "Apply to all",
                f"Set {spec.label} to {value:g} for {len(targets)} player(s)?"):
            return

        self.app.progress.configure(value=0, maximum=100)

        def progress(done, total, asset):
            self.app.worker.post(self.app._batch_progress, "Applying", done, total)

        def work():
            return manager.apply_field_to_all({spec.key: value}, targets, progress)

        def done(result):
            changed, skipped, errors = result
            self.app.progress.configure(value=0)
            self._reload_players(f"{spec.label} set to {value:g} for {changed} "
                                 f"player(s); {skipped} skipped.")
            if errors:
                messagebox.showwarning(
                    "Apply to all",
                    f"{changed} changed, {len(errors)} failed.\n\n" +
                    "\n".join(f"{a.rsplit('/', 1)[-1]}: {m}" for a, m in errors[:8]))

        self.app.worker.submit(work, done, self.app.report_error)

    def _export_roster(self):
        manager = self.app.manager
        if manager is None or not self.players:
            return
        path = filedialog.asksaveasfilename(
            title="Export roster", defaultextension=".json",
            initialfile="nba_playgrounds_roster.json",
            filetypes=[("Roster JSON", "*.json"), ("Spreadsheet CSV", "*.csv")])
        if not path:
            return
        scope = self.view if len(self.view) != len(self.players) else None
        targets = [p.asset for p in scope] if scope else None
        self.app.progress.configure(value=0, maximum=100)

        def progress(done, total, asset):
            self.app.worker.post(self.app._batch_progress, "Exporting", done, total)

        def work():
            return manager.export_roster(path, targets, progress)

        def done(count):
            self.app.progress.configure(value=0)
            self.app.set_status(f"Exported {count} player(s) to {path}")

        self.app.worker.submit(work, done, self.app.report_error)

    def _import_roster(self):
        manager = self.app.manager
        if manager is None:
            return
        path = filedialog.askopenfilename(
            title="Import roster",
            filetypes=[("Roster files", "*.json *.csv"), ("All files", "*.*")])
        if not path:
            return
        sync = False
        if manager.is_update_sheet(path):
            answer = messagebox.askyesnocancel(
                "Import update sheet",
                "This is an update sheet: it names players and lists only what "
                "changes. It is added on top of your own edits.\n\n"
                "Also set gameplay ratings to match any card stats it changes?\n\n"
                "Yes - apply and sync   No - apply only   Cancel - stop")
            if answer is None:
                return
            sync = answer
        elif not messagebox.askyesno(
                "Import roster",
                "Apply this roster file?\n\n"
                "Players it does not mention are left alone, and values that a "
                "player's asset cannot store are skipped."):
            return
        self.app.progress.configure(value=0, maximum=100)

        def progress(done, total, asset):
            self.app.worker.post(self.app._batch_progress, "Importing", done, total)

        def work():
            return manager.import_roster(path, progress, sync=sync)

        def done(result):
            self.app.progress.configure(value=0)
            self._reload_players(
                f"Imported: {result['applied']} changed, {result['unchanged']} already "
                f"matching, {len(result['unmatched'])} unmatched.")
            notes = []
            if result["unmatched"]:
                notes.append("No player matched: " + ", ".join(result["unmatched"][:6]))
            if result["errors"]:
                notes.append("\n".join(f"{a.rsplit('/', 1)[-1]}: {m}"
                                       for a, m in result["errors"][:6]))
            if result["locked_fields"]:
                notes.append(
                    f"{len(result['locked_fields'])} attribute(s) were skipped for "
                    "players whose asset does not store them.")
            if notes:
                messagebox.showinfo("Import roster", "\n\n".join(notes))

        self.app.worker.submit(work, done, self.app.report_error)

    def _restore_all(self):
        manager = self.app.manager
        if manager is None:
            return
        assets = [a for a in manager.modded_assets()
                  if manager.mod_record(a) and manager.mod_record(a).kind == "roster"]
        if not assets:
            messagebox.showinfo("Roster editor", "No players have been edited.")
            return
        # Added players are roster mods too, and restoring one deletes it. Say
        # so plainly rather than letting a bulk revert quietly shrink the roster.
        added = [a for a in assets if self._is_added(a)]
        warning = ""
        if added:
            names = ", ".join(sorted(manager.mod_record(a).label for a in added))
            warning = (f"\n\nThis also removes {len(added)} added player(s) from the "
                       f"roster entirely: {names}.")
        if not messagebox.askyesno(
                "Roster editor",
                f"Restore original attributes for all {len(assets)} edited player(s)?"
                f"{warning}\n\nTexture mods are not affected."):
            return

        def work():
            for asset in assets[:-1]:
                manager.restore(asset, apply=False)
            manager.restore(assets[-1], apply=True)
            return len(assets)

        def done(count):
            self._reload_players(f"Restored {count} player(s).")

        self.app.worker.submit(work, done, self.app.report_error)
