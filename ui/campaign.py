"""Campaign tab - rewrite the 13-tournament bracket.

The screen edits one dictionary, `self.edits`, in exactly the shape
`ModManager.apply_campaign` takes: `{uid: {"CrazyEventToUnlock": ...,
"rounds": {index: {field: value}}}}`. Only what the user actually changed is
in it, so the shipped bracket stays the baseline and "restore" is a deletion
rather than a second set of values to keep straight.

Two lists and a form: the 13 tournaments, the 4 rounds of the selected one,
and the round editor. Every dropdown is filled from the package's own name
table by way of `campaign.enum_values`, so nothing the game does not define can
be picked, and the opponent pickers list the live roster - added players
included, since the writer will add the import for them.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import json
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from nbapg import campaign

from ui.roster import ScrollableFrame
from ui import theme as ui_theme

CHANGED_COLOUR = ui_theme.CHANGED
QUIET_COLOUR = ui_theme.QUIET
BRACKET_TYPES = [("Campaign bracket", "*.json"), ("All files", "*.*")]

# The tournament-level and round-level fields the tab edits, as
# (property name, enum name, label).
TOURNAMENT_FIELDS = (
    ("CrazyEventToUnlock", "ECrazyEvents", "Crazy Event unlocked"),
)
ROUND_FIELDS = (
    ("RoundAILevel", "EAILevel", "AI level"),
    ("RoundRarity", "EPlayerRarity", "Opponent rarity"),
    ("MatchDuration", "EMatchTimeConfigs", "Match length"),
    ("ChallengeType", "ETournamentChallengeTypesEnum", "Challenge"),
)


class CampaignTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.loaded = False

        self.bracket: campaign.Campaign | None = None   # the shipped baseline
        self.edits: dict[str, dict] = {}
        self.players: list = []                         # roster.PlayerEntry
        self.player_labels: list[str] = []
        self.label_to_class: dict[str, str] = {}
        self.class_to_label: dict[str, str] = {}
        self.enums: dict[str, list[str]] = {}           # enum -> literals
        self.choice_vars: dict[str, tk.StringVar] = {}
        self.opponent_vars: list[tk.StringVar] = []
        self.field_labels: dict[str, ttk.Label] = {}
        self.syncing = False

        self.state_var = tk.StringVar(value="")
        self.round_title_var = tk.StringVar(value="")
        self.challenge_var = tk.StringVar(value="")
        self.description_var = tk.StringVar(value="")
        self.opponent_filter_var = tk.StringVar()

        self._build_ui()

    # ------------------------------------------------------------------ ui

    def _build_ui(self) -> None:
        top = ttk.LabelFrame(self, text="Campaign", padding=6)
        top.pack(fill="x")

        ttk.Label(
            top,
            text="Rewrite who you face, how hard they play, and what each round asks of you.",
            foreground=QUIET_COLOUR).pack(anchor="w")
        row1 = ttk.Frame(top)
        row1.pack(fill="x", pady=(4, 0))

        self.btn_apply = ttk.Button(row1, text="Apply to Game", command=self._apply)
        self.btn_apply.pack(side="right")
        self.btn_restore_all = ttk.Button(row1, text="Restore All",
                                          command=lambda: self._restore(""))
        self.btn_restore_all.pack(side="right", padx=6)
        self.btn_restore_one = ttk.Button(row1, text="Restore Tournament",
                                          command=self._restore_selected)
        self.btn_restore_one.pack(side="right")
        self.btn_swap = ttk.Button(row1, text="Swap with...", command=self._swap)
        self.btn_swap.pack(side="right", padx=(0, 6))
        self.btn_import = ttk.Button(row1, text="Load Bracket...",
                                     command=self._import_bracket)
        self.btn_import.pack(side="right", padx=6)
        self.btn_export = ttk.Button(row1, text="Save Bracket...",
                                     command=self._export_bracket)
        self.btn_export.pack(side="right")
        self.btn_generate = ttk.Button(row1, text="Generate...",
                                       command=self._generate_bracket)
        self.btn_generate.pack(side="right", padx=6)
        self.btn_progress = ttk.Button(row1, text="Progress...",
                                       command=self._progress_window)
        self.btn_progress.pack(side="right")

        row2 = ttk.Frame(top)
        row2.pack(fill="x", pady=(6, 0))
        ttk.Label(row2, textvariable=self.state_var,
                  foreground=CHANGED_COLOUR).pack(side="left")

        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(8, 0))

        left = ttk.Frame(panes)
        middle = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left, weight=0)
        panes.add(middle, weight=0)
        panes.add(right, weight=1)

        ttk.Label(left, text="Tournament").pack(anchor="w")
        self.tournament_list = tk.Listbox(left, width=26, height=22,
                                          exportselection=False, activestyle="none")
        self.tournament_list.pack(fill="both", expand=True, pady=(2, 0))
        self.tournament_list.bind("<<ListboxSelect>>",
                                  lambda e: self._on_tournament())

        ttk.Label(middle, text="Round").pack(anchor="w")
        self.round_list = tk.Listbox(middle, width=22, height=22,
                                     exportselection=False, activestyle="none")
        self.round_list.pack(fill="both", expand=True, pady=(2, 0))
        self.round_list.bind("<<ListboxSelect>>", lambda e: self._show_round())

        header = ttk.Frame(right)
        header.pack(fill="x")
        self.round_title = ttk.Label(header, textvariable=self.round_title_var,
                                     font=("Segoe UI", 10, "bold"))
        self.round_title.pack(anchor="w")

        self.form = ScrollableFrame(right)
        self.form.pack(fill="both", expand=True, pady=(6, 0))
        self.form.inner.columnconfigure(1, weight=1)
        self._build_form(self.form.inner)

    def _build_form(self, form: ttk.Frame) -> None:
        row = 0

        # --- opponents
        ttk.Label(form, text="Opponents", font=("Segoe UI", 9, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(0, 2))
        row += 1

        finder = ttk.Frame(form)
        finder.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 4))
        ttk.Label(finder, text="Find", foreground=QUIET_COLOUR).pack(side="left")
        entry = ttk.Entry(finder, textvariable=self.opponent_filter_var, width=24)
        entry.pack(side="left", padx=(4, 0))
        entry.bind("<Escape>", lambda e: self.opponent_filter_var.set(""))
        self.opponent_filter_var.trace_add("write", lambda *_: self._filter_players())
        ttk.Label(finder, text="narrows both lists", foreground=QUIET_COLOUR).pack(
            side="left", padx=(6, 0))
        row += 1

        self.opponent_boxes: list[ttk.Combobox] = []
        for slot in range(campaign.OPPONENTS_PER_ROUND):
            label = ttk.Label(form, text=f"Player {slot + 1}", width=21, anchor="w")
            label.grid(row=row, column=0, sticky="w", pady=2)
            var = tk.StringVar()
            box = ttk.Combobox(form, textvariable=var, state="readonly", width=46)
            box.grid(row=row, column=1, sticky="ew", pady=2)
            box.bind("<<ComboboxSelected>>",
                     lambda e, s=slot: self._on_opponent(s))
            self.opponent_vars.append(var)
            self.opponent_boxes.append(box)
            self.field_labels[f"opponent{slot}"] = label
            row += 1

        # The two opponents' cards, read from the game's own paks.
        cards = ttk.Frame(form)
        cards.grid(row=row, column=1, sticky="w", pady=(4, 2))
        self.opponent_cards = [ttk.Label(cards) for _ in range(campaign.OPPONENTS_PER_ROUND)]
        for label in self.opponent_cards:
            label.pack(side="left", padx=(0, 8))
        self._opponent_photos: list = [None] * campaign.OPPONENTS_PER_ROUND
        self._opponents_shown: list[str] = [""] * campaign.OPPONENTS_PER_ROUND
        row += 1

        # --- round rules
        ttk.Label(form, text="Round", font=("Segoe UI", 9, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 2))
        row += 1

        for name, enum, title in ROUND_FIELDS:
            label = ttk.Label(form, text=title, width=21, anchor="w")
            label.grid(row=row, column=0, sticky="w", pady=2)
            var = tk.StringVar()
            box = ttk.Combobox(form, textvariable=var, state="readonly", width=46)
            box.grid(row=row, column=1, sticky="ew", pady=2)
            box.bind("<<ComboboxSelected>>",
                     lambda e, n=name, en=enum: self._on_choice(n, en, False))
            self.choice_vars[name] = var
            self.field_labels[name] = label
            setattr(self, f"box_{name}", box)
            row += 1

        label = ttk.Label(form, text="Challenge target", width=21, anchor="w")
        label.grid(row=row, column=0, sticky="w", pady=2)
        self.field_labels[campaign.CHALLENGE_VALUE] = label
        self.challenge_box = ttk.Spinbox(form, from_=0, to=999, width=8,
                                         textvariable=self.challenge_var,
                                         command=self._on_challenge_value)
        self.challenge_box.grid(row=row, column=1, sticky="w", pady=2)
        self.challenge_var.trace_add("write", lambda *_: self._on_challenge_value())
        row += 1

        label = ttk.Label(form, text="Description", width=21, anchor="w")
        label.grid(row=row, column=0, sticky="nw", pady=2)
        self.field_labels[campaign.CHALLENGE_DESCRIPTION] = label
        self.description_box = ttk.Entry(form, textvariable=self.description_var,
                                         width=46)
        self.description_box.grid(row=row, column=1, sticky="ew", pady=2)
        self.description_var.trace_add("write", lambda *_: self._on_description())
        row += 1
        ttk.Label(form, text="Shown on the round card. The target above is a separate "
                            "number - the game does not fill it in for you.",
                  foreground=QUIET_COLOUR, wraplength=420, justify="left").grid(
            row=row, column=1, sticky="w", pady=(0, 6))
        row += 1

        # --- tournament
        ttk.Label(form, text="Tournament", font=("Segoe UI", 9, "bold")).grid(
            row=row, column=0, columnspan=2, sticky="w", pady=(10, 2))
        row += 1

        for name, enum, title in TOURNAMENT_FIELDS:
            label = ttk.Label(form, text=title, width=21, anchor="w")
            label.grid(row=row, column=0, sticky="w", pady=2)
            var = tk.StringVar()
            box = ttk.Combobox(form, textvariable=var, state="readonly", width=46)
            box.grid(row=row, column=1, sticky="ew", pady=2)
            box.bind("<<ComboboxSelected>>",
                     lambda e, n=name, en=enum: self._on_choice(n, en, True))
            self.choice_vars[name] = var
            self.field_labels[name] = label
            setattr(self, f"box_{name}", box)
            row += 1

        self.arena_var = tk.StringVar()
        label = ttk.Label(form, text="Arena", width=21, anchor="w")
        label.grid(row=row, column=0, sticky="w", pady=2)
        self.field_labels[campaign.ARENA] = label
        self.arena_box = ttk.Combobox(form, textvariable=self.arena_var, state="readonly",
                                      width=46)
        self.arena_box.grid(row=row, column=1, sticky="ew", pady=2)
        self.arena_box.bind("<<ComboboxSelected>>", lambda e: self._on_arena())
        row += 1

        label = ttk.Label(form, text="Pack reward", width=21, anchor="w")
        label.grid(row=row, column=0, sticky="w", pady=2)
        self.field_labels[campaign.PACKS] = label
        packs_row = ttk.Frame(form)
        packs_row.grid(row=row, column=1, sticky="ew", pady=2)
        self.packs_var = tk.StringVar()
        ttk.Button(packs_row, text="Edit...", command=self._edit_packs).pack(side="left")
        ttk.Label(packs_row, textvariable=self.packs_var, foreground=QUIET_COLOUR).pack(
            side="left", padx=6)
        row += 1

        # The arena's card, read from the game's own paks.
        self.arena_card = ttk.Label(form)
        self.arena_card.grid(row=row, column=1, sticky="w", pady=(6, 2))
        self._arena_photo = None
        self._arena_shown = ""

    # ------------------------------------------------------------- loading

    def load(self) -> None:
        if self.loaded or self.app.manager is None:
            return
        manager = self.app.manager
        self._enable(False)
        self.app.set_status("Reading the tournament bracket...")

        def work():
            return (manager.shipped_campaign(), manager.campaign_edits(),
                    manager.players())

        def done(result):
            self.bracket, self.edits, self.players = result
            self.enums = {enum: campaign.enum_values(self.bracket, enum)
                          for enum in set(campaign.ROUND_ENUMS.values())
                          | set(campaign.TOURNAMENT_ENUMS.values())}
            self._index_players()
            self._fill_choices()
            self._fill_tournaments()
            self.loaded = True
            self._enable(True)
            if not self.tournament_list.curselection():
                self.tournament_list.selection_set(0)
            self._on_tournament()
            self.app.set_status(
                f"{len(self.bracket.tournaments)} tournaments, "
                f"{sum(len(t.rounds) for t in self.bracket.tournaments)} rounds.")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def invalidate(self) -> None:
        """Force a re-read next time the tab is opened."""
        self.loaded = False

    def _enable(self, on: bool) -> None:
        state = "normal" if on else "disabled"
        for widget in (self.btn_apply, self.btn_restore_all, self.btn_restore_one,
                       self.btn_swap, self.btn_export, self.btn_import, self.challenge_box,
                       self.description_box):
            widget.configure(state=state)
        combo = "readonly" if on else "disabled"
        for box in self.opponent_boxes:
            box.configure(state=combo)
        for name, _, _ in ROUND_FIELDS + TOURNAMENT_FIELDS:
            getattr(self, f"box_{name}").configure(state=combo)

    def _index_players(self) -> None:
        """Map every player to the `_C` class name the bracket refers to."""
        self.label_to_class.clear()
        self.class_to_label.clear()
        for player in sorted(self.players, key=lambda p: p.sort_key):
            class_name = f"{player.file_name}_C"
            label = f"{player.name or player.file_name}  ({player.file_name})"
            self.label_to_class[label] = class_name
            self.class_to_label[class_name] = label
        self.player_labels = list(self.label_to_class)

    def _label_for(self, class_name: str) -> str:
        """A player's label, or the raw class name if the roster has no such player."""
        return self.class_to_label.get(class_name, class_name)

    def _fill_choices(self) -> None:
        for name, enum, _ in ROUND_FIELDS + TOURNAMENT_FIELDS:
            values = [campaign.short(v) for v in self.enums.get(enum, [])]
            getattr(self, f"box_{name}").configure(values=values)
        self._filter_players()

    def _filter_players(self) -> None:
        needle = self.opponent_filter_var.get().strip().lower()
        labels = [l for l in self.player_labels if needle in l.lower()] \
            if needle else self.player_labels
        for slot, box in enumerate(self.opponent_boxes):
            # Whoever is in the round stays in the list even when filtered out,
            # so the box never shows a name it cannot offer back.
            current = self.opponent_vars[slot].get()
            values = labels if current in labels or not current else [current] + labels
            box.configure(values=values)

    # ---------------------------------------------------------------- model

    def _tournament(self) -> campaign.Tournament | None:
        if self.bracket is None:
            return None
        selection = self.tournament_list.curselection()
        index = selection[0] if selection else 0
        if not 0 <= index < len(self.bracket.tournaments):
            return None
        return self.bracket.tournaments[index]

    def _round(self) -> campaign.Round | None:
        tournament = self._tournament()
        if tournament is None:
            return None
        selection = self.round_list.curselection()
        index = selection[0] if selection else 0
        if not 0 <= index < len(tournament.rounds):
            return None
        return tournament.rounds[index]

    def _tournament_edit(self, uid: str, create: bool = False) -> dict:
        edit = self.edits.get(uid)
        if edit is None:
            if not create:
                return {}
            edit = self.edits[uid] = {}
        return edit

    def _round_edit(self, uid: str, index: int, create: bool = False) -> dict:
        edit = self._tournament_edit(uid, create)
        rounds = edit.get("rounds")
        if rounds is None:
            if not create:
                return {}
            rounds = edit["rounds"] = {}
        entry = rounds.get(index)
        if entry is None:
            if not create:
                return {}
            entry = rounds[index] = {}
        return entry

    def _value_of(self, tournament: campaign.Tournament, round_: campaign.Round | None,
                  name: str):
        """The value on screen: the edit if there is one, else what ships."""
        if round_ is not None:
            edit = self._round_edit(tournament.uid, round_.index)
            if name in edit:
                return edit[name]
            if name in campaign.ROUND_ENUMS:
                return round_.enums.get(name, "")
            if name == campaign.CHALLENGE_VALUE:
                return round_.challenge_value
            if name == campaign.CHALLENGE_DESCRIPTION:
                return round_.description
            if name == campaign.OPPONENTS_ARRAY:
                return list(round_.opponents)
        edit = self._tournament_edit(tournament.uid)
        if name in edit:
            return edit[name]
        if name == campaign.ARENA:
            return tournament.arena
        return tournament.enums.get(name, "")

    def _is_edited(self, tournament: campaign.Tournament,
                   round_: campaign.Round | None, name: str) -> bool:
        if round_ is not None and name not in ("CrazyEventToUnlock", campaign.ARENA,
                                               campaign.PACKS):
            return name in self._round_edit(tournament.uid, round_.index)
        return name in self._tournament_edit(tournament.uid)

    def _prune(self, uid: str) -> None:
        """Drop an edit entry that no longer changes anything."""
        edit = self.edits.get(uid)
        if edit is None:
            return
        rounds = edit.get("rounds") or {}
        for index in [i for i, entry in rounds.items() if not entry]:
            rounds.pop(index)
        if not rounds:
            edit.pop("rounds", None)
        if not edit:
            self.edits.pop(uid)

    def _record(self, name: str, value, tournament_level: bool) -> None:
        """Store one field, or forget it when it matches what ships."""
        tournament = self._tournament()
        round_ = None if tournament_level else self._round()
        if tournament is None or (round_ is None and not tournament_level):
            return

        if tournament_level:
            shipped = (tournament.arena if name == campaign.ARENA
                       else tournament.enums.get(name, ""))
            target = self._tournament_edit(tournament.uid, create=True)
        else:
            shipped = (round_.enums.get(name, "") if name in campaign.ROUND_ENUMS
                       else round_.challenge_value if name == campaign.CHALLENGE_VALUE
                       else round_.description if name == campaign.CHALLENGE_DESCRIPTION
                       else list(round_.opponents))
            target = self._round_edit(tournament.uid, round_.index, create=True)

        if value == shipped:
            target.pop(name, None)
        else:
            target[name] = value
        self._prune(tournament.uid)
        self._mark_field(name, tournament, round_)
        self._refresh_state()
        self._refresh_tournament_labels()
        self._refresh_round_labels()

    # ------------------------------------------------------------ rendering

    def _fill_tournaments(self) -> None:
        self.tournament_list.delete(0, "end")
        for tournament in self.bracket.tournaments:
            self.tournament_list.insert("end", self._tournament_label(tournament))

    def _tournament_label(self, tournament: campaign.Tournament) -> str:
        mark = "*" if tournament.uid in self.edits else " "
        return f"{mark} {tournament.uid}  {tournament.city}"

    def _refresh_tournament_labels(self) -> None:
        if self.bracket is None:
            return
        selection = self.tournament_list.curselection()
        for i, tournament in enumerate(self.bracket.tournaments):
            label = self._tournament_label(tournament)
            if self.tournament_list.get(i) != label:
                self.tournament_list.delete(i)
                self.tournament_list.insert(i, label)
        for index in selection:
            self.tournament_list.selection_set(index)

    def _round_label(self, tournament: campaign.Tournament,
                     round_: campaign.Round) -> str:
        edited = bool(self._round_edit(tournament.uid, round_.index))
        return f"{'*' if edited else ' '} {campaign.round_label(round_.index)}"

    def _refresh_round_labels(self) -> None:
        tournament = self._tournament()
        if tournament is None:
            return
        selection = self.round_list.curselection()
        for i, round_ in enumerate(tournament.rounds):
            label = self._round_label(tournament, round_)
            if i < self.round_list.size() and self.round_list.get(i) != label:
                self.round_list.delete(i)
                self.round_list.insert(i, label)
        for index in selection:
            self.round_list.selection_set(index)

    def _on_tournament(self) -> None:
        tournament = self._tournament()
        if tournament is None:
            return
        self.round_list.delete(0, "end")
        for round_ in tournament.rounds:
            self.round_list.insert("end", self._round_label(tournament, round_))
        self.round_list.selection_clear(0, "end")
        self.round_list.selection_set(0)
        self.arena_box.configure(values=[_arena_short(a)
                                         for a in campaign.arena_classes(self.bracket)])
        self._show_round()

    def _show_round(self) -> None:
        tournament, round_ = self._tournament(), self._round()
        if tournament is None or round_ is None:
            return
        self.syncing = True
        try:
            self.round_title_var.set(
                f"{tournament.uid} {tournament.city} - "
                f"{campaign.round_label(round_.index)}")

            opponents = self._value_of(tournament, round_, campaign.OPPONENTS_ARRAY)
            for slot, var in enumerate(self.opponent_vars):
                var.set(self._label_for(opponents[slot]) if slot < len(opponents) else "")
                self._show_opponent_card(slot, opponents[slot] if slot < len(opponents) else "")
            self._filter_players()

            for name, _, _ in ROUND_FIELDS:
                self.choice_vars[name].set(
                    campaign.short(self._value_of(tournament, round_, name)))
            self.challenge_var.set(
                str(self._value_of(tournament, round_, campaign.CHALLENGE_VALUE)))
            self.description_var.set(
                self._value_of(tournament, round_, campaign.CHALLENGE_DESCRIPTION))
            for name, _, _ in TOURNAMENT_FIELDS:
                self.choice_vars[name].set(
                    campaign.short(self._value_of(tournament, None, name)))
            self.arena_var.set(_arena_short(self._value_of(tournament, None, campaign.ARENA)))
            self._show_arena_card(self._value_of(tournament, None, campaign.ARENA))
            self.packs_var.set(_packs_text({**tournament.packs, **self._tournament_edit(
                tournament.uid).get(campaign.PACKS, {})}))
        finally:
            self.syncing = False

        for name in self.field_labels:
            self._mark_field(name, tournament, round_)
        self._refresh_state()

    def _mark_field(self, name: str, tournament: campaign.Tournament,
                    round_: campaign.Round | None) -> None:
        label = self.field_labels.get(name)
        if label is None:
            return
        if name.startswith("opponent"):
            edited = campaign.OPPONENTS_ARRAY in self._round_edit(
                tournament.uid, round_.index) if round_ else False
        else:
            edited = self._is_edited(tournament, round_, name)
        label.configure(foreground=CHANGED_COLOUR if edited else "")

    def _refresh_state(self) -> None:
        manager = self.app.manager
        applied = manager.campaign_edits() if manager else {}
        rounds = sum(len(e.get("rounds") or {}) for e in self.edits.values())
        if not self.edits:
            text = "Stock bracket"
        else:
            text = f"{len(self.edits)} tournament(s), {rounds} round(s) edited"
        if self.edits != applied:
            text += "  -  not applied yet"
        elif self.edits:
            text += "  -  applied"
        self.state_var.set(text)

    # ------------------------------------------------------------- handlers

    def _on_opponent(self, slot: int) -> None:
        if self.syncing:
            return
        tournament, round_ = self._tournament(), self._round()
        if tournament is None or round_ is None:
            return
        chosen = [self.label_to_class.get(var.get(), "") or round_.opponents[i]
                  for i, var in enumerate(self.opponent_vars)]
        self._record(campaign.OPPONENTS_ARRAY, chosen, tournament_level=False)
        self._show_opponent_card(slot, chosen[slot])

    def _show_opponent_card(self, slot: int, class_name: str) -> None:
        manager = self.app.manager
        if manager is None or self._opponents_shown[slot] == class_name:
            return
        self._opponents_shown[slot] = class_name
        stem = class_name.removesuffix("_C")
        asset = next((p.asset for p in self.players if p.file_name == stem), "")

        def done(img):
            if self._opponents_shown[slot] != class_name:
                return
            from PIL import ImageTk
            self._opponent_photos[slot] = ImageTk.PhotoImage(img) if img is not None else None
            self.opponent_cards[slot].configure(image=self._opponent_photos[slot] or "")

        self.app.worker.submit(
            lambda: manager.player_card(asset, (96, 134)) if asset else None,
            done, lambda *_: None)

    def _on_choice(self, name: str, enum: str, tournament_level: bool) -> None:
        if self.syncing:
            return
        short = self.choice_vars[name].get()
        literal = next((v for v in self.enums.get(enum, [])
                        if campaign.short(v) == short), "")
        if literal:
            self._record(name, literal, tournament_level)

    def _on_arena(self) -> None:
        if self.syncing:
            return
        short = self.arena_var.get()
        full = next((a for a in campaign.arena_classes(self.bracket)
                     if _arena_short(a) == short), "")
        if full:
            self._record(campaign.ARENA, full, tournament_level=True)
            self._show_arena_card(full)

    def _show_arena_card(self, arena: str) -> None:
        manager = self.app.manager
        if manager is None or arena == self._arena_shown:
            return
        self._arena_shown = arena

        def done(img):
            if self._arena_shown != arena:
                return
            from PIL import ImageTk
            self._arena_photo = ImageTk.PhotoImage(img) if img is not None else None
            self.arena_card.configure(image=self._arena_photo or "")

        self.app.worker.submit(lambda: manager.arena_card(arena), done, lambda *_: None)

    def _edit_packs(self) -> None:
        tournament = self._tournament()
        if tournament is None or not tournament.packs:
            return
        edit = self._tournament_edit(tournament.uid).get(campaign.PACKS, {})
        dialog = PacksDialog(self.winfo_toplevel(), tournament, {**tournament.packs, **edit})
        self.wait_window(dialog)
        if dialog.result is None:
            return
        changed = {k: v for k, v in dialog.result.items() if tournament.packs.get(k) != v}
        target = self._tournament_edit(tournament.uid, create=True)
        if changed:
            target[campaign.PACKS] = changed
        else:
            target.pop(campaign.PACKS, None)
        self._prune(tournament.uid)
        self._show_round()
        self._refresh_tournament_labels()

    def _on_challenge_value(self) -> None:
        if self.syncing:
            return
        text = self.challenge_var.get().strip()
        if not text.isdigit():
            return
        self._record(campaign.CHALLENGE_VALUE, int(text), tournament_level=False)

    def _on_description(self) -> None:
        if self.syncing:
            return
        self._record(campaign.CHALLENGE_DESCRIPTION, self.description_var.get(),
                     tournament_level=False)

    # -------------------------------------------------------------- actions

    def _apply(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        edits = json.loads(json.dumps(self.edits))
        self._enable(False)
        self.app.set_status("Writing the campaign into the game...")

        def work():
            return manager.apply_campaign(edits)

        def done(count: int):
            self._enable(True)
            self._refresh_state()
            self.app.refresh_mod_state()
            if count:
                self.app.set_status(
                    f"Campaign applied: {count} tournament(s) rewritten. "
                    "Restart the game to see it.")
            else:
                self.app.set_status("The bracket is back to the shipped one.")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def _swap(self) -> None:
        """Trade arena and rounds with another tournament - a reorder."""
        tournament = self._tournament()
        if not self.loaded or tournament is None:
            return
        others = [t for t in self.bracket.tournaments if t.uid != tournament.uid]
        dialog = SwapDialog(self.winfo_toplevel(), tournament, others)
        self.wait_window(dialog)
        if dialog.result is None:
            return
        other = dialog.result
        try:
            self.edits = campaign.swap_tournaments(self.bracket, self.edits,
                                                   tournament.uid, other.uid)
        except campaign.CampaignError as exc:
            messagebox.showerror("Swap", str(exc))
            return
        self._show_round()
        self._refresh_state()
        self._refresh_tournament_labels()
        self._refresh_round_labels()
        self.app.set_status(
            f"{tournament.uid} and {other.uid} now play each other's arena and rounds; "
            "their rewards stay put. Apply to Game to install.")

    def _restore_selected(self) -> None:
        tournament = self._tournament()
        if tournament is not None:
            self._restore(tournament.uid)

    def _restore(self, uid: str) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        if uid and uid not in self.edits:
            messagebox.showinfo("Campaign", f"{uid} is already the shipped bracket.")
            return
        if not uid and not self.edits:
            messagebox.showinfo("Campaign", "The bracket is already the shipped one.")
            return
        if not uid and not messagebox.askyesno(
                "Campaign", "Put every tournament back to the shipped bracket?"):
            return

        if uid:
            self.edits.pop(uid, None)
        else:
            self.edits = {}
        edits = json.loads(json.dumps(self.edits))
        self._enable(False)

        def work():
            return manager.apply_campaign(edits)

        def done(_count):
            self._enable(True)
            self._show_round()
            self._refresh_tournament_labels()
            self._refresh_round_labels()
            self.app.refresh_mod_state()
            self.app.set_status(f"Restored {uid or 'the whole bracket'}.")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def _export_bracket(self) -> None:
        if not self.loaded:
            return
        if not self.edits:
            messagebox.showinfo("Campaign", "Nothing to save - the bracket is stock.")
            return
        path = filedialog.asksaveasfilename(
            title="Save bracket", defaultextension=".json",
            filetypes=BRACKET_TYPES, initialfile="bracket.json")
        if not path:
            return
        blob = {"format": "nbapg-campaign", "version": 1, "edits": self.edits}
        try:
            Path(path).write_text(json.dumps(blob, indent=2), encoding="utf-8")
        except OSError as exc:
            self.app.report_error(exc)
            return
        self.app.set_status(f"Saved the bracket to {Path(path).name}.")

    def _progress_window(self) -> None:
        if self.app.manager is None:
            return
        ProgressWindow(self.winfo_toplevel(), self.app)

    def _generate_bracket(self) -> None:
        manager = self.app.manager
        if not self.loaded or manager is None:
            return
        dialog = GenerateDialog(self.winfo_toplevel())
        self.wait_window(dialog)
        if not dialog.result:
            return
        theme, seed, rising = dialog.result

        def done(edits):
            self.edits = edits
            self._show_round()
            self._refresh_tournament_labels()
            self._refresh_round_labels()
            self.app.set_status(
                f"Generated a {theme} bracket (seed {seed}). Look it over, then "
                "Apply to Game - this replaces your own campaign edits.")

        self.app.worker.submit(lambda: manager.generate_bracket(theme, seed, rising),
                               done, self.app.report_error)

    def _import_bracket(self) -> None:
        if not self.loaded:
            return
        path = filedialog.askopenfilename(title="Load bracket",
                                          filetypes=BRACKET_TYPES)
        if not path:
            return
        try:
            blob = json.loads(Path(path).read_text(encoding="utf-8"))
            edits = blob["edits"] if isinstance(blob, dict) and "edits" in blob else blob
            if not isinstance(edits, dict):
                raise ValueError("no edits in this file")
        except (OSError, ValueError, KeyError) as exc:
            messagebox.showerror("Campaign", f"That is not a bracket file.\n\n{exc}")
            return

        # Round numbers come back from JSON as strings; the manager normalises
        # them on load, and so must the screen or nothing would light up.
        clean: dict[str, dict] = {}
        for uid, edit in edits.items():
            if not isinstance(edit, dict):
                continue
            entry = dict(edit)
            rounds = entry.get("rounds")
            if isinstance(rounds, dict):
                entry["rounds"] = {int(k): v for k, v in rounds.items()
                                   if str(k).isdigit() and isinstance(v, dict)}
            clean[str(uid)] = entry

        known = {t.uid for t in self.bracket.tournaments}
        unknown = sorted(set(clean) - known)
        if unknown:
            messagebox.showerror(
                "Campaign",
                f"This bracket names tournaments the game does not have: "
                f"{', '.join(unknown)}")
            return

        self.edits = clean
        self._show_round()
        self._refresh_tournament_labels()
        self._refresh_round_labels()
        self.app.set_status(
            f"Loaded {len(clean)} tournament(s) from {Path(path).name}. "
            "Apply to Game to install them.")


class GenerateDialog(tk.Toplevel):
    """Theme, seed and difficulty curve for a generated campaign."""

    def __init__(self, parent):
        import random as _random
        from nbapg import bracket
        super().__init__(parent)
        self.title("Generate a campaign")
        self.transient(parent)
        self.result = None
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Opponents for all 13 tournaments. Your added players "
                             "are left out.", foreground=QUIET_COLOUR).pack(anchor="w")
        self.theme = tk.StringVar(value="Shuffle")
        for name, blurb in bracket.THEMES.items():
            ttk.Radiobutton(body, text=f"{name} - {blurb}", value=name,
                            variable=self.theme).pack(anchor="w", pady=1)
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Seed:").pack(side="left")
        self.seed = tk.StringVar(value=str(_random.randint(1, 99999)))
        ttk.Entry(row, textvariable=self.seed, width=8).pack(side="left", padx=4)
        ttk.Label(row, text="the same seed and theme give the same bracket",
                  foreground=QUIET_COLOUR).pack(side="left")
        self.rising = tk.BooleanVar(value=False)
        ttk.Checkbutton(body, variable=self.rising,
                        text="Rising difficulty: spread the CPU levels evenly from the first "
                             "round to the last").pack(anchor="w", pady=(6, 0))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Generate", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    def _ok(self) -> None:
        try:
            seed = int(self.seed.get())
        except ValueError:
            seed = 0
        self.result = (self.theme.get(), seed, self.rising.get())
        self.destroy()


