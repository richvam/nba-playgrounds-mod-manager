"""PG2 Import tab - bring an NBA Playgrounds 2 player into the PG1 roster.

What comes across: the name, team, card and gameplay ratings, height, weight
and season stats, the build, a team kit borrowed from a PG1 team-mate, the
head's shape (experimental: a copy of a PG1 head reshaped onto the PG2 head)
and the face, baked into textures. What does not: PG2's materials (full
material clones crash PG1). With his own head mesh the face goes on textures
of his own, worn through a small child of the PG1 head's material, so the
head's original owner is untouched. Without it the PG1 head's own textures
are repainted in place (the original owner shows the new face too), and the
tab asks for confirmation.

The PG2 install is only ever read. The host app supplies `worker`, `manager`,
`set_status()`, `report_error()` and `refresh_mod_state()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from nbapg import appearance, modmanager, pg2, pg2port

from ui import theme as ui_theme

QUIET_COLOUR = ui_theme.QUIET
WARN_COLOUR = ui_theme.CHANGED
PREVIEW = 220
AUTO_OUTFIT = "Auto (a team-mate's kit)"
NO_ANIMATIONS = "Stock (no signature moves)"

LIMITATIONS = (
    "Brings across the PG2 name, team, ratings, bio, build, kit and face.\n"
    "- Head shape: with 'port head mesh' the player gets his own copy of the PG1\n"
    "  head, reshaped onto the PG2 head (experimental). Without it he wears the\n"
    "  PG1 head you pick unchanged.\n"
    "- Jersey: borrowed from a PG1 player on the same team (shared, so his number shows).\n"
    "- Face: with his own head mesh it goes on textures and a head material of\n"
    "  his own (a child of that head's material), so its owner is untouched.\n"
    "  Without the head mesh it is painted onto that head's own textures, so its\n"
    "  original owner shows the new face too.\n"
    "- Colours are synthesised from PG2's skin parameters; expect approximate tones.\n"
    "- Checked in game: name, kit, own number, ported head and face."
)


class PG2Tab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.loaded = False
        self.archive: pg2.PG2Archive | None = None
        self.players: list[pg2.PG2Player] = []
        self.shown: list[pg2.PG2Player] = []
        self.heads: list[appearance.Part] = []
        self._previews: list[ImageTk.PhotoImage] = []

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="NBA Playgrounds 2 folder:").pack(side="left")
        self.path_var = tk.StringVar()
        ttk.Entry(top, textvariable=self.path_var, width=60, state="readonly").pack(
            side="left", padx=6, fill="x", expand=True)
        ttk.Button(top, text="Browse...", command=self._browse).pack(side="left")
        ttk.Button(top, text="Detect", command=self._detect).pack(side="left", padx=(4, 0))

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=(8, 0))

        left = ttk.Frame(body)
        left.pack(side="left", fill="y")
        filt = ttk.Frame(left)
        filt.pack(fill="x")
        ttk.Label(filt, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._fill_list())
        ttk.Entry(filt, textvariable=self.search_var, width=20).pack(side="left", padx=4)
        self.new_only = tk.BooleanVar(value=True)
        ttk.Checkbutton(filt, text="New to PG1 only", variable=self.new_only,
                        command=self._fill_list).pack(side="left")
        self.listbox = tk.Listbox(left, width=36, height=24, exportselection=False,
                                  selectmode="extended")
        self.listbox.pack(fill="y", expand=True, pady=(4, 0))
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._on_select())
        self.count_label = ttk.Label(left, text="", foreground=QUIET_COLOUR)
        self.count_label.pack(anchor="w")

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.title_label = ttk.Label(right, text="", font=("", 12, "bold"))
        self.title_label.pack(anchor="w")
        self.detail_label = ttk.Label(right, text="", foreground=QUIET_COLOUR, justify="left")
        self.detail_label.pack(anchor="w")

        pics = ttk.Frame(right)
        pics.pack(anchor="w", pady=6)
        self.pg2_pic = ttk.Label(pics, text="PG2 face", compound="top")
        self.pg2_pic.pack(side="left")
        self.port_pic = ttk.Label(pics, text="On the PG1 head", compound="top")
        self.port_pic.pack(side="left", padx=8)

        form = ttk.Frame(right)
        form.pack(anchor="w", fill="x")
        ttk.Label(form, text="PG1 head:").grid(row=0, column=0, sticky="w")
        self.head_var = tk.StringVar()
        self.head_box = ttk.Combobox(form, textvariable=self.head_var, width=40, state="readonly")
        self.head_box.grid(row=0, column=1, sticky="w", padx=4)
        self.head_box.bind("<<ComboboxSelected>>", lambda _e: self._head_changed())
        ttk.Button(form, text="Closest tone", command=self._suggest_head).grid(row=0, column=2)
        ttk.Button(form, text="Preview", command=self._preview_port).grid(row=0, column=3, padx=4)
        self.users_label = ttk.Label(form, text="", foreground=WARN_COLOUR)
        self.users_label.grid(row=1, column=1, columnspan=3, sticky="w")

        ttk.Label(form, text="Blueprint donor:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.donor_var = tk.StringVar()
        self.donor_box = ttk.Combobox(form, textvariable=self.donor_var, width=40, state="readonly")
        self.donor_box.grid(row=2, column=1, sticky="w", padx=4, pady=(6, 0))

        ttk.Label(form, text="Kit from:").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.outfit_var = tk.StringVar(value=AUTO_OUTFIT)
        self.outfit_box = ttk.Combobox(form, textvariable=self.outfit_var, width=40,
                                       state="readonly")
        self.outfit_box.grid(row=3, column=1, sticky="w", padx=4, pady=(6, 0))
        self.outfit_sources: dict[str, str] = {}

        ttk.Label(form, text="Own jersey number:").grid(row=4, column=0, sticky="w", pady=(6, 0))
        jersey_row = ttk.Frame(form)
        jersey_row.grid(row=4, column=1, columnspan=3, sticky="w", padx=4, pady=(6, 0))
        self.jersey_var = tk.StringVar()
        ttk.Entry(jersey_row, textvariable=self.jersey_var, width=4).pack(side="left")
        self.jersey_route = tk.StringVar(value="child")
        ttk.Radiobutton(jersey_row, text="own material",
                        variable=self.jersey_route, value="child").pack(side="left", padx=(8, 0))
        ttk.Radiobutton(jersey_row, text="commentator's (safe, one kit)",
                        variable=self.jersey_route, value="commentator").pack(side="left", padx=(4, 0))
        ttk.Label(form, text="Blank keeps the borrowed kit as it is (team-mate's name and number).",
                  foreground=QUIET_COLOUR).grid(row=5, column=1, columnspan=3, sticky="w", padx=4)

        # Optional signature moves, copied from a PG1 player who has his own.
        self.anim_vars: dict[str, tk.StringVar] = {}
        self.anim_boxes: dict[str, ttk.Combobox] = {}
        self.anim_sources: dict[str, dict[str, str]] = {}
        for i, (action, label) in enumerate((("Dunk", "Dunks from:"),
                                             ("Shoot", "Jump shot from:"))):
            ttk.Label(form, text=label).grid(row=6 + i, column=0, sticky="w", pady=(6, 0))
            var = tk.StringVar(value=NO_ANIMATIONS)
            box = ttk.Combobox(form, textvariable=var, width=40, state="readonly",
                               values=[NO_ANIMATIONS])
            box.grid(row=6 + i, column=1, sticky="w", padx=4, pady=(6, 0))
            self.anim_vars[action], self.anim_boxes[action] = var, box

        opts = ttk.Frame(right)
        opts.pack(anchor="w", pady=6)
        self.port_face = tk.BooleanVar(value=True)
        self.port_normals = tk.BooleanVar(value=True)
        self.port_stats = tk.BooleanVar(value=True)
        self.accept_shared = tk.BooleanVar(value=False)
        ttk.Checkbutton(opts, text="Port face textures", variable=self.port_face).pack(anchor="w")
        ttk.Checkbutton(opts, text="Include normal map", variable=self.port_normals).pack(anchor="w")
        ttk.Checkbutton(opts, text="Port ratings, bio and season stats",
                        variable=self.port_stats).pack(anchor="w")
        ttk.Checkbutton(opts, text="Without a head mesh: I understand the head's original "
                             "owner gets this face too",
                        variable=self.accept_shared).pack(anchor="w")
        self.port_mesh = tk.BooleanVar(value=True)
        self.mesh_box = ttk.Checkbutton(
            opts, text="Experimental: port head mesh (own head, reshaped to PG2)",
            variable=self.port_mesh)
        self.mesh_box.pack(anchor="w")

        buttons = ttk.Frame(right)
        buttons.pack(anchor="w", pady=(4, 8))
        self.import_btn = ttk.Button(buttons, text="Import into PG1 roster",
                                     command=self._import)
        self.import_btn.pack(side="left")
        self.batch_btn = ttk.Button(buttons, text="Import all selected...",
                                    command=self._import_batch)
        self.batch_btn.pack(side="left", padx=6)
        ttk.Label(buttons, foreground=QUIET_COLOUR,
                  text="Ctrl- or Shift-click to pick several").pack(side="left")
        ttk.Label(right, text=LIMITATIONS, foreground=QUIET_COLOUR, justify="left").pack(anchor="w")

    # ----------------------------------------------------------- loading

    def load(self) -> None:
        if self.loaded or self.app.manager is None:
            return
        root = pg2.resolve_pg2_root()
        if root is None:
            self.path_var.set("")
            self.app.set_status("NBA Playgrounds 2 not found - use Browse... to pick its folder.")
            return
        self._open(root)

    def _detect(self) -> None:
        root = pg2.detect_pg2_root()
        if root is None:
            messagebox.showinfo("PG2 Import", "NBA Playgrounds 2 was not found automatically.")
            return
        self._open(root)

    def _browse(self) -> None:
        folder = filedialog.askdirectory(title="Choose the NBA Playgrounds 2 folder")
        if not folder:
            return
        root = pg2.normalise_pg2_root(folder)
        if root is None:
            messagebox.showerror("PG2 Import", f"{folder} is not an NBA Playgrounds 2 install.")
            return
        pg2.remember_pg2_root(root)
        self._open(root)

    def _open(self, root) -> None:
        manager = self.app.manager
        self.path_var.set(str(root))
        self.app.set_status("Reading NBA Playgrounds 2...")

        def work():
            archive = pg2.PG2Archive(root)
            players = manager.pg2_players(archive)
            heads = manager.appearance_parts()["heads"]
            donors = manager.donor_candidates()
            moves = {a: manager.animation_sources(a) for a in ("Dunk", "Shoot")}
            return archive, players, heads, donors, moves

        def done(result):
            if self.archive is not None:
                self.archive.close()
            self.archive, self.players, self.heads, donors, moves = result
            for action, sources in moves.items():
                self.anim_sources[action] = {f"{p.name} ({p.team or 'no team'})": p.asset
                                             for p in sources}
                self.anim_boxes[action]["values"] = (
                    [NO_ANIMATIONS] + sorted(self.anim_sources[action]))
                self.anim_vars[action].set(NO_ANIMATIONS)
            self.head_box["values"] = [h.label for h in self.heads]
            self.donors = {p.name: p.asset for p in donors}
            self.donor_box["values"] = sorted(self.donors)
            default = next((n for n, a in self.donors.items()
                            if a == modmanager.PG2_DEFAULT_DONOR), "")
            self.donor_var.set(default)
            self.outfit_sources = {p.name: p.asset for p in donors}
            self.outfit_box["values"] = [AUTO_OUTFIT] + sorted(self.outfit_sources)
            self.outfit_var.set(AUTO_OUTFIT)
            self.loaded = True
            self._fill_list()
            new = sum(not p.in_pg1 for p in self.players)
            self.app.set_status(f"{len(self.players)} PG2 players, {new} not in PG1.")

        self.app.worker.submit(work, done, self.app.report_error)

    def _fill_list(self) -> None:
        text = self.search_var.get().strip().lower()
        self.shown = [p for p in self.players
                      if (not self.new_only.get() or not p.in_pg1)
                      and (not text or text in p.name.lower())]
        self.listbox.delete(0, "end")
        for p in self.shown:
            mark = "" if p.head_mesh else "  (no PG2 head)"
            self.listbox.insert("end", f"{p.name}{'  [in PG1]' if p.in_pg1 else ''}{mark}")
        self.count_label.configure(text=f"{len(self.shown)} shown")

    # ----------------------------------------------------------- selection

    def _selected(self) -> pg2.PG2Player | None:
        sel = self.listbox.curselection()
        return self.shown[sel[0]] if sel else None

    def _head_asset(self) -> str:
        label = self.head_var.get()
        return next((h.asset for h in self.heads if h.label == label), "")

    def _set_head(self, asset: str) -> None:
        part = next((h for h in self.heads if h.asset == asset), None)
        self.head_var.set(part.label if part else "")
        self._head_changed()

    def _head_changed(self) -> None:
        asset = self._head_asset()
        self.accept_shared.set(False)
        if not asset:
            self.users_label.configure(text="")
            return
        manager = self.app.manager

        def done(users):
            names = ", ".join(users) or "nobody else"
            self.users_label.configure(text=f"This head is worn by: {names}")

        self.app.worker.submit(lambda: manager.head_users(asset), done, self.app.report_error)

    def _on_select(self) -> None:
        player = self._selected()
        if player is None or self.archive is None:
            return
        archive = self.archive
        self.title_label.configure(text=player.name)
        self.port_pic.configure(image="")

        def work():
            details = pg2.player_details(archive, player)
            face = pg2port.load_face(archive, player, size=256) if player.textures else None
            return details, face

        def done(result):
            details, face = result
            bits = [f"PG2 folder {player.folder}"]
            for key in ("ShortCharacterName", "Team", "BodyType"):
                if details.get(key):
                    bits.append(f"{key}: {details[key]}")
            card = "  ".join(f"{k} {details[k]}" for k in pg2.CARD_TO_GAMEPLAY if k in details)
            if card:
                bits.append(card)
            if not player.head_mesh:
                bits.append("No PG2 head mesh shipped: name and stats only.")
            self.detail_label.configure(text="\n".join(bits))
            self.port_face.set(bool(player.head_mesh))
            self.port_mesh.set(bool(player.head_mesh))
            self.mesh_box.state(["!disabled"] if player.head_mesh else ["disabled"])
            self._face = face
            from nbapg import pg2_numbers
            self.jersey_var.set(pg2_numbers.number_for(player.name))
            if face is not None:
                self._show(self.pg2_pic, pg2port.preview(face, PREVIEW), "PG2 face (synthesised colour)")
                self._suggest_head()

        self.app.worker.submit(work, done, self.app.report_error)

    def _show(self, label, image: Image.Image, caption: str) -> None:
        photo = ImageTk.PhotoImage(image.convert("RGB").resize((PREVIEW, PREVIEW)))
        self._previews.append(photo)
        self._previews = self._previews[-4:]
        label.configure(image=photo, text=caption)

    def _suggest_head(self) -> None:
        face = getattr(self, "_face", None)
        if face is None:
            return
        manager = self.app.manager
        self.app.set_status("Matching skin tone against PG1 heads...")

        def done(picks):
            if picks:
                self._set_head(picks[0])
            self.app.set_status("Head chosen by closest skin tone.")

        self.app.worker.submit(lambda: manager.suggest_pg2_head(face.skin_linear()),
                               done, self.app.report_error)

    def _preview_port(self) -> None:
        player, head = self._selected(), self._head_asset()
        if player is None or not head or not player.head_mesh:
            return
        manager, archive = self.app.manager, self.archive
        self.app.set_status("Projecting the PG2 face onto the PG1 head...")

        def done(result):
            ported, _ = result
            if ported.diffuse is not None:
                self._show(self.port_pic, ported.diffuse, "On the PG1 head's texture sheet")
            self.app.set_status(f"Face covers {ported.coverage:.0%} of the sheet.")

        reshape = self.port_mesh.get()
        normals = self.port_normals.get()

        def work():
            transplant = None
            if reshape:
                _, transplant = manager.port_pg2_head_mesh(archive, player, head)
            return manager.port_pg2_face(archive, player, head, port_normals=normals,
                                         transplant=transplant)

        self.app.worker.submit(work, done, self.app.report_error)

    # ----------------------------------------------------------- import

    def _import_batch(self) -> None:
        picked = [self.shown[i] for i in self.listbox.curselection()]
        picked = [p for p in picked if not p.in_pg1]
        if self.archive is None or not picked:
            messagebox.showinfo("PG2 Import", "Select players that are not in PG1 yet "
                                              "(Ctrl- or Shift-click for several).")
            return
        faces = sum(1 for p in picked if p.head_mesh)
        if not messagebox.askyesno(
                "PG2 Import",
                f"Import {len(picked)} player(s)?\n\n"
                f"{faces} get their own PG2 head and face; the rest name and stats "
                "only. Each gets the PG1 head closest to his skin tone and the same "
                "defaults as a single import. Each adds roughly 15 MB to the mod pak, "
                "and this can take a while. Save to play them."):
            return
        manager, archive = self.app.manager, self.archive
        self.batch_btn.state(["disabled"])
        self.import_btn.state(["disabled"])
        self.app.progress.configure(value=0, maximum=100)

        def progress(i, total, name):
            self.app.worker.post(self.app._batch_progress, "Importing", i, total)
            if name:
                self.app.worker.post(self.app.set_status,
                                     f"Importing {name} ({i + 1} of {total})...")

        def done(result):
            records, errors = result
            self.batch_btn.state(["!disabled"])
            self.import_btn.state(["!disabled"])
            self.app.progress.configure(value=0)
            for p in picked:
                if p.name not in {n for n, _ in errors}:
                    p.in_pg1 = True
            self._fill_list()
            roster_tab = getattr(self.app, "roster_tab", None)
            if roster_tab is not None and hasattr(roster_tab, "invalidate"):
                roster_tab.invalidate()
            self.app.refresh_mod_state()
            self.app.set_status(f"Imported {len(records)} PG2 player(s). Save to play them.")
            if errors:
                messagebox.showwarning("PG2 Import", "Not imported:\n" + "\n".join(
                    f"{n}: {e}" for n, e in errors[:12]))

        def failed(exc, *rest):
            self.batch_btn.state(["!disabled"])
            self.import_btn.state(["!disabled"])
            self.app.report_error(exc, *rest)

        self.app.worker.submit(lambda: manager.import_pg2_batch(archive, picked, progress),
                               done, failed)

    def _import(self) -> None:
        player = self._selected()
        if player is None or self.archive is None:
            messagebox.showinfo("PG2 Import", "Pick a PG2 player first.")
            return
        head = self._head_asset()
        port_face = self.port_face.get() and bool(player.head_mesh)
        if not head:
            messagebox.showinfo("PG2 Import", "Pick a PG1 head for the new player.")
            return
        port_mesh = self.port_mesh.get() and bool(player.head_mesh)
        face_route = "own" if port_mesh else "repaint"
        if port_face and face_route == "repaint" and not self.accept_shared.get():
            messagebox.showwarning(
                "PG2 Import",
                "Without his own head mesh, porting the face repaints the chosen head's "
                "own textures, so every player wearing that head shows the new face.\n\n"
                "Tick the confirmation box, port the head mesh, or untick 'Port face "
                "textures'.")
            return
        manager, archive = self.app.manager, self.archive
        donor = self.donors.get(self.donor_var.get(), "")
        outfit_source = self.outfit_sources.get(self.outfit_var.get(), "")
        number = self.jersey_var.get().strip()
        if number and not (number.isdigit() and len(number) <= 2):
            messagebox.showinfo("PG2 Import", "A jersey number is one or two digits.")
            return
        route = self.jersey_route.get()
        moves = {action: self.anim_sources.get(action, {}).get(var.get(), "")
                 for action, var in self.anim_vars.items()}
        moves = {a: src for a, src in moves.items() if src}
        self.import_btn.state(["disabled"])
        self.app.set_status(f"Importing {player.name}...")

        def work():
            return manager.import_pg2_player(
                archive, player, donor_asset=donor, head_asset=head,
                port_textures=port_face, port_normals=self.port_normals.get(),
                port_stats=self.port_stats.get(), port_mesh=port_mesh,
                outfit_source=outfit_source, jersey_number=number, jersey_route=route,
                face_route=face_route, animations=moves)

        def done(record):
            self.import_btn.state(["!disabled"])
            info = record.added.get("pg2", {})
            notes = "; ".join(info.get("notes", []))
            name = f"{record.added.get('first_name', '')} {record.added.get('last_name', '')}".strip()
            extra = []
            if info.get("kit_from"):
                extra.append(f"kit from {info['kit_from']}")
            if info.get("own_head"):
                extra.append("own head mesh")
            if info.get("own_face"):
                extra.append("own face material")
            if info.get("own_jersey"):
                extra.append(f"own #{number} jersey")
            if record.animations:
                extra.append(f"{', '.join(record.animations)} moves copied")
            self.app.set_status(f"Added {name} as {record.added.get('uid')}"
                                + (f" ({', '.join(extra)})" if extra else "") + "."
                                + (f" {notes}" if notes else ""))
            player.in_pg1 = True
            self._fill_list()
            roster_tab = getattr(self.app, "roster_tab", None)
            if roster_tab is not None and hasattr(roster_tab, "invalidate"):
                roster_tab.invalidate()
            self.app.refresh_mod_state()

        def failed(exc, *rest):
            self.import_btn.state(["!disabled"])
            self.app.report_error(exc, *rest)

        self.app.worker.submit(work, done, failed)
