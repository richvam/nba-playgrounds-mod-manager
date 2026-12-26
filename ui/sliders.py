"""Gameplay sliders tab - tune how the game plays, 2K style.

The screen edits one working set of numbers held in `self.values`. Widgets are
built only for the category on show, so switching category rebuilds the right
pane from the model rather than keeping 178 rows alive at once.

Three baselines matter and are kept apart on purpose:

* `self.baseline` - the difficulty preset currently chosen. A row is drawn as
  changed when it differs from this, and "Reset" puts it back.
* `self.applied`  - what is actually installed in the game right now, or None.
  The header compares against this so "Apply to Game" can say whether there is
  anything left to do.
* stock          - the shipped values, which the manager derives from the
  game's own Easy/Normal/Hard configs.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from nbapg import sliders

from ui.roster import ScrollableFrame
from ui import theme as ui_theme

CHANGED_COLOUR = ui_theme.CHANGED
QUIET_COLOUR = ui_theme.QUIET
SET_TYPES = [("Slider set", "*.json"), ("All files", "*.*")]


def _decimals(spec: sliders.SliderSpec) -> int:
    if spec.kind == "int":
        return 0
    span = spec.maximum - spec.minimum
    if span <= 1:
        return 4
    return 2 if span <= 50 else 1


def _format(spec: sliders.SliderSpec, value: float) -> str:
    places = _decimals(spec)
    if places == 0:
        return str(int(round(value)))
    return f"{value:.{places}f}".rstrip("0").rstrip(".") or "0"


class SliderRow:
    """One slider: label, track, typed value, unit, baseline hint and reset."""

    def __init__(self, parent, spec: sliders.SliderSpec, row: int, tab: "SlidersTab"):
        self.spec = spec
        self.tab = tab
        self.syncing = False

        self.label = ttk.Label(parent, text=spec.label, width=38, anchor="w")
        self.label.grid(row=row, column=0, sticky="w", padx=(2, 6), pady=1)

        self.scale = ttk.Scale(parent, from_=spec.minimum, to=spec.maximum,
                               orient="horizontal", length=190,
                               command=self._on_scale)
        self.scale.grid(row=row, column=1, sticky="ew", pady=1)

        self.var = tk.StringVar()
        self.entry = ttk.Entry(parent, textvariable=self.var, width=9,
                               justify="right")
        self.entry.grid(row=row, column=2, sticky="w", padx=(8, 2), pady=1)
        self.entry.bind("<Return>", self._on_typed)
        self.entry.bind("<FocusOut>", self._on_typed)

        ttk.Label(parent, text=spec.unit, width=5, foreground=QUIET_COLOUR).grid(
            row=row, column=3, sticky="w")

        self.hint = ttk.Label(parent, text="", foreground=QUIET_COLOUR, width=16,
                              anchor="w")
        self.hint.grid(row=row, column=4, sticky="w", padx=(4, 4))

        self.reset_btn = ttk.Button(parent, text="Reset", width=6, command=self.reset)
        self.reset_btn.grid(row=row, column=5, sticky="w")

        if spec.note:
            ttk.Label(parent, text=spec.note, foreground=QUIET_COLOUR,
                      wraplength=560, justify="left").grid(
                row=row + 1, column=1, columnspan=5, sticky="w", padx=(2, 2),
                pady=(0, 3))

    # -- model <-> widgets

    def show(self, value: float, baseline: float | None) -> None:
        self.syncing = True
        self.scale.set(value)
        self.var.set(_format(self.spec, value))
        self.syncing = False
        self._mark(value, baseline)

    def _mark(self, value: float, baseline: float | None) -> None:
        if baseline is None:
            self.hint.configure(text="")
            self.label.configure(foreground="")
            return
        changed = not sliders.same_value(self.spec, value, baseline)
        self.label.configure(foreground=CHANGED_COLOUR if changed else "")
        self.hint.configure(
            text=f"was {_format(self.spec, baseline)}" if changed else "",
            foreground=CHANGED_COLOUR)

    def _on_scale(self, raw: str) -> None:
        if self.syncing:
            return
        try:
            value = float(raw)
        except ValueError:
            return
        value = sliders.clamp(self.spec, value)
        self.syncing = True
        self.var.set(_format(self.spec, value))
        self.syncing = False
        self.tab.set_value(self.spec.id, value, self)

    def _on_typed(self, _event=None) -> None:
        if self.syncing:
            return
        text = self.var.get().strip()
        try:
            value = sliders.clamp(self.spec, float(text))
        except ValueError:
            # Put the model's value back rather than leaving nonsense on screen.
            self.show(self.tab.values.get(self.spec.id, self.spec.minimum),
                      self.tab.baseline.get(self.spec.id))
            return
        self.syncing = True
        self.scale.set(value)
        self.var.set(_format(self.spec, value))
        self.syncing = False
        self.tab.set_value(self.spec.id, value, self)

    def reset(self) -> None:
        baseline = self.tab.baseline.get(self.spec.id)
        if baseline is None:
            return
        self.show(baseline, baseline)
        self.tab.set_value(self.spec.id, baseline, self)


class SlidersTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.loaded = False

        self.values: dict[str, float] = {}
        self.baseline: dict[str, float] = {}
        self.applied: dict[str, float] | None = None
        self.presets: dict[str, dict[str, float]] = {}
        self.rows: dict[str, SliderRow] = {}

        self.preset_var = tk.StringVar(value=sliders.DEFAULT_PRESET)
        self.tournaments_var = tk.BooleanVar(value=False)
        self.search_var = tk.StringVar()
        self.blurb_var = tk.StringVar(value="")
        self.state_var = tk.StringVar(value="")

        self._build_ui()

    # ------------------------------------------------------------------ ui

    def _build_ui(self) -> None:
        top = ttk.LabelFrame(self, text="Slider set", padding=6)
        top.pack(fill="x")

        row1 = ttk.Frame(top)
        row1.pack(fill="x")
        ttk.Label(row1, text="Difficulty preset").pack(side="left")
        self.preset_box = ttk.Combobox(row1, textvariable=self.preset_var,
                                       state="readonly", width=14,
                                       values=list(sliders.PRESET_NAMES))
        self.preset_box.pack(side="left", padx=(4, 6))
        self.preset_box.bind("<<ComboboxSelected>>", lambda e: self._load_preset())
        self.btn_preset = ttk.Button(row1, text="Load preset", command=self._load_preset)
        self.btn_preset.pack(side="left")

        self.btn_apply = ttk.Button(row1, text="Apply to Game", command=self._apply)
        self.btn_apply.pack(side="right")
        self.btn_restore = ttk.Button(row1, text="Restore Stock", command=self._restore)
        self.btn_restore.pack(side="right", padx=6)
        self.btn_load_set = ttk.Button(row1, text="Load Set...", command=self._load_set)
        self.btn_load_set.pack(side="right")
        self.btn_save_set = ttk.Button(row1, text="Save Set...", command=self._save_set)
        self.btn_save_set.pack(side="right", padx=6)

        row2 = ttk.Frame(top)
        row2.pack(fill="x", pady=(6, 0))
        ttk.Label(row2, textvariable=self.blurb_var, foreground=QUIET_COLOUR).pack(
            side="left")
        self.chk_tournaments = ttk.Checkbutton(
            row2, text="Also apply to tournament AI (52 configs)",
            variable=self.tournaments_var)
        self.chk_tournaments.pack(side="right")

        row3 = ttk.Frame(top)
        row3.pack(fill="x", pady=(6, 0))
        ttk.Label(row3, textvariable=self.state_var, foreground=CHANGED_COLOUR).pack(
            side="left")

        self.real_var = tk.BooleanVar(value=False)
        self.chk_real = ttk.Checkbutton(
            top, text="Real Player % - shots go in by the player's ratings, with no shot meter",
            variable=self.real_var, command=self._toggle_real)
        self.chk_real.pack(anchor="w", pady=(6, 0))

        # --- body
        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(8, 0))

        left = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left, weight=0)
        panes.add(right, weight=1)

        finder = ttk.Frame(left)
        finder.pack(fill="x", pady=(0, 4))
        ttk.Label(finder, text="Find").pack(side="left")
        entry = ttk.Entry(finder, textvariable=self.search_var, width=18)
        entry.pack(side="left", fill="x", expand=True, padx=(4, 0))
        entry.bind("<Escape>", lambda e: self.search_var.set(""))
        self.search_var.trace_add("write", lambda *_: self._render())

        self.category_list = tk.Listbox(left, width=30, height=22, exportselection=False,
                                        activestyle="none")
        self.category_list.pack(fill="both", expand=True)
        for category in sliders.CATEGORIES:
            self.category_list.insert("end", f" {category.title}")
        self.category_list.selection_set(0)
        self.category_list.bind("<<ListboxSelect>>", lambda e: self._render())

        ttk.Button(left, text="Reset this category",
                   command=self._reset_category).pack(fill="x", pady=(4, 0))

        header = ttk.Frame(right)
        header.pack(fill="x")
        self.cat_title = ttk.Label(header, text="", font=("Segoe UI", 10, "bold"))
        self.cat_title.pack(anchor="w")
        self.cat_blurb = ttk.Label(header, text="", foreground=QUIET_COLOUR,
                                   wraplength=620, justify="left")
        self.cat_blurb.pack(anchor="w", pady=(0, 6))

        self.form = ScrollableFrame(right)
        self.form.pack(fill="both", expand=True)
        self.form.inner.columnconfigure(1, weight=1)

    # ------------------------------------------------------------- loading

    def load(self) -> None:
        if self.loaded or self.app.manager is None:
            return
        manager = self.app.manager
        self._enable(False)
        self.app.set_status("Reading the game's gameplay tuning...")

        def work():
            return (manager.slider_presets(), manager.slider_values(),
                    manager.slider_preset, manager.slider_tournaments,
                    manager.sliders_active)

        def done(result):
            presets, values, preset, tournaments, active = result
            self.presets = presets
            self.values = dict(values)
            self.applied = dict(values) if active else None
            self.preset_var.set(preset if preset in sliders.PRESET_NAMES
                                else sliders.DEFAULT_PRESET)
            self.baseline = dict(self.presets[self.preset_var.get()])
            self.tournaments_var.set(tournaments)
            self.real_var.set(manager.real_player)
            self.loaded = True
            self._enable(True)
            self._render()
            self._refresh_header()
            self.app.set_status(
                f"{len(sliders.ALL_SLIDERS)} sliders across "
                f"{len(sliders.CATEGORIES)} categories.")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def invalidate(self) -> None:
        """Force a re-read next time the tab is opened."""
        self.loaded = False

    def _enable(self, on: bool) -> None:
        state = "normal" if on else "disabled"
        for widget in (self.btn_preset, self.btn_apply, self.btn_restore,
                       self.btn_save_set, self.btn_load_set, self.chk_tournaments,
                       self.chk_real):
            widget.configure(state=state)
        self.preset_box.configure(state="readonly" if on else "disabled")

    # --------------------------------------------------------------- model

    def set_value(self, key: str, value: float, row: SliderRow | None = None) -> None:
        self.values[key] = value
        if row is not None:
            row._mark(value, self.baseline.get(key))
        self._refresh_header()

    def _changed_from_baseline(self) -> int:
        return sum(1 for key, value in self.values.items()
                   if key in self.baseline
                   and not sliders.same_value(sliders.ALL_SLIDERS[key], value,
                                              self.baseline[key]))

    def _unapplied(self) -> int:
        reference = self.applied if self.applied is not None else self.presets.get(
            sliders.DEFAULT_PRESET, {})
        return sum(1 for key, value in self.values.items()
                   if key in reference
                   and not sliders.same_value(sliders.ALL_SLIDERS[key], value,
                                              reference[key]))

    def _refresh_header(self) -> None:
        preset = self.preset_var.get()
        self.blurb_var.set(f"{preset}: {sliders.preset_blurb(preset)}")

        parts = []
        if self.applied is None:
            parts.append("Stock - no slider set applied")
        else:
            applied_preset = self.app.manager.slider_preset if self.app.manager else ""
            where = "difficulty and tournament AI" if self.tournaments_var.get() \
                else "the three difficulty settings"
            parts.append(f"Applied{f' ({applied_preset})' if applied_preset else ''} "
                         f"to {where}")
        moved = self._changed_from_baseline()
        if moved:
            parts.append(f"{moved} slider(s) moved off {preset}")
        pending = self._unapplied()
        if pending:
            parts.append(f"{pending} unapplied change(s)")
        self.state_var.set("  -  ".join(parts))

    # ------------------------------------------------------------ rendering

    def _selected_category(self) -> sliders.Category:
        selection = self.category_list.curselection()
        return sliders.CATEGORIES[selection[0] if selection else 0]

    def _visible_specs(self) -> tuple[str, str, list[sliders.SliderSpec]]:
        needle = self.search_var.get().strip().lower()
        if needle:
            specs = [s for s in sliders.ALL_SLIDERS.values()
                     if needle in s.label.lower() or needle in s.key.lower()]
            return (f'Search: "{self.search_var.get().strip()}"',
                    f"{len(specs)} slider(s) matching, from every category.", specs)
        category = self._selected_category()
        return category.title, category.blurb, list(category.sliders)

    def _render(self) -> None:
        for child in self.form.inner.winfo_children():
            child.destroy()
        self.rows.clear()
        if not self.loaded:
            return

        title, blurb, specs = self._visible_specs()
        self.cat_title.configure(text=title)
        self.cat_blurb.configure(text=blurb)

        grid = 0
        for spec in specs:
            row = SliderRow(self.form.inner, spec, grid, self)
            self.rows[spec.id] = row
            row.show(self.values.get(spec.id, spec.minimum),
                     self.baseline.get(spec.id))
            grid += 2 if spec.note else 1
        self.form.canvas.yview_moveto(0)

    def _refresh_rows(self) -> None:
        for key, row in self.rows.items():
            row.show(self.values.get(key, row.spec.minimum), self.baseline.get(key))

    # ------------------------------------------------------------- actions

    def _load_preset(self) -> None:
        if not self.loaded:
            return
        preset = self.preset_var.get()
        values = self.presets.get(preset)
        if values is None:
            return
        # A difficulty preset is about the CPU: keep whatever the other
        # categories (events, progression, packs) are currently set to.
        values = {**values, **{k: v for k, v in self.values.items()
                               if k in sliders.ALL_SLIDERS
                               and sliders.ALL_SLIDERS[k].group != sliders.GROUP_AI}}
        self.baseline = dict(values)
        self.values = dict(values)
        self._refresh_rows()
        self._refresh_header()
        self.app.set_status(f"Loaded the {preset} preset. "
                            "Adjust anything, then Apply to Game.")

    def _reset_category(self) -> None:
        if not self.loaded:
            return
        _, _, specs = self._visible_specs()
        for spec in specs:
            if spec.id in self.baseline:
                self.values[spec.id] = self.baseline[spec.id]
        self._refresh_rows()
        self._refresh_header()

    def _toggle_real(self) -> None:
        manager, on = self.app.manager, self.real_var.get()
        if manager is None:
            return

        def done(_):
            self.app.refresh_mod_state()
            self.app.set_status(f"Real Player % is {'on' if on else 'off'}. "
                                "Save to write it into the game.")

        def failed(exc, detail=""):
            self.real_var.set(manager.real_player)
            self.app.report_error(exc, detail)

        self.app.worker.submit(lambda: manager.set_real_player(on), done, failed)

    def _apply(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        values = dict(self.values)
        preset = self.preset_var.get()
        tournaments = bool(self.tournaments_var.get())
        self._enable(False)
        self.app.set_status("Writing the slider set into the game...")

        def work():
            return manager.apply_sliders(values, preset=preset, tournaments=tournaments)

        def done(count: int):
            # A set identical to the shipped tuning rewrites nothing, and there
            # is then no mod to describe as applied.
            self.applied = dict(values) if count else None
            self._enable(True)
            self._refresh_header()
            self.app.refresh_mod_state()
            self.app.set_status(
                f"Applied {len(values)} sliders to {count} game asset(s). "
                "Restart the game if it is running." if count else
                "That set matches the game's own tuning, so nothing needed "
                "changing.")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    def _restore(self) -> None:
        manager = self.app.manager
        if manager is None or not self.loaded:
            return
        if not manager.sliders_active:
            self.app.set_status("No slider set is applied; nothing to restore.")
            return
        if not messagebox.askyesno(
                "Restore stock gameplay",
                "Drop the applied slider set and put the game's own tuning back?\n\n"
                "Your slider values stay on screen, so you can re-apply them.",
                parent=self):
            return
        self._enable(False)
        self.app.set_status("Restoring the shipped gameplay tuning...")

        def work():
            return manager.restore_sliders()

        def done(count: int):
            self.applied = None
            self._enable(True)
            self._refresh_header()
            self.app.refresh_mod_state()
            self.app.set_status(f"Restored stock gameplay ({count} asset(s) dropped).")

        def failed(exc, detail=""):
            self._enable(True)
            self.app.report_error(exc, detail)

        self.app.worker.submit(work, done, failed)

    # ---------------------------------------------------------- set files

    def _save_set(self) -> None:
        if not self.loaded:
            return
        preset = self.preset_var.get()
        path = filedialog.asksaveasfilename(
            parent=self, title="Save slider set", defaultextension=".json",
            initialfile=f"{preset} sliders.json", filetypes=SET_TYPES)
        if not path:
            return
        try:
            sliders.save_set(path, self.values, name=Path(path).stem, preset=preset,
                             tournaments=bool(self.tournaments_var.get()))
        except (OSError, sliders.SliderError) as exc:
            self.app.report_error(exc)
            return
        self.app.set_status(f"Saved {len(self.values)} sliders to "
                            f"{Path(path).name}. Share it with anyone running "
                            "the mod manager.")

    def _load_set(self) -> None:
        if not self.loaded:
            return
        path = filedialog.askopenfilename(parent=self, title="Load slider set",
                                          filetypes=SET_TYPES)
        if not path:
            return
        try:
            values, meta = sliders.load_set(path)
        except sliders.SliderError as exc:
            self.app.report_error(exc)
            return

        preset = meta["preset"] if meta["preset"] in sliders.PRESET_NAMES \
            else self.preset_var.get()
        self.preset_var.set(preset)
        self.baseline = dict(self.presets.get(preset, self.baseline))
        # A set only has to carry the sliders it changes, so anything it leaves
        # out falls back to the preset it was built on.
        self.values = {**self.baseline, **values}
        self.tournaments_var.set(meta["tournaments"])
        self._refresh_rows()
        self._refresh_header()

        note = f'Loaded "{meta["name"]}" - {len(values)} slider(s) on the {preset} preset.'
        if meta["skipped"]:
            note += f" {len(meta['skipped'])} unknown setting(s) ignored."
        self.app.set_status(note + " Apply to Game to put it in play.")