class SwapDialog(tk.Toplevel):
    """Pick the tournament to trade arena and rounds with."""

    def __init__(self, parent, tournament, others):
        super().__init__(parent)
        self.title("Swap tournaments")
        self.transient(parent)
        self.result = None
        self.others = others
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"Swap {tournament.uid} {tournament.city} with:").pack(anchor="w")
        ttk.Label(body, wraplength=360, justify="left", foreground=QUIET_COLOUR,
                  text="The two trade arenas, opponents, difficulty, match length "
                       "and challenges - in effect, a change of order. What each "
                       "position unlocks (Crazy Event, ball, prize pack) stays with "
                       "the position, and so does your progress in the save.").pack(
            anchor="w", pady=(2, 6))
        self.listbox = tk.Listbox(body, height=min(13, len(others)), exportselection=False,
                                  activestyle="none")
        for t in others:
            self.listbox.insert("end", f"{t.uid}  {t.city}  ({_arena_short(t.arena)})")
        self.listbox.pack(fill="both", expand=True)
        self.listbox.bind("<Double-1>", lambda e: self._ok())
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Swap", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    def _ok(self) -> None:
        selection = self.listbox.curselection()
        if not selection:
            return
        self.result = self.others[selection[0]]
        self.destroy()


def _arena_short(class_name: str) -> str:
    return class_name.removesuffix("_C").removeprefix("Arena_") if class_name else ""


