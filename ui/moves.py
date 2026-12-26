"""Pick moves - build one action's animation set move by move.

Every move in the game is a whole element of a `*Variations` array: a montage
plus the situations it is picked in. The dialog shows the player's set on the
left and every distinct move the game has on the right (the stock set first,
then the ones only some players use), and hands the result back as the list
`ModManager.set_animation_moves` takes.

Switching a move off keeps it in the set but stops the game picking it; its
weight is how often it is picked among the moves that fit. Signature moves
ship inside the stock set switched off, so "turning on" Pippen's dunk for
anyone is one tick.
"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import messagebox, ttk

from ui import theme as ui_theme

QUIET_COLOUR = ui_theme.QUIET


class MovesDialog(tk.Toplevel):
    """Edit `moves` (a list of picks with labels); `result` is the new list or None."""

    def __init__(self, parent, player_name: str, action: str, moves: list[dict],
                 pool: list[dict]):
        super().__init__(parent)
        self.title(f"{player_name} - {action} moves")
        self.transient(parent)
        style = ttk.Style(self)
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        style.configure("Moves.Treeview", rowheight=line + 6)
        self.result: list[dict] | None = None
        self.moves = [dict(m) for m in moves]
        self.pool = [dict(p) for p in pool]
        # Moves that read the same differ in fields not summarised (timing,
        # cinematics); number them so they can be told apart.
        seen: dict[tuple, int] = {}
        for p in self.pool:
            key = (p["label"], p.get("situation", ""))
            seen[key] = seen.get(key, 0) + 1
            if seen[key] > 1:
                p["label"] = f"{p['label']} ({seen[key]})"
        self.shown_pool: list[dict] = []

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, wraplength=900, justify="left", foreground=QUIET_COLOUR,
                  text=f"Each move carries the situations the game picks it in (distance, "
                       f"direction, which side of the hoop). Switched-off moves stay in the "
                       f"set but are never picked; weight is how often a move is picked among "
                       f"those that fit. Keep a spread of moves: a situation with no move "
                       f"left switched on falls back to whatever the game finds.").pack(
            anchor="w", pady=(0, 8))

        panes = ttk.Frame(body)
        panes.pack(fill="both", expand=True)
        panes.columnconfigure(0, weight=1)
        panes.columnconfigure(2, weight=1)
        panes.rowconfigure(1, weight=1)

        self.count_var = tk.StringVar()
        ttk.Label(panes, textvariable=self.count_var).grid(row=0, column=0, sticky="w")
        em = tkfont.nametofont("TkDefaultFont").measure("m")
        self.mine = ttk.Treeview(panes, columns=("on", "weight", "move", "when"),
                                 show="headings", selectmode="extended", height=16,
                                 style="Moves.Treeview")
        for col, text, width in (("on", "On", 3), ("weight", "Weight", 5),
                                 ("move", "Move", 18), ("when", "Picked when", 16)):
            self.mine.heading(col, text=text)
            self.mine.column(col, width=width * em, stretch=col in ("move", "when"),
                             anchor="center" if col in ("on", "weight") else "w")
        self.mine.grid(row=1, column=0, sticky="nsew")
        self.mine.bind("<Double-1>", lambda e: self._toggle())

        middle = ttk.Frame(panes, padding=(8, 0))
        middle.grid(row=1, column=1, sticky="ns")
        ttk.Button(middle, text="< Add", command=self._add).pack(fill="x", pady=(40, 2))
        ttk.Button(middle, text="Remove", command=self._remove).pack(fill="x", pady=2)
        ttk.Separator(middle).pack(fill="x", pady=8)
        ttk.Button(middle, text="On / off", command=self._toggle).pack(fill="x", pady=2)
        ttk.Button(middle, text="Up", command=lambda: self._move(-1)).pack(fill="x", pady=2)
        ttk.Button(middle, text="Down", command=lambda: self._move(1)).pack(fill="x", pady=2)
        ttk.Label(middle, text="Weight").pack(anchor="w", pady=(10, 0))
        self.weight_var = tk.StringVar(value="1")
        ttk.Spinbox(middle, from_=0, to=100, width=6,
                    textvariable=self.weight_var).pack(fill="x")
        ttk.Button(middle, text="Set weight", command=self._set_weight).pack(fill="x", pady=2)

        right_head = ttk.Frame(panes)
        right_head.grid(row=0, column=2, sticky="ew")
        ttk.Label(right_head, text="Every move in the game").pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self._fill_pool())
        ttk.Entry(right_head, textvariable=self.filter_var, width=18).pack(side="right")
        ttk.Label(right_head, text="Find").pack(side="right", padx=4)
        self.pool_tree = ttk.Treeview(panes, columns=("move", "when", "who"), show="headings",
                                      selectmode="extended", height=16,
                                      style="Moves.Treeview")
        for col, text, width in (("move", "Move", 18), ("when", "Picked when", 16),
                                 ("who", "Played by", 10)):
            self.pool_tree.heading(col, text=text)
            self.pool_tree.column(col, width=width * em)
        self.pool_tree.grid(row=1, column=2, sticky="nsew")
        self.pool_tree.bind("<Double-1>", lambda e: self._add())

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Apply", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(buttons, text="Shipped set", command=self._shipped).pack(side="left")

        self._fill_mine()
        self._fill_pool()

    # ------------------------------------------------------------- views

    def _fill_mine(self, select: list[int] | None = None) -> None:
        self.mine.delete(*self.mine.get_children())
        for i, m in enumerate(self.moves):
            self.mine.insert("", "end", iid=str(i), values=(
                "" if m.get("disabled") else "on",
                "" if m.get("weight") is None else m["weight"], m.get("label", "?"),
                m.get("situation", "")))
        for i in select or []:
            if 0 <= i < len(self.moves):
                self.mine.selection_add(str(i))
        on = sum(1 for m in self.moves if not m.get("disabled"))
        self.count_var.set(f"His set: {len(self.moves)} moves, {on} switched on")

    def _fill_pool(self) -> None:
        needle = self.filter_var.get().strip().lower()
        self.pool_tree.delete(*self.pool_tree.get_children())
        self.shown_pool = []
        for p in self.pool:
            who = "everyone" if p.get("stock") else ", ".join(p.get("owners") or []) or "nobody"
            text = f"{p['label']} {p.get('situation', '')} {who}".lower()
            if needle and needle not in text:
                continue
            self.pool_tree.insert("", "end", iid=str(len(self.shown_pool)),
                                  values=(p["label"], p.get("situation", ""), who))
            self.shown_pool.append(p)

    def _selected(self) -> list[int]:
        return sorted(int(i) for i in self.mine.selection())

    # ----------------------------------------------------------- actions

    def _add(self) -> None:
        picked = [self.shown_pool[int(i)] for i in self.pool_tree.selection()]
        if not picked:
            return
        start = len(self.moves)
        for p in picked:
            self.moves.append({"from": p["from"], "index": p["index"], "label": p["label"],
                               "situation": p.get("situation", ""), "disabled": False,
                               "weight": p.get("weight")})
        self._fill_mine(list(range(start, len(self.moves))))
        self.mine.see(str(len(self.moves) - 1))

    def _remove(self) -> None:
        drop = set(self._selected())
        if drop and len(drop) >= len(self.moves):
            messagebox.showinfo("Pick moves", "A set needs at least one move.", parent=self)
            return
        self.moves = [m for i, m in enumerate(self.moves) if i not in drop]
        self._fill_mine()

    def _toggle(self) -> None:
        chosen = self._selected()
        for i in chosen:
            self.moves[i]["disabled"] = not self.moves[i].get("disabled")
        self._fill_mine(chosen)

    def _move(self, step: int) -> None:
        chosen = self._selected()
        if not chosen:
            return
        order = chosen if step < 0 else list(reversed(chosen))
        moved = []
        for i in order:
            j = i + step
            if 0 <= j < len(self.moves) and j not in moved:
                self.moves[i], self.moves[j] = self.moves[j], self.moves[i]
                moved.append(j)
            else:
                moved.append(i)
        self._fill_mine(moved)

    def _set_weight(self) -> None:
        try:
            weight = max(0, int(self.weight_var.get()))
        except ValueError:
            return
        chosen = self._selected()
        for i in chosen:
            if self.moves[i].get("weight") is not None:
                self.moves[i]["weight"] = weight
        self._fill_mine(chosen)

    def _shipped(self) -> None:
        self.result = []          # empty list: back to the shipped set
        self.destroy()

    def _ok(self) -> None:
        if not self.moves:
            return
        if not any(not m.get("disabled") for m in self.moves):
            messagebox.showinfo("Pick moves", "Switch at least one move on.", parent=self)
            return
        self.result = [{k: m.get(k) for k in ("from", "index", "disabled", "weight")}
                       for m in self.moves]
        self.destroy()
