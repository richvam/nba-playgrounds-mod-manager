"""Rating tools window - overall ratings, card/gameplay sync, randomiser.

Opened from the Roster tab. The table sorts by any column; "Out of step" counts
the gameplay ratings that no longer match the player's card stats by the
shipped roster's own tables (see nbapg/ratings.py).
"""

from __future__ import annotations

import random
import tkinter as tk
from tkinter import messagebox, ttk

from nbapg import ratings

from ui import theme as ui_theme

QUIET = ui_theme.QUIET
CHANGED = ui_theme.CHANGED
COLUMNS = ["name", "team", "overall", *ratings.CARD_KEYS, "step"]
HEADINGS = {"name": "Player", "team": "Team", "overall": "OVR", "step": "Out of step",
            "PT3": "3PT", "PT2": "2PT"}


class RatingsWindow(tk.Toplevel):
    def __init__(self, parent, app, on_change=None):
        super().__init__(parent)
        self.app = app
        self.on_change = on_change
        self.title("Rating tools")
        self.geometry("980x620")
        self.rows: list[dict] = []
        self.sort = ("overall", True)

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)
        ttk.Label(body, foreground=QUIET, wraplength=940, justify="left",
                  text="Card stats (0-10) are what the card shows; gameplay ratings drive "
                       "play. The shipped roster keeps them in step by fixed tables - "
                       "Sync puts a player's gameplay ratings back in step with his card. "
                       "OVR is the card average x10. Click a heading to sort.").pack(
            anchor="w", pady=(0, 6))

        top = ttk.Frame(body)
        top.pack(fill="x")
        ttk.Label(top, text="Filter:").pack(side="left")
        self.filter = tk.StringVar()
        self.filter.trace_add("write", lambda *_: self._fill())
        ttk.Entry(top, textvariable=self.filter, width=24).pack(side="left", padx=4)
        self.only_bad = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Only out of step", variable=self.only_bad,
                        command=self._fill).pack(side="left", padx=8)
        self.count = ttk.Label(top, foreground=QUIET)
        self.count.pack(side="right")

        frame = ttk.Frame(body)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        self.tree = ttk.Treeview(frame, columns=COLUMNS, show="headings", selectmode="extended")
        for c in COLUMNS:
            self.tree.heading(c, text=HEADINGS.get(c, c), command=lambda c=c: self._sort_by(c))
            self.tree.column(c, width={"name": 180, "team": 150, "step": 90}.get(c, 48),
                             anchor="w" if c in ("name", "team") else "center")
        self.tree.tag_configure("bad", foreground=CHANGED)
        bar = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Sync selected", command=self._sync_selected).pack(side="left")
        ttk.Button(buttons, text="Sync everyone out of step",
                   command=self._sync_all).pack(side="left", padx=6)
        ttk.Button(buttons, text="Randomise selected...",
                   command=self._randomise).pack(side="left")
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")
        self.load()

    # ------------------------------------------------------------- data

    def load(self) -> None:
        manager = self.app.manager
        self.count.configure(text="Reading the roster...")

        def done(rows):
            self.rows = rows
            self._fill()

        self.app.worker.submit(manager.ratings_overview, done, self.app.report_error)

    def _key(self, row: dict, column: str):
        if column == "name":
            return row["name"].lower()
        if column == "team":
            return row["team"].lower()
        if column == "overall":
            return row["overall"] or 0
        if column == "step":
            return len(row["out_of_step"])
        return row["card"].get(column) or 0

    def _sort_by(self, column: str) -> None:
        current, reverse = self.sort
        self.sort = (column, not reverse if current == column else column not in ("name", "team"))
        self._fill()

    def _fill(self) -> None:
        if not self.winfo_exists():
            return
        text = self.filter.get().strip().lower()
        column, reverse = self.sort
        rows = [r for r in self.rows
                if (not text or text in r["name"].lower() or text in r["team"].lower())
                and (not self.only_bad.get() or r["out_of_step"])]
        rows.sort(key=lambda r: self._key(r, column), reverse=reverse)
        self.tree.delete(*self.tree.get_children())
        for r in rows:
            card = [("" if r["card"].get(k) is None else int(r["card"][k]))
                    for k in ratings.CARD_KEYS]
            step = len(r["out_of_step"])
            self.tree.insert("", "end", iid=r["asset"], tags=("bad",) if step else (),
                             values=(r["name"], r["team"], r["overall"] or "", *card,
                                     step or ""))
        bad = sum(1 for r in self.rows if r["out_of_step"])
        self.count.configure(text=f"{len(rows)} shown, {bad} out of step")

    # ------------------------------------------------------------- actions

    def _run(self, work, label: str) -> None:
        def done(result):
            changed, errors = result
            self.app.set_status(f"{label}: {changed} player(s) changed. Save to play it.")
            if errors:
                messagebox.showwarning("Rating tools", "Not changed:\n" + "\n".join(
                    f"{a.rsplit('/', 1)[-1]}: {e}" for a, e in errors[:10]), parent=self)
            if self.on_change:
                self.on_change()
            self.load()

        self.app.worker.submit(work, done, self.app.report_error)

    def _sync_selected(self) -> None:
        picked = list(self.tree.selection())
        if picked:
            manager = self.app.manager
            self._run(lambda: manager.sync_ratings(picked), "Synced")

    def _sync_all(self) -> None:
        picked = [r["asset"] for r in self.rows if r["out_of_step"]]
        if not picked:
            return
        if not messagebox.askyesno(
                "Rating tools", f"Set the gameplay ratings of {len(picked)} player(s) from "
                                "their card stats?", parent=self):
            return
        manager = self.app.manager
        self._run(lambda: manager.sync_ratings(picked), "Synced")

    def _randomise(self) -> None:
        picked = list(self.tree.selection())
        if not picked:
            messagebox.showinfo("Rating tools", "Select players first (Ctrl+A for all shown).",
                                parent=self)
            return
        dialog = RandomiseDialog(self, len(picked))
        self.wait_window(dialog)
        if not dialog.result:
            return
        seed, spread, sync = dialog.result
        manager = self.app.manager
        self._run(lambda: manager.randomize_ratings(picked, seed, spread, sync),
                  f"Randomised (seed {seed})")


class RandomiseDialog(tk.Toplevel):
    def __init__(self, parent, count: int):
        super().__init__(parent)
        self.title("Randomise ratings")
        self.transient(parent)
        self.result = None
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=f"Move each card stat of {count} player(s) up or down at "
                             "random.").pack(anchor="w")
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="By up to").pack(side="left")
        self.spread = tk.StringVar(value="2")
        ttk.Spinbox(row, from_=1, to=9, textvariable=self.spread, width=4).pack(
            side="left", padx=4)
        ttk.Label(row, text="points (kept within 1-10)").pack(side="left")
        row = ttk.Frame(body)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Seed:").pack(side="left")
        self.seed = tk.StringVar(value=str(random.randint(1, 99999)))
        ttk.Entry(row, textvariable=self.seed, width=8).pack(side="left", padx=4)
        ttk.Label(row, text="the same seed and players give the same result",
                  foreground=QUIET).pack(side="left")
        self.sync = tk.BooleanVar(value=True)
        ttk.Checkbutton(body, text="Also set gameplay ratings to match the new cards",
                        variable=self.sync).pack(anchor="w", pady=(6, 0))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Randomise", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    def _ok(self) -> None:
        try:
            seed, spread = int(self.seed.get()), max(1, min(9, int(self.spread.get())))
        except ValueError:
            return
        self.result = (seed, spread, self.sync.get())
        self.destroy()
