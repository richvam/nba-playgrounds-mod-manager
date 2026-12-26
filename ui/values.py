"""A list of named values with an editor under it.

PG2's sliders, rules, physics, cameras, season, tips, players and teams are all
"a named value, its shipped value, maybe a range", so they share this panel.
Nothing here writes anything: the page reads `edits` when Apply is pressed.
"""

from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass
from ui import theme as ui_theme
from tkinter import ttk

CHANGED = ui_theme.CHANGED
QUIET = ui_theme.QUIET


@dataclass(frozen=True)
class Item:
    key: str
    group: str
    label: str
    kind: str = "text"            # "float", "int", "bool", "enum" or "text"
    low: float | None = None
    high: float | None = None
    choices: tuple = ()
    unit: str = ""
    note: str = ""


def show(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


class ValuesPanel(ttk.Frame):
    """`edits` holds the changed values, `shipped` what they replace.

    With `keep_equal`, a value set by hand stays an edit even when it equals the
    shipped one shown (one CPU slider stands for four difficulties).
    """

    def __init__(self, parent, on_change=None, keep_equal: bool = False, height: int = 14):
        super().__init__(parent)
        self.on_change = on_change
        self.keep_equal = keep_equal
        self.items: dict[str, Item] = {}
        self.shipped: dict = {}
        self.edits: dict = {}
        self.labels: dict[str, dict] = {}        # key -> {value: text shown for it}

        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 4))
        ttk.Label(top, text="Search").pack(side="left")
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.fill())
        ttk.Entry(top, textvariable=self.search, width=24).pack(side="left", padx=6)
        self.changed_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Changed only", variable=self.changed_only,
                        command=self.fill).pack(side="left")

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("value", "shipped"), height=height,
                                 selectmode="browse")
        for col, text, width in (("#0", "Setting", 330), ("value", "Value", 170),
                                 ("shipped", "Shipped", 170)):
            self.tree.heading(col, text=text)
            self.tree.column(col, width=width, anchor="w", stretch=col != "shipped")
        bar = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.tree.tag_configure("changed", foreground=CHANGED)
        self.tree.tag_configure("group", font=("Segoe UI", 9, "bold"))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show())

        edit = ttk.Frame(self)
        edit.pack(fill="x", pady=(6, 0))
        self.name = ttk.Label(edit, text="Select a setting.", font=("Segoe UI", 9, "bold"))
        self.name.pack(anchor="w")
        self.note = ttk.Label(edit, foreground=QUIET, wraplength=640, justify="left")
        self.note.pack(anchor="w")
        self.row = ttk.Frame(edit)
        self.row.pack(fill="x", pady=(4, 0))
        self.var = tk.StringVar()
        self.entry = ttk.Entry(self.row, textvariable=self.var)
        self.entry.bind("<Return>", lambda e: self.set_current())
        self.combo = ttk.Combobox(self.row, textvariable=self.var, state="readonly", width=44)
        self.combo.bind("<<ComboboxSelected>>", lambda e: self.set_current())
        self.scale = ttk.Scale(self.row, command=self._slid)
        self.scale.bind("<ButtonRelease-1>", lambda e: self.set_current())
        self.set_button = ttk.Button(self.row, text="Set", command=self.set_current)
        self.reset_button = ttk.Button(self.row, text="Shipped value", command=self.reset_current)

    # ------------------------------------------------------------- data

    def set_data(self, items, shipped: dict, edits: dict, labels: dict | None = None) -> None:
        self.items = {i.key: i for i in items}
        self.shipped, self.edits = dict(shipped), dict(edits)
        self.labels = labels or {}
        self.fill()

    def value(self, key: str):
        return self.edits.get(key, self.shipped.get(key))

    def text(self, key: str, value) -> str:
        return self.labels.get(key, {}).get(value) or show(value)

    def fill(self) -> None:
        keep = self.current()
        opened = {i for i in self.tree.get_children() if self.tree.item(i, "open")}
        first = not self.tree.get_children()
        self.tree.delete(*self.tree.get_children())
        needle, groups = self.search.get().strip().lower(), 0
        for item in self.items.values():
            if self.changed_only.get() and item.key not in self.edits:
                continue
            if needle and needle not in f"{item.label} {item.group} {item.key}".lower():
                continue
            gid = "group:" + item.group
            if not self.tree.exists(gid):
                self.tree.insert("", "end", iid=gid, text=item.group, tags=("group",),
                                 open=bool(needle) or self.changed_only.get()
                                 or gid in opened
                                 or (first and (len(self.items) < 40 or groups < 2)))
                groups += 1
            self.tree.insert(gid, "end", iid=item.key, **self._row(item))
        if keep and self.tree.exists(keep):
            self.tree.selection_set(keep)

    def _row(self, item: Item) -> dict:
        unit = f" {item.unit}" if item.unit else ""
        shipped = self.shipped.get(item.key)
        value = self.value(item.key)
        return {"text": item.label,
                "values": (self.text(item.key, value) + unit if value is not None else "-",
                           self.text(item.key, shipped) + unit if shipped is not None
                           else "set in code"),
                "tags": ("changed",) if item.key in self.edits else ()}

    def current(self) -> str | None:
        picked = self.tree.selection()
        return picked[0] if picked and picked[0] in self.items else None

    # ------------------------------------------------------------- editing

    def _show(self) -> None:
        for w in self.row.winfo_children():
            w.pack_forget()
        key = self.current()
        if key is None:
            self.name.configure(text="Select a setting.")
            self.note.configure(text="")
            return
        item, value = self.items[key], self.value(key)
        self.name.configure(text=item.label)
        limits = f"{item.low:g} to {item.high:g} {item.unit}. " if item.low is not None else ""
        self.note.configure(text=(limits + item.note).strip())
        self.reset_button.pack(side="right")
        if item.kind in ("enum", "bool"):
            choices = (True, False) if item.kind == "bool" else item.choices
            self.combo.configure(values=[self.text(key, c) for c in choices])
            self.combo.pack(side="left")
        else:
            self.set_button.pack(side="right", padx=4)
            wide = item.kind == "text"
            self.entry.configure(width=60 if wide else 14)
            self.entry.pack(side="left", fill="x" if wide else "none", expand=wide)
            if item.low is not None and item.high is not None:
                self.scale.configure(from_=item.low, to=item.high)
                try:
                    self.scale.set(float(value))
                except (TypeError, ValueError):
                    self.scale.set(item.low)
                self.scale.pack(side="left", fill="x", expand=True, padx=8)
        self.var.set(self.text(key, value))

    def _slid(self, position) -> None:
        key = self.current()
        if key:
            number = float(position)
            self.var.set(str(round(number)) if self.items[key].kind == "int" else f"{number:.4g}")

    def _parse(self, item: Item, text: str):
        """The value in the type the shipped one has; ValueError if it is not one."""
        text = text.strip()
        if item.kind in ("enum", "bool"):
            choices = (True, False) if item.kind == "bool" else item.choices
            return next(c for c in choices if self.text(item.key, c) == text)
        if item.kind == "text":
            return text
        number = float(text)
        if number != number or (item.low is not None and not item.low <= number <= item.high):
            raise ValueError(text)
        if item.kind == "int":
            if number != int(number):
                raise ValueError(text)
            number = int(number)
        # Settings whose shipped values are text stay text.
        return f"{number:.10g}" if isinstance(self.shipped.get(item.key), str) else number

    def set_current(self) -> bool:
        key = self.current()
        if key is None:
            return False
        item = self.items[key]
        try:
            value = self._parse(item, self.var.get())
        except (ValueError, StopIteration):
            self.note.configure(text=f"Not a value for {item.label}: {self.var.get()!r}. "
                                + (f"Use {item.low:g} to {item.high:g}."
                                   if item.low is not None else ""))
            return False
        self.put(key, value)
        return True

    def put(self, key: str, value) -> None:
        if not self.keep_equal and value == self.shipped.get(key):
            self.edits.pop(key, None)
        else:
            self.edits[key] = value
        self._refresh(key)

    def reset_current(self) -> None:
        key = self.current()
        if key is not None:
            self.edits.pop(key, None)
            self._refresh(key)

    def _refresh(self, key: str) -> None:
        if self.tree.exists(key):
            self.tree.item(key, **self._row(self.items[key]))
        if self.current() == key:
            self.var.set(self.text(key, self.value(key)))
        if self.on_change:
            self.on_change()


