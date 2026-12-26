"""Home tab - what is active, a health check, Play, and Restore everything.

Mods live in three places: the override pak (textures, audio, models, roster,
sliders, campaign), the player's own Game.ini (rules, camera) and the save
file (XP, unlocks). This page shows all three at once.

The host app supplies `worker`, `manager`, `set_status()` and `report_error()`.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

from nbapg import __version__, gamepath, plugins, updates

from ui import packs as ui_packs
from ui import progress as ui_progress
from ui import theme as ui_theme
from ui.roster import ScrollableFrame

OK_COLOUR = ui_theme.GOOD
BAD_COLOUR = ui_theme.BAD
WARN_COLOUR = ui_theme.CHANGED
QUIET_COLOUR = ui_theme.QUIET

KIND_LABELS = {
    "texture": "texture(s)", "audio": "sound(s)", "mesh": "model(s)",
    "roster": "player edit(s)", "roster_list": "roster list", "material": "material(s)",
    "sliders": "slider asset(s)", "config": "config override", "campaign": "campaign asset(s)",
}


# The editors, as the Home menu shows them: the tab's title and what it holds.
MENU = (
    ("Roster", "players, stats, moves"),
    ("Teams", "names, logos, line-ups"),
    ("Campaign", "tournaments and rewards"),
    ("Gameplay", "sliders, camera, rules"),
    ("Textures", "repaint any image"),
    ("Models", "meshes and courts"),
    ("Audio", "sounds and callouts"),
)


class HomeTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        # Everything scrolls: with the menu, the plugins and the restore points
        # the tab is taller than the app's default window.
        scroller = ScrollableFrame(self)
        scroller.pack(fill="both", expand=True)
        body = scroller.inner
        body.configure(padding=14)

        head = ttk.Frame(body)
        head.pack(fill="x")
        ttk.Label(head, text="NBA Playgrounds Mod Manager",
                  style="Title.TLabel").pack(side="left")
        ttk.Label(head, text=f"  v{__version__}", foreground=QUIET_COLOUR).pack(side="left")
        self.update_label = ttk.Label(head, text="", foreground=WARN_COLOUR, cursor="hand2")
        self.update_label.pack(side="right")
        self.update_label.bind("<Button-1>", lambda e: self._open_release())
        self.release_url = ""

        self.running = ttk.Label(body, text="", foreground=WARN_COLOUR,
                                 font=("Segoe UI", 10, "bold"))
        self.running.pack(anchor="w", pady=(8, 0))

        # A main menu, the way the game opens: one big button per editor.
        menu = ttk.Frame(body)
        menu.pack(fill="x", pady=(6, 0))
        for i, (title, blurb) in enumerate(MENU):
            tile = ttk.Button(menu, text=f"{title}\n{blurb}", style="Menu.TButton",
                              command=lambda t=title: self._open_tab(t))
            tile.grid(row=i // 4, column=i % 4, sticky="nsew", padx=3, pady=3)
        for c in range(4):
            menu.columnconfigure(c, weight=1, uniform="menu")

        self.sections: dict[str, ttk.Label] = {}
        for key, title in (("pak", "Mod pak"), ("config", "Game.ini (rules and camera)"),
                           ("save", "Save file")):
            box = ttk.LabelFrame(body, text=title, padding=8)
            box.pack(fill="x", pady=(10, 0))
            label = ttk.Label(box, text="...", wraplength=700, justify="left")
            label.pack(anchor="w")
            self.sections[key] = label
            if key == "save":
                ui_progress.buttons(box, self._export_progress, self._import_progress)
                ui_progress.CopiesPanel(box, "pg1", self.app.copies)

        # Game plugins: code that runs inside the game, through the loader.
        pbox = ttk.LabelFrame(body, text="Game plugins", padding=8)
        pbox.pack(fill="x", pady=(10, 0))
        self.plugin_state = ttk.Label(pbox, text="...", wraplength=900, justify="left")
        self.plugin_state.pack(anchor="w")
        self.plugin_rows = ttk.Frame(pbox)
        self.plugin_rows.pack(fill="x", pady=(4, 0))
        self.plugin_vars: dict[str, tk.BooleanVar] = {}
        prow = ttk.Frame(pbox)
        prow.pack(fill="x", pady=(4, 0))
        ttk.Button(prow, text="Show plugin log", command=self._plugin_log).pack(side="left")
        ttk.Label(prow, foreground=QUIET_COLOUR, wraplength=760, justify="left",
                  text="Plugins are programs that run inside the game. Turn on only "
                       "ones you trust; mod packs can ask for a plugin but never "
                       "switch one on. Changes take effect the next time the game "
                       "starts.").pack(side="left", padx=(10, 0))

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(14, 0))
        ttk.Button(buttons, text="Play", style="Accent.TButton",
                   command=self._play).pack(side="left")
        ttk.Button(buttons, text="Refresh", command=self.load).pack(side="left", padx=6)
        ttk.Button(buttons, text="Restore everything...",
                   command=self._restore_everything).pack(side="left")
        ttk.Button(buttons, text="Install mod pack...",
                   command=lambda: ui_packs.install_dialog(self.app, self._after_pack)
                   ).pack(side="left", padx=(18, 0))
        ttk.Button(buttons, text="Export mod pack...",
                   command=lambda: ui_packs.export_dialog(self.app)).pack(side="left", padx=6)
        self.classic_var = tk.BooleanVar(value=ui_theme.NAME == ui_theme.CLASSIC)
        ttk.Checkbutton(buttons, text="Classic look", variable=self.classic_var,
                        command=self._toggle_look).pack(side="right")
        self.sounds_var = tk.BooleanVar(value=self.app.sounds.on)
        ttk.Checkbutton(buttons, text="Menu sounds", variable=self.sounds_var,
                        command=lambda: self.app.sounds.set(self.sounds_var.get())
                        ).pack(side="right", padx=(0, 12))
        self._checked_update = False

        points = ttk.LabelFrame(body, text="Restore points - taken at every Save",
                                padding=8)
        points.pack(fill="both", expand=True, pady=(14, 0))
        self.tree = ttk.Treeview(points, columns=("when", "what", "changed"),
                                 show="headings", height=8, selectmode="browse")
        for col, title, width in (("when", "When", 150), ("what", "What", 190),
                                  ("changed", "Changed", 420)):
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, anchor="w", stretch=col == "changed")
        self.tree.pack(fill="both", expand=True)
        row = ttk.Frame(points)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Go back to this point...", command=self._go_back).pack(side="left")
        self.with_save = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Also put the save file back", variable=self.with_save
                        ).pack(side="left", padx=10)

    # ------------------------------------------------------------- loading

    def invalidate(self) -> None:
        pass

    def load(self) -> None:
        manager = self.app.manager
        self._show_running()
        if not self._checked_update:
            self._checked_update = True
            self.app.worker.submit(updates.check, self._show_update, lambda *a: None)
        if manager is None:
            for label in self.sections.values():
                label.configure(text="Pick the game folder first.", foreground=QUIET_COLOUR)
            return
        self._show_plugins()
        self.app.worker.submit(manager.overview, self._show, self.app.report_error)
        self.app.worker.submit(manager.describe_points, self._show_points,
                               self.app.report_error)

    def _after_pack(self) -> None:
        if hasattr(self.app, "refresh_mod_state"):
            self.app.refresh_mod_state()
        self.load()

    def _show_points(self, rows) -> None:
        self.tree.delete(*self.tree.get_children())
        for point, summary in rows:
            self.tree.insert("", "end", iid=point.id,
                             values=(point.when, point.label, summary))

    def _show_running(self) -> None:
        if gamepath.game_running():
            self.running.configure(
                text="The game is running. Changes are read when it starts - "
                     "close it before applying, then press Play.")
        else:
            self.running.configure(text="")

    def _show(self, o: dict) -> None:
        mods = o["mods"]
        if mods:
            parts = ", ".join(f"{n} {KIND_LABELS.get(k, k)}" for k, n in sorted(mods.items()))
            text = f"{sum(mods.values())} active: {parts}.\n"
        else:
            text = "No pak mods active.\n"
        text += ("OK - " if o["pak_ok"] else "Problem - ") + o["pak_note"]
        self.sections["pak"].configure(
            text=text, foreground=OK_COLOUR if o["pak_ok"] else BAD_COLOUR)

        lines = []
        if o["rules"]:
            lines.append("Rules: " + ", ".join(f"{k}={v}" for k, v in o["rules"].items()))
        if o["camera"]:
            lines.append(f"Camera: {len(o['camera'])} setting(s) changed")
        self.sections["config"].configure(
            text="\n".join(lines) or "Shipped rules and camera.", foreground="")

        s = o["save"]
        if s["error"]:
            text, colour = f"Could not read the save: {s['error']}", BAD_COLOUR
        elif not s["path"]:
            text, colour = "No save found yet - play the game once.", QUIET_COLOUR
        else:
            text = f"{s['characters']} unlocked character(s) in {s['path']}."
            colour = ""
            if s["locked"]:
                text += (f"\n{s['locked']} player(s) are not unlocked yet - "
                         "tick Unlock players on the Roster tab.")
                colour = WARN_COLOUR
        self.sections["save"].configure(text=text, foreground=colour)

    def _show_update(self, result) -> None:
        if result and result.get("newer"):
            self.release_url = result["url"]
            self.update_label.configure(
                text=f"Version {result['version']} is available - click to download")

    # ------------------------------------------------------------- actions

    def _open_release(self) -> None:
        if self.release_url:
            import webbrowser
            webbrowser.open(self.release_url)

    # ------------------------------------------------------------ plugins

    def _show_plugins(self) -> None:
        manager = self.app.manager
        for child in self.plugin_rows.winfo_children():
            child.destroy()
        self.plugin_vars.clear()
        if manager is None:
            return
        root = manager.game_root
        state = plugins.loader_state(root)
        on = set(plugins.enabled(root))
        if state == "foreign":
            text = (f"Another tool's {plugins.LOADER_NAME} is beside the game, so this "
                    "app's plugin loader cannot be installed. It has been left alone.")
        elif not plugins.loader_built():
            text = ("The plugin loader is not built in this copy of the app "
                    "(python tools/build_plugins.py).")
        elif state == "ours":
            text = f"Loader installed; {len(on)} plugin(s) on."
        else:
            text = "No plugins on. Ticking one installs the loader beside the game."
        self.plugin_state.configure(text=text)
        if state == "foreign" or not plugins.loader_built():
            return
        for plugin in plugins.available():
            var = tk.BooleanVar(value=plugin.name in on)
            self.plugin_vars[plugin.name] = var
            ttk.Checkbutton(self.plugin_rows, variable=var,
                            text=plugin.description or plugin.name,
                            command=lambda p=plugin.name: self._toggle_plugin(p)
                            ).pack(anchor="w")

    def _toggle_plugin(self, name: str) -> None:
        manager = self.app.manager
        if manager is None:
            return
        var = self.plugin_vars[name]
        if gamepath.game_running():
            var.set(not var.get())
            messagebox.showwarning("Game plugins", "Close the game first.")
            return
        if var.get() and not messagebox.askyesno(
                "Game plugins",
                f"Turn on {name}?\n\nIt is a program that runs inside the game. "
                "This app installs a small loader beside the game's exe to start it; "
                "Restore everything takes both out again."):
            var.set(False)
            return
        try:
            plugins.set_enabled(manager.game_root, name, var.get())
            if not plugins.enabled(manager.game_root):
                plugins.remove_all(manager.game_root)
        except plugins.PluginError as exc:
            var.set(not var.get())
            messagebox.showerror("Game plugins", str(exc))
        self._show_plugins()

    def _plugin_log(self) -> None:
        manager = self.app.manager
        text = plugins.last_log(manager.game_root) if manager else ""
        messagebox.showinfo("Plugin log", text or "The game has not written a plugin log yet.")

    def _open_tab(self, title: str) -> None:
        notebook = self.app.notebook
        for tab in notebook.tabs():
            if notebook.tab(tab, "text").strip() == title:
                notebook.select(tab)
                self.app.sounds.play("choose")
                return

    def _toggle_look(self) -> None:
        ui_theme.choose(ui_theme.CLASSIC if self.classic_var.get() else ui_theme.COURT)
        messagebox.showinfo("Look", "The new look takes effect the next time the app starts.")

    def _play(self) -> None:
        if gamepath.game_running():
            messagebox.showinfo("Play", "The game is already running.")
            return
        try:
            gamepath.launch_game()
            self.app.set_status("Starting NBA Playgrounds through Steam...")
        except OSError as exc:
            messagebox.showerror("Play", f"Could not start the game through Steam:\n{exc}")

    def _restore_everything(self) -> None:
        manager = self.app.manager
        if manager is None:
            return
        if gamepath.game_running():
            messagebox.showwarning("Restore everything", "Close the game first.")
            return
        if not messagebox.askyesno(
                "Restore everything",
                "Put back the game's own textures, audio, models, player edits, "
                "sliders, campaign, rules and camera, and take out any game plugins?\n\n"
                "Added players and their own art are kept; remove them on the "
                "Roster tab. "
                "Your save file is not touched."):
            return

        def done(result):
            self.app.set_status(f"Restored {result['mods']} pak mod(s), kept "
                                f"{result['kept']} for added players"
                                + (", rules" if result["rules"] else "")
                                + (", camera" if result["camera"] else "")
                                + (", game plugins" if result.get("plugins") else "") + ".")
            if hasattr(self.app, "refresh_all"):
                self.app.refresh_all()
            self.load()

        self.app.worker.submit(manager.restore_everything, done, self.app.report_error)

    def _export_progress(self) -> None:
        ui_progress.export_dialog(self.app.manager, "pg1", self.app.worker,
                                  self.app.set_status, self.app.report_error)

    def _import_progress(self) -> None:
        manager = self.app.manager
        if manager is None:
            return
        if gamepath.game_running():
            messagebox.showwarning("Import progress", "Close the game first.")
            return
        root = manager.game_root

        def done(pack):
            self.app.set_status(f"Progress from {pack.when} is in place. Reloading...")
            self.app._open_game(root)

        ui_progress.import_dialog(manager, "pg1", self.app.worker, done, self.app.report_error)

    def _go_back(self) -> None:
        manager = self.app.manager
        sel = self.tree.selection()
        if manager is None or not sel:
            return
        if gamepath.game_running():
            messagebox.showwarning("Restore points", "Close the game first.")
            return
        when = self.tree.set(sel[0], "when")
        save = self.with_save.get()
        gap = "\n\n"
        warning = (gap + "The save file goes back too: progress since then is lost."
                   if save else gap + "Your save file is kept as it is.")
        if not messagebox.askyesno("Restore points",
                                   f"Put mods, rules and camera back as they were at "
                                   f"{when}?{gap}The current state is saved as a point "
                                   f"first, so this can be undone.{warning}"):
            return
        root = manager.game_root

        def done(point):
            self.app.set_status(f"Back to {point.when}. Reloading...")
            self.app._open_game(root)

        self.app.worker.submit(lambda: manager.go_back_to(sel[0], save), done,
                               self.app.report_error)