def _packs_text(p: dict) -> str:
    if not p:
        return ""
    kind = "gold" if p.get("PacksAreGold") else "silver"
    return (f"{p.get('NumPacks', 0)} {kind} pack(s); odds common/epic/legendary "
            f"{p.get('ProbabilityCommon', 0):g}/{p.get('ProbabilityEpic', 0):g}/"
            f"{p.get('ProbabilityLegendary', 0):g}%")


PACK_LABELS = (
    ("NumPacks", "Packs awarded"),
    ("PacksAreGold", "Gold packs (unticked: silver)"),
    ("ProbabilityCommon", "Chance per card - common %"),
    ("ProbabilityEpic", "Chance per card - epic %"),
    ("ProbabilityLegendary", "Chance per card - legendary %"),
    ("AtLeast1Common", "At least one common - chance %"),
    ("AtLeast1Epic", "At least one epic - chance %"),
    ("AtLeast1Legendary", "At least one legendary - chance %"),
    ("NumCommonsNotRepeated", "New commons guaranteed"),
    ("NumEpicsNotRepeated", "New epics guaranteed"),
    ("NumLegendariesNotRepeated", "New legendaries guaranteed"),
)


class PacksDialog(tk.Toplevel):
    """The card packs a tournament awards when you win it."""

    def __init__(self, parent, tournament, values: dict):
        super().__init__(parent)
        self.title(f"Pack reward - {tournament.city}")
        self.transient(parent)
        self.result = None
        self.vars = {}
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, foreground=QUIET_COLOUR, wraplength=380, justify="left",
                  text="What winning this tournament awards. Field meanings are read "
                       "from their names in the game data.").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        for i, (key, label) in enumerate(PACK_LABELS, start=1):
            if key not in values:
                continue
            ttk.Label(body, text=label).grid(row=i, column=0, sticky="w", pady=1)
            if key in campaign.PACK_BOOLS:
                var = tk.BooleanVar(value=bool(values[key]))
                ttk.Checkbutton(body, variable=var).grid(row=i, column=1, sticky="w")
            else:
                var = tk.StringVar(value=f"{values[key]:g}" if isinstance(values[key], float)
                                   else str(values[key]))
                ttk.Entry(body, textvariable=var, width=8, justify="right").grid(
                    row=i, column=1, sticky="w")
            self.vars[key] = var
        buttons = ttk.Frame(body)
        buttons.grid(row=99, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="OK", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    def _ok(self) -> None:
        out = {}
        try:
            for key, var in self.vars.items():
                if key in campaign.PACK_BOOLS:
                    out[key] = bool(var.get())
                elif key in campaign.PACK_INTS:
                    lo, hi = campaign.PACK_INTS[key]
                    value = int(var.get())
                    if not lo <= value <= hi:
                        raise ValueError(f"{key} must be {lo}-{hi}")
                    out[key] = value
                else:
                    lo, hi = campaign.PACK_FLOATS[key]
                    value = float(var.get())
                    if not lo <= value <= hi:
                        raise ValueError(f"{key} must be {lo}-{hi}")
                    out[key] = value
        except ValueError as exc:
            messagebox.showerror("Pack reward", str(exc), parent=self)
            return
        self.result = out
        self.destroy()


class ProgressWindow(tk.Toplevel):
    """Your save's tournament progress: reset or complete tournaments."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.title("Tournament progress")
        self.geometry("620x440")
        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, foreground=QUIET_COLOUR, wraplength=590, justify="left",
                  text="Progress stored in your save. Reset makes a tournament playable "
                       "from its first round again (its rewards can be won again). "
                       "Complete marks every round won with its challenge. The save is "
                       "backed up first; changes wait for Save like other edits.").pack(
            anchor="w", pady=(0, 6))
        cols = ("tournament", "challenges", "finished", "rounds")
        self.tree = ttk.Treeview(body, columns=cols, show="headings", height=13,
                                 selectmode="extended")
        for c, title, w in (("tournament", "Tournament", 150), ("challenges", "Challenges", 90),
                            ("finished", "Finished", 80), ("rounds", "Rounds played", 220)):
            self.tree.heading(c, text=title)
            self.tree.column(c, width=w, anchor="w" if c == "tournament" else "center")
        self.tree.pack(fill="both", expand=True)
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Reset selected",
                   command=lambda: self._change("reset")).pack(side="left")
        ttk.Button(buttons, text="Complete selected",
                   command=lambda: self._change("complete")).pack(side="left", padx=6)
        ttk.Button(buttons, text="Fresh start...", command=self._fresh).pack(side="left")
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")
        self.load()

    def _fresh(self) -> None:
        if not messagebox.askyesno(
                "Fresh start",
                "Reset every tournament and lock all but the first, as on a new save?\n\n"
                "Players, cards, XP and coins are kept. Good for playing a new or "
                "generated bracket from the start. The save is backed up first.",
                parent=self):
            return
        manager = self.app.manager

        def done(count):
            self.app.set_status(f"Fresh start: {count} tournament(s) reset. Save to keep it.")
            self.load()

        self.app.worker.submit(manager.fresh_start_campaign, done, self.app.report_error)

    def load(self) -> None:
        def done(rows):
            self.tree.delete(*self.tree.get_children())
            for r in rows:
                played = " ".join("x" if x.get("Played") else "-" for x in r["rounds"])
                self.tree.insert("", "end", iid=r["tournament"], values=(
                    r["tournament"], f"{r['challenges']}/{len(r['rounds'])}",
                    "yes" if r.get("Finished") else "no", played))

        self.app.worker.submit(self.app.manager.tournament_progress, done,
                               self.app.report_error)

    def _change(self, mode: str) -> None:
        picked = list(self.tree.selection())
        if not picked:
            messagebox.showinfo("Tournament progress", "Select tournaments first.",
                                parent=self)
            return
        verb = "Reset" if mode == "reset" else "Complete"
        if not messagebox.askyesno("Tournament progress",
                                   f"{verb} {len(picked)} tournament(s) in your save?",
                                   parent=self):
            return
        manager = self.app.manager

        def done(count):
            self.app.set_status(f"{verb}: {count} tournament(s) changed. Save to keep it.")
            self.load()

        self.app.worker.submit(lambda: manager.set_tournament_progress(picked, mode),
                               done, self.app.report_error)