class ValuesPage(ttk.Frame):
    """A panel with Apply, Restore and optional presets.

    `load_data()` runs on the worker and returns (items, shipped, edits, labels);
    `apply(edits)` stages them. `presets` is {name: values} or a callable.
    """

    def __init__(self, parent, view, title: str, blurb: str, load_data, apply,
                 presets=None, keep_equal: bool = False):
        super().__init__(parent, padding=10)
        self.view, self.load_data, self.apply_values = view, load_data, apply
        self.presets_source, self.presets = presets, {}
        self.loaded = False
        self.applied: dict = {}
        ttk.Label(self, text=title, font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(self, text=blurb, foreground=QUIET, wraplength=820, justify="left").pack(
            anchor="w", pady=(2, 6))
        self.tools = ttk.Frame(self)
        self.tools.pack(fill="x", pady=(0, 6))
        self.preset = tk.StringVar()
        if presets is not None:
            ttk.Label(self.tools, text="Preset").pack(side="left")
            self.preset_box = ttk.Combobox(self.tools, textvariable=self.preset,
                                           state="readonly", width=36)
            self.preset_box.pack(side="left", padx=6)
            self.preset_box.bind("<<ComboboxSelected>>", lambda e: self.use_preset())
        buttons = ttk.Frame(self)
        buttons.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Apply", command=self.apply).pack(side="left")
        ttk.Button(buttons, text="Restore all shipped values",
                   command=self.restore_all).pack(side="left", padx=6)
        self.state = ttk.Label(buttons, foreground=QUIET)
        self.state.pack(side="left", padx=8)
        self.panel = ValuesPanel(self, self._changed, keep_equal)
        self.panel.pack(fill="both", expand=True)

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        if self.loaded or self.view.manager is None:
            return
        self.loaded = True

        def work():
            presets = self.presets_source
            return self.load_data(), presets() if callable(presets) else presets

        def done(result):
            (items, shipped, edits, labels), presets = result
            self.applied = dict(edits)
            self.panel.set_data(items, shipped, edits, labels)
            if presets is not None:
                self.presets = presets
                self.preset_box.configure(values=list(presets))
            self._changed()

        self.view.worker.submit(work, done, self._failed)

    def _failed(self, exc, detail=""):
        self.loaded = False
        self.view.report_error(exc, detail)

    def dirty(self) -> bool:
        return self.panel.edits != self.applied

    def _changed(self) -> None:
        dirty = self.dirty()
        self.state.configure(text=f"{len(self.panel.edits)} changed"
                             + ("  -  not applied" if dirty else ""),
                             foreground=CHANGED if dirty else QUIET)

    def use_preset(self) -> None:
        for key, value in self.presets.get(self.preset.get(), {}).items():
            if key in self.panel.items:
                self.panel.put(key, value)
        self.panel.fill()

    def apply(self) -> None:
        if self.view.manager is None or not self.loaded:
            return
        edits = dict(self.panel.edits)

        def done(count):
            self.view.set_status(f"{count} setting(s) differ from shipped. Save to play it.")
            self.invalidate()
            self.load()

        self.view.worker.submit(lambda: self.apply_values(edits), done, self.view.report_error)

    def restore_all(self) -> None:
        self.panel.edits = {}
        self.panel.fill()
        self.apply()
