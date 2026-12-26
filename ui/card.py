"""The player card editor: the game's own card, editable where it shows a value.

The Roster tab shows the selected player as the character select screen does
(see `nbapg.card`): his card art, the rarity badge, the rank ball and the white
panel with his name, weight and height, and the eight card stats. Click any of
those to change it in place; scroll the mouse wheel over a stat to step it.

The card has no values of its own. It reads and writes the same fields as the
attribute form underneath (`FieldRow.var`, `IdentityRow.var`), so a change on
either shows on both, and Save, Reset and undo work exactly as before. A value
the player's blueprint inherits rather than stores cannot be edited on the
form, so it cannot be edited on the card either.
"""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

from PIL import ImageTk

from nbapg import card, roster

from ui import theme as ui_theme


class CardEditor(ttk.Frame):
    def __init__(self, parent, width: int = 260):
        super().__init__(parent)
        scale = max(1.0, self.winfo_fpixels("1i") / 96.0)
        self.card_width = int(width * scale)
        card_height = round(self.card_width * card.ART_SIZE[1] / card.ART_SIZE[0])
        self.canvas = tk.Canvas(self, width=self.card_width, height=card_height,
                                highlightthickness=0, background=ui_theme.P.panel or None,
                                cursor="hand2")
        self.canvas.pack()
        self.hint = ttk.Label(self, foreground=ui_theme.QUIET, justify="center",
                              wraplength=self.card_width,
                              text="Click a value to change it; scroll over a stat to step it.")
        self.hint.pack(pady=(4, 0))
        self.canvas.bind("<Button-1>", self._click)
        self.canvas.bind("<MouseWheel>", self._wheel)

        self.rows: dict = {}
        self.identity: dict = {}
        self.parts: card.CardParts | None = None
        self.rarity = ""
        self.rank: int | None = None
        self.boxes: dict = {}
        self._photo = None
        self._editor = None
        self._pending = None
        self._traced: list = []
        from pathlib import Path
        font = ui_theme._fonts_dir() / ui_theme.DISPLAY_FONT_FILE
        self.font_path: Path | None = font if font.exists() else None

    # ------------------------------------------------------------- wiring

    def bind_fields(self, rows: dict, identity: dict) -> None:
        """Share the attribute form's variables; redraw whenever one changes."""
        self.rows, self.identity = rows, identity
        keys = list(card.STAT_KEYS) + ["Weight", "HeightFeet", "HeightInches"]
        variables = [rows[k].var for k in keys if k in rows]
        variables += [identity[k].var for k in (roster.FIRST_NAME, roster.LAST_NAME)
                      if k in identity and identity[k].var is not None]
        for var in variables:
            self._traced.append((var, var.trace_add("write", lambda *_: self._later())))

    def show(self, parts: card.CardParts | None, rarity: str = "", rank: int | None = None):
        self._close_editor()
        self.parts, self.rarity, self.rank = parts, rarity, rank
        self.redraw()

    def clear(self) -> None:
        self.show(None)

    # ------------------------------------------------------------ drawing

    def _int(self, key: str) -> int | None:
        row = self.rows.get(key)
        return row.current() if row is not None else None

    def _player_name(self) -> str:
        parts = []
        for key in (roster.FIRST_NAME, roster.LAST_NAME):
            row = self.identity.get(key)
            if row is not None and row.var is not None and row.var.get().strip():
                parts.append(row.var.get().strip())
        return " ".join(parts)

    def data(self) -> card.CardData:
        stats = {k: self._int(k) for k in card.STAT_KEYS}
        return card.CardData(name=self._player_name(), weight=self._int("Weight"),
                             height_ft=self._int("HeightFeet"),
                             height_in=self._int("HeightInches"),
                             stats={k: (None if v is None else int(v)) for k, v in stats.items()},
                             rarity=self.rarity, rank=self.rank)

    def _later(self) -> None:
        if self._pending is None:
            self._pending = self.after(40, self.redraw)

    def redraw(self) -> None:
        self._pending = None
        self.canvas.delete("all")
        if self.parts is None:
            self.boxes = {}
            return
        image, self.boxes = card.render(self.parts, self.data(), self.card_width, self.font_path)
        self._photo = ImageTk.PhotoImage(image)
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)

    # ------------------------------------------------------------ editing

    def _hit(self, x: int, y: int) -> str:
        for key, (x0, y0, x1, y1) in self.boxes.items():
            if x0 - 4 <= x <= x1 + 4 and y0 - 3 <= y <= y1 + 3:
                return key
        return ""

    def _editable(self, key: str) -> bool:
        if key == "name":
            row = self.identity.get(roster.FIRST_NAME)
            return row is not None and row.stored
        if key == "height":
            return all(self.rows[k].stored for k in ("HeightFeet", "HeightInches")
                       if k in self.rows)
        row = self.rows.get("Weight" if key == "weight" else key)
        return row is not None and row.stored

    def _click(self, event) -> None:
        key = self._hit(event.x, event.y)
        self._close_editor()
        if not key:
            return
        if not self._editable(key):
            self.hint.configure(text="That value is inherited, not stored in this player's "
                                     "file, so it can't be changed here.",
                                foreground=ui_theme.CHANGED)
            return
        self.hint.configure(text="Enter to keep, Esc to cancel.", foreground=ui_theme.QUIET)
        x0, y0, x1, y1 = self.boxes[key]
        if key == "name":
            text, width = self._player_name(), x1 - x0 + 60
        elif key == "weight":
            text, width = str(self._int("Weight") or ""), 60
        elif key == "height":
            text, width = f"{self._int('HeightFeet') or 0} {self._int('HeightInches') or 0}", 70
        else:
            text, width = str(self._int(key) if self._int(key) is not None else ""), 44
        var = tk.StringVar(value=text)
        entry = ttk.Entry(self.canvas, textvariable=var, justify="center")
        self._editor = (key, var, self.canvas.create_window(
            (x0 + x1) // 2, (y0 + y1) // 2, window=entry, width=max(width, 40)), entry)
        entry.focus_set()
        entry.select_range(0, "end")
        entry.bind("<Return>", lambda e: self._commit())
        entry.bind("<KP_Enter>", lambda e: self._commit())
        entry.bind("<Escape>", lambda e: self._close_editor())
        entry.bind("<FocusOut>", lambda e: self._commit())

    def _commit(self) -> None:
        if self._editor is None:
            return
        key, var, _item, _entry = self._editor
        text = var.get().strip()
        self._close_editor()
        if key == "name":
            first, last = roster.split_name(text)
            for k, v in ((roster.FIRST_NAME, first), (roster.LAST_NAME, last)):
                row = self.identity.get(k)
                if row is not None and row.var is not None:
                    row.var.set(v)
        elif key == "height":
            numbers = [int(n) for n in re.findall(r"\d+", text)]
            if numbers:
                feet = numbers[0]
                inches = numbers[1] if len(numbers) > 1 else 0
                feet, inches = feet + inches // 12, inches % 12
                self._set("HeightFeet", feet)
                self._set("HeightInches", inches)
        elif key == "weight":
            if re.fullmatch(r"\d+", text):
                self._set("Weight", int(text))
        elif re.fullmatch(r"-?\d+", text):
            self._set(key, int(text))
        self.hint.configure(text="Click a value to change it; scroll over a stat to step it.",
                            foreground=ui_theme.QUIET)

    def _set(self, key: str, value: int) -> None:
        row = self.rows.get(key)
        if row is None:
            return
        value = int(max(row.spec.minimum, min(row.spec.maximum, value)))
        row.var.set(str(value))

    def _wheel(self, event) -> None:
        key = self._hit(event.x, event.y)
        if key not in card.STAT_KEYS or not self._editable(key):
            return
        current = self._int(key) or 0
        self._set(key, current + (1 if event.delta > 0 else -1))

    def _close_editor(self) -> None:
        if self._editor is not None:
            _key, _var, item, entry = self._editor
            self._editor = None
            self.canvas.delete(item)
            entry.destroy()
