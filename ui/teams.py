"""Teams tab - rename a team, order its players, move players onto it, boost it.

A team has no roster list of its own: each player points at his team, so
moving players rewrites those players, the same edit the Roster tab makes one
player at a time. Renaming edits the team blueprint's display name. Like every
other tab, changes are staged until Save.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from nbapg import roster
from ui.order import OrderBox

from ui import theme as ui_theme

QUIET = ui_theme.QUIET
# Placeholders the game may treat specially (no team, the old default); not
# real teams, so they are kept out of this tab.
HIDDEN_TEAMS = {"EmptyTeam", "EmptyTeamOld", "TeamDefault"}
CHANGED = ui_theme.CHANGED


class TeamsTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.loaded = False
        self.teams: list[tuple[str, str, str, int]] = []   # team, shown, shipped, players
        self.players: list[roster.PlayerEntry] = []
        self.orders: dict[str, list[roster.PlayerEntry]] = {}
        self.shipped_orders: dict[str, list[str]] = {}
        self.ratings: dict[str, float] = {}

        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        self.tree = ttk.Treeview(left, columns=("name", "players"), show="tree headings",
                                 height=24, selectmode="browse")
        # Column #0 holds each team's logo, read from the game's own paks.
        self.tree.column("#0", width=48, stretch=False, anchor="center")
        self._icons: dict[str, object] = {}
        self.tree.heading("name", text="Team")
        self.tree.heading("players", text="Players")
        self.tree.column("name", width=220)
        self.tree.column("players", width=80, anchor="e")
        self.tree.tag_configure("renamed", foreground=CHANGED)
        self.tree.pack(fill="y", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show())

        right = ttk.Frame(self, padding=(14, 0, 0, 0))
        right.pack(side="left", fill="both", expand=True)

        name_box = ttk.LabelFrame(right, text="Name shown in game", padding=8)
        name_box.pack(fill="x")
        self.name_var = tk.StringVar()
        ttk.Entry(name_box, textvariable=self.name_var, width=36).pack(side="left")
        ttk.Button(name_box, text="Rename", command=self._rename).pack(side="left", padx=6)
        ttk.Button(name_box, text="Shipped name", command=self._reset_name).pack(side="left")
        self.shipped_label = ttk.Label(name_box, text="", foreground=QUIET)
        self.shipped_label.pack(side="left", padx=8)
        ttk.Label(right, foreground=CHANGED, wraplength=560, justify="left",
                  text="Seen in game: the menus, cards and match screens show team logos, "
                       "not this name. To change what players see, repaint the logos "
                       "below.").pack(anchor="w", pady=(4, 0))

        logo_box = ttk.LabelFrame(right, text="Logos shown in game", padding=8)
        logo_box.pack(fill="x", pady=(10, 0))
        self.logo_row = ttk.Frame(logo_box)
        self.logo_row.pack(fill="x")
        self.logo_images: list = []
        buttons = ttk.Frame(logo_box)
        buttons.pack(fill="x", pady=(6, 0))
        ttk.Button(buttons, text="Repaint logos from image...",
                   command=self._repaint_logos).pack(side="left")
        ttk.Button(buttons, text="Shipped logos", command=self._reset_logos).pack(
            side="left", padx=6)
        ttk.Label(buttons, foreground=QUIET,
                  text="A square PNG with a clear background works best.").pack(side="left")

        lists = ttk.Notebook(right)
        lists.pack(fill="both", expand=True, pady=(10, 0))
        members = ttk.Frame(lists, padding=8)
        lists.add(members, text="Players on this team")
        ttk.Button(members, text="Boost this team...", command=self._boost).pack(
            side="bottom", anchor="w", pady=(8, 0))
        self.order = OrderBox(members, self._set_order)
        self.order.pack(fill="both", expand=True)

        move = ttk.Frame(lists, padding=8)
        lists.add(move, text="Move players here")
        ttk.Button(move, text="Move selected players here",
                   command=self._move).pack(side="bottom", anchor="w", pady=(6, 0))
        top = ttk.Frame(move)
        top.pack(fill="x")
        ttk.Label(top, text="Filter:").pack(side="left")
        self.filter_var = tk.StringVar()
        self.filter_var.trace_add("write", lambda *_: self._fill_pool())
        ttk.Entry(top, textvariable=self.filter_var, width=28).pack(side="left", padx=4)
        self.pool = tk.Listbox(move, height=10, selectmode="extended")
        self.pool.pack(fill="both", expand=True, pady=(6, 0))
        self.pool_items: list[roster.PlayerEntry] = []

    # ------------------------------------------------------------- loading

    def invalidate(self) -> None:
        self.loaded = False

    def load(self) -> None:
        manager = self.app.manager
        if manager is None or self.loaded:
            return
        selected = self._team()

        def work():
            players = manager.players()
            counts: dict[str, int] = {}
            for p in players:
                counts[p.team] = counts.get(p.team, 0) + 1
            rows = [(t, manager.team_display_name(t), manager.team_display_name(t, True),
                     counts.get(t, 0)) for t in manager.teams() if t not in HIDDEN_TEAMS]
            shipped = {t: [p.asset for p in manager.team_order(t, original=True)]
                       for t, *_ in rows}
            orders = {t: manager.team_order(t) for t, *_ in rows}
            ratings = {r["asset"]: r["overall"] or 0 for r in manager.ratings_overview()}
            return rows, players, orders, shipped, ratings

        def done(result):
            self.teams, self.players, self.orders, self.shipped_orders, self.ratings = result
            self.loaded = True
            self.tree.delete(*self.tree.get_children())
            for team, shown, shipped, count in self.teams:
                tags = ("renamed",) if shown != shipped else ()
                label = shown if shown == shipped else f"{shown}  (was {shipped})"
                self.tree.insert("", "end", iid=team, values=(label, count), tags=tags)
            if selected and self.tree.exists(selected):
                self.tree.selection_set(selected)
            elif self.teams:
                self.tree.selection_set(self.teams[0][0])
            self._show()
            self._load_icons([row[0] for row in self.teams])

        self.app.worker.submit(work, done, self.app.report_error)

    def _load_icons(self, teams: list[str]) -> None:
        manager = self.app.manager
        size = max(24, ui_theme.row_height(self) - 6)

        def work():
            return {t: manager.team_icon(t, (size, size)) for t in teams}

        def done(icons):
            from PIL import ImageTk
            for team, img in icons.items():
                if img is not None and self.tree.exists(team):
                    self._icons[team] = ImageTk.PhotoImage(img)
                    self.tree.item(team, image=self._icons[team])

        self.app.worker.submit(work, done, lambda *_: None)

    def _team(self) -> str:
        sel = self.tree.selection()
        return sel[0] if sel else ""

    def _show(self) -> None:
        team = self._team()
        row = next((r for r in self.teams if r[0] == team), None)
        if row is None:
            return
        self.name_var.set(row[1])
        self.shipped_label.configure(text=f"shipped: {row[2]}")
        self.order.set_team(team, [(p.asset, p.name) for p in self.orders[team]],
                            self.shipped_orders[team], self.ratings)
        self._fill_pool()
        self._show_logos(team)

    def _show_logos(self, team: str) -> None:
        manager = self.app.manager
        for child in self.logo_row.winfo_children():
            child.destroy()
        self.logo_images = []
        if manager is None:
            return

        def work():
            out = []
            for asset in manager.team_logos(team):
                img = manager.load_image(asset)
                img.thumbnail((84, 84))
                out.append((asset, img, manager.is_modded(asset)))
            return out

        def done(rows):
            if self._team() != team:
                return
            from PIL import ImageTk
            for child in self.logo_row.winfo_children():     # an earlier load may just have ended
                child.destroy()
            self.logo_images.clear()
            for asset, img, modded in rows:
                photo = ImageTk.PhotoImage(img)
                self.logo_images.append(photo)
                cell = ttk.Frame(self.logo_row)
                cell.pack(side="left", padx=(0, 8))
                ttk.Label(cell, image=photo).pack()
                ttk.Label(cell, text="repainted" if modded else "shipped",
                          foreground=CHANGED if modded else QUIET).pack()

        self.app.worker.submit(work, done, self.app.report_error)

    def _repaint_logos(self) -> None:
        team, manager = self._team(), self.app.manager
        if not team or manager is None:
            return
        path = filedialog.askopenfilename(
            title=f"Logo image for {team}",
            filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp"), ("All files", "*.*")])
        if not path:
            return

        def done(result):
            count, errors = result
            self._after(f"Repainted {count} logo(s) for {team}. Save to play it.")(None)
            if errors:
                messagebox.showwarning("Teams", "Not repainted:\n" + "\n".join(
                    f"{a.rsplit('/', 1)[-1]}: {e}" for a, e in errors))

        self.app.worker.submit(lambda: manager.repaint_team_logos(team, path), done,
                               self.app.report_error)

    def _reset_logos(self) -> None:
        team, manager = self._team(), self.app.manager
        if not team or manager is None:
            return
        self.app.worker.submit(lambda: manager.restore_team_logos(team),
                               lambda n: self._after(
                                   f"{team}: {n} logo(s) back to shipped.")(None),
                               self.app.report_error)

    def _fill_pool(self) -> None:
        team, text = self._team(), self.filter_var.get().strip().lower()
        self.pool.delete(0, "end")
        self.pool_items = sorted((p for p in self.players if p.team != team
                                  and (not text or text in p.name.lower()
                                       or text in p.team.lower())),
                                 key=lambda p: p.name)
        for p in self.pool_items:
            self.pool.insert("end", f"{p.name}  ({p.team})")

    # ------------------------------------------------------------- actions

    def _after(self, message: str):
        def done(_):
            self.loaded = False
            self.app.set_status(message)
            if hasattr(self.app, "refresh_mod_state"):
                self.app.refresh_mod_state()
            if hasattr(self.app, "roster_tab"):
                self.app.roster_tab.invalidate()
            self.load()
        return done

    def _rename(self) -> None:
        team, name, manager = self._team(), self.name_var.get().strip(), self.app.manager
        if not team or manager is None or not name:
            return
        self.app.worker.submit(lambda: manager.rename_team(team, name),
                               self._after(f"{team} renamed to {name}. Save to play it."),
                               self.app.report_error)

    def _reset_name(self) -> None:
        team, manager = self._team(), self.app.manager
        row = next((r for r in self.teams if r[0] == team), None)
        if row is None or manager is None:
            return
        self.app.worker.submit(lambda: manager.rename_team(team, row[2]),
                               self._after(f"{team} has its shipped name again."),
                               self.app.report_error)

    def _set_order(self, team: str, assets: list[str]) -> None:
        manager = self.app.manager
        if manager is None:
            return
        text = f"{team}: player order changed. Save to play it." if assets \
            else f"{team} has the game's own order again."
        self.app.worker.submit(lambda: manager.set_team_order(team, assets),
                               self._after(text), self.app.report_error)

    def _move(self) -> None:
        team, manager = self._team(), self.app.manager
        picked = [self.pool_items[i] for i in self.pool.curselection()]
        if not team or manager is None or not picked:
            return
        names = ", ".join(p.name for p in picked[:6]) + (
            f" and {len(picked) - 6} more" if len(picked) > 6 else "")
        if not messagebox.askyesno("Teams", f"Move {len(picked)} player(s) to {team}?\n\n{names}"):
            return

        def work():
            return manager.move_players_to_team([p.asset for p in picked], team)

        def done(result):
            moved, errors = result
            self._after(f"Moved {moved} player(s) to {team}. Save to play it.")(None)
            if errors:
                messagebox.showwarning("Teams", "Not moved:\n" + "\n".join(
                    f"{a.rsplit('/', 1)[-1]}: {e}" for a, e in errors[:10]))

        self.app.worker.submit(work, done, self.app.report_error)

    def _boost(self) -> None:
        team, manager = self._team(), self.app.manager
        if not team or manager is None:
            return
        dialog = BoostDialog(self.winfo_toplevel(), team)
        self.wait_window(dialog)
        if not dialog.result:
            return
        self.app.worker.submit(lambda: manager.boost_team(team, dialog.result),
                               lambda r: self._after(
                                   f"Boosted {r[0]} player(s) on {team}. Save to play it.")(None),
                               self.app.report_error)


class BoostDialog(tk.Toplevel):
    """Pick card stats and a value to set for a whole team."""

    def __init__(self, parent, team: str):
        super().__init__(parent)
        self.title(f"Boost {team}")
        self.transient(parent)
        self.result: dict[str, float] | None = None
        body = ttk.Frame(self, padding=12)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Set these card stats for every player on the team:").pack(
            anchor="w", pady=(0, 6))
        self.rows = []
        for spec in roster.CARD_STATS:
            row = ttk.Frame(body)
            row.pack(fill="x", pady=1)
            on = tk.BooleanVar(value=False)
            ttk.Checkbutton(row, text=spec.label, variable=on, width=22).pack(side="left")
            value = tk.StringVar(value=str(int(spec.maximum)))
            ttk.Spinbox(row, from_=spec.minimum, to=spec.maximum, textvariable=value,
                        width=5).pack(side="left")
            self.rows.append((spec, on, value))
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Apply", command=self._ok).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="right", padx=6)

    def _ok(self) -> None:
        out = {}
        for spec, on, value in self.rows:
            if on.get():
                try:
                    number = float(value.get())
                except ValueError:
                    continue
                out[spec.key] = max(spec.minimum, min(spec.maximum, number))
        self.result = out or None
        self.destroy()
