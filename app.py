"""NBA Playgrounds Mod Manager - desktop UI.

Run:  python app.py
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import traceback
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from PIL import Image, ImageTk
    import numpy  # noqa: F401  (imported for the dependency check only)
    import texture2ddecoder  # noqa: F401
except ImportError as _exc:  # pragma: no cover - startup guard
    tk.Tk().withdraw()
    messagebox.showerror(
        "NBA Playgrounds Mod Manager",
        f"A required package is missing:\n\n    {_exc.name}\n\n"
        "Install the dependencies with:\n\n"
        "    python -m pip install -r requirements.txt\n\n"
        'or just double-click "Run Mod Manager.bat".')
    raise SystemExit(1)

from nbapg import APP_NAME, __version__, catalog, gamepath, modmanager, pg2, pg2manager
from ui.courtmaker import CourtsTab
from ui.courts import CourtFilter
from ui import progress as ui_progress
from ui import theme as ui_theme
from ui.sounds import MenuSounds
from ui.audio import AudioTab
from ui.campaign import CampaignTab
from ui.camera import CameraPage
from ui.rules import RulesPage
from ui.tips import TipsPage
from ui.physics import PhysicsPage
from ui.modes import ModesPage
from ui.home import HomeTab
from ui.teams import TeamsTab
from ui.models import ModelsTab
from ui.importer import ImportTab, ToPG1
from ui.jersey import JerseyTab
from ui.pg2 import PG2Tab
from ui.pg2game import PG2View
from ui.roster import RosterTab
from ui.sliders import SlidersTab

CHECK = "✓"
PREVIEW_MIN = 360


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


class Worker:
    """Single background thread.

    All pak access is funnelled through here: it keeps the UI responsive and
    guarantees the archive's file handles are only touched by one thread.

    Tk is not thread-safe, so the worker never touches widgets and never calls
    `after()` itself. Completions and progress updates go onto a queue that the
    UI thread drains on its own timer.
    """

    POLL_MS = 30

    def __init__(self, root: tk.Misc):
        self.root = root
        self.jobs: queue.Queue = queue.Queue()
        self.results: queue.Queue = queue.Queue()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.root.after(self.POLL_MS, self._drain)

    def _run(self) -> None:
        while True:
            job = self.jobs.get()
            if job is None:
                return
            fn, on_done, on_error = job
            try:
                result = fn()
            except Exception as exc:
                if on_error:
                    self.results.put((on_error, (exc, traceback.format_exc())))
            else:
                if on_done:
                    self.results.put((on_done, (result,)))

    def _drain(self) -> None:
        while True:
            try:
                fn, args = self.results.get_nowait()
            except queue.Empty:
                break
            try:
                fn(*args)
            except Exception:
                traceback.print_exc()
        self.root.after(self.POLL_MS, self._drain)

    def submit(self, fn, on_done=None, on_error=None) -> None:
        self.jobs.put((fn, on_done, on_error))

    def post(self, fn, *args) -> None:
        """Schedule `fn(*args)` on the UI thread; safe to call from the worker."""
        self.results.put((fn, args))

    @property
    def busy(self) -> bool:
        return not self.jobs.empty()


class App(tk.Tk):
    COLUMNS = (
        ("mod", "Mod", 48, "center"),
        ("name", "Name", 300, "w"),
        ("category", "Category", 130, "w"),
        ("format", "Format", 110, "w"),
        ("dimensions", "Size", 90, "w"),
        ("bytes", "Asset", 80, "e"),
    )

    def __init__(self):
        super().__init__()
        self.title(f"{APP_NAME} {__version__}")
        self.geometry("1180x740")
        self.minsize(940, 560)

        self.manager: modmanager.ModManager | None = None
        self.entries: list[catalog.TextureEntry] = []
        self.view: list[catalog.TextureEntry] = []
        self.sort_column = "name"
        self.sort_reverse = False
        self.preview_token = 0
        self._preview_ref: ImageTk.PhotoImage | None = None
        self._current: catalog.TextureEntry | None = None

        ui_theme.apply(self)
        ui_theme.set_icon(self)
        # A splash while the window is built; the main window shows once it is.
        self.withdraw()
        splash = ui_theme.Splash(self, APP_NAME, __version__)

        self.worker = Worker(self)
        self.sounds = MenuSounds(self)
        self.copies = ui_progress.Copies(self)
        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(100, self._startup)
        self.after(5000, self.copies.start)
        self.after(700, lambda: (splash.close(), self.deiconify()))

    # ------------------------------------------------------------------ UI

    def _build_ui(self) -> None:
        root = ttk.Frame(self, padding=8)
        root.pack(fill="both", expand=True)

        # --- which game: each has its own tabs, mods, undo list and profiles
        self.game = tk.StringVar(value="pg1")
        switch = ttk.Frame(root)
        switch.pack(fill="x", pady=(0, 6))
        ttk.Label(switch, text="Game:", font=("Segoe UI", 10, "bold")).pack(side="left")
        for value, text in (("pg1", "NBA Playgrounds"), ("pg2", "NBA 2K Playgrounds 2")):
            ttk.Radiobutton(switch, text=text, value=value, variable=self.game,
                            command=self._switch_game).pack(side="left", padx=(10, 0))

        # --- game path bar
        bar = ttk.LabelFrame(root, text="Game folder", padding=6)
        bar.pack(fill="x")
        self.path_var = tk.StringVar(value="Detecting...")
        ttk.Label(bar, textvariable=self.path_var).pack(side="left", padx=(2, 8))
        self.rescan_btn = ttk.Button(bar, text="Re-scan textures", command=self._rescan)
        self.rescan_btn.pack(side="right")
        ttk.Button(bar, text="Auto-detect", command=self._autodetect).pack(side="right", padx=4)
        ttk.Button(bar, text="Choose folder...", command=self._choose_folder).pack(side="right")

        # One Save for everything: edits on every tab are staged, and only
        # this bar (or Ctrl+S) writes them to the game.
        savebar = ttk.Frame(root)
        savebar.pack(fill="x", pady=(6, 0))
        self.save_btn = ttk.Button(savebar, text="Save (Ctrl+S)", command=self.save_all)
        self.save_btn.pack(side="left")
        self.undo_btn = ttk.Button(savebar, text="Undo", command=self.undo)
        self.undo_btn.pack(side="left", padx=(6, 0))
        self.redo_btn = ttk.Button(savebar, text="Redo", command=self.redo)
        self.redo_btn.pack(side="left", padx=(4, 0))
        self.discard_btn = ttk.Button(savebar, text="Discard changes...",
                                      command=self.discard_all)
        self.discard_btn.pack(side="left", padx=(6, 0))
        self.unsaved_var = tk.StringVar(value="")
        self.unsaved_label = ttk.Label(savebar, textvariable=self.unsaved_var,
                                       foreground=ui_theme.CHANGED)
        self.unsaved_label.pack(side="left", padx=10)

        # Profiles: named setups, switched from here.
        ttk.Button(savebar, text="Profile...", command=self._profile_menu).pack(side="right")
        self.profile_var = tk.StringVar(value="")
        self.profile_box = ttk.Combobox(savebar, textvariable=self.profile_var,
                                        state="readonly", width=24)
        self.profile_box.pack(side="right", padx=4)
        self.profile_box.bind("<<ComboboxSelected>>", lambda e: self._switch_profile())
        ttk.Label(savebar, text="Profile:").pack(side="right")
        self._busy_history = False
        self.bind_all("<Control-s>", lambda e: self.save_all())
        self.bind_all("<Control-z>", self._key_undo)
        self.bind_all("<Control-y>", self._key_redo)
        self.bind_all("<Control-Z>", self._key_redo)          # Ctrl+Shift+Z
        self.after(500, self._refresh_savebar)

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, pady=(8, 0))

        self.home_tab = HomeTab(self.notebook, self)
        self.notebook.add(self.home_tab, text="  Home  ")

        body = ttk.Frame(self.notebook, padding=8)
        self.notebook.add(body, text="  Textures  ")

        self.audio_tab = AudioTab(self.notebook, self)
        self.notebook.add(self.audio_tab, text="  Audio  ")

        self.models_tab = ModelsTab(self.notebook, self)
        self.notebook.add(self.models_tab, text="  Models  ")

        self.roster_tab = RosterTab(self.notebook, self)
        self.notebook.add(self.roster_tab, text="  Roster  ")
        self.teams_tab = TeamsTab(self.notebook, self)
        self.notebook.add(self.teams_tab, text="  Teams  ")

        # Gameplay holds two pages: the sliders, and the match camera. The
        # camera is not a slider set - it is INI keys in the player's own
        # config - so it gets its own page rather than a category that would
        # have to disable half the buttons around it.
        self.gameplay = ttk.Notebook(self.notebook)
        self.sliders_tab = SlidersTab(self.gameplay, self)
        self.gameplay.add(self.sliders_tab, text="  Sliders  ")
        self.camera_page = CameraPage(self.gameplay, self)
        self.gameplay.add(self.camera_page, text="  Camera  ")
        self.rules_page = RulesPage(self.gameplay, self)
        self.gameplay.add(self.rules_page, text="  Rules  ")
        self.modes_page = ModesPage(self.gameplay, self)
        self.gameplay.add(self.modes_page, text="  Modes  ")
        self.physics_page = PhysicsPage(self.gameplay, self)
        self.gameplay.add(self.physics_page, text="  Physics  ")
        self.tips_page = TipsPage(self.gameplay, self)
        self.gameplay.add(self.tips_page, text="  Loading tips  ")
        self.notebook.add(self.gameplay, text="  Gameplay  ")

        self.campaign_tab = CampaignTab(self.notebook, self)
        self.notebook.add(self.campaign_tab, text="  Campaign  ")

        self.import_tab = ImportTab(self.notebook, ToPG1(self))
        self.notebook.add(self.import_tab, text="  Import from PG2  ")
        self.jersey_tab = JerseyTab(self.notebook, self)
        self.notebook.add(self.jersey_tab, text="  Jersey creator  ")
        self.courts_tab = CourtsTab(self.notebook, self, 1, self.refresh_mod_state)
        self.notebook.add(self.courts_tab, text="  Courts  ")

        from nbapg import features
        self.pg2_tab = None
        if features.PG2_IMPORT:
            self.pg2_tab = PG2Tab(self.notebook, self)
            self.notebook.add(self.pg2_tab, text="  PG2 Import  ")
        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        # --- left: filters + table
        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)

        filters = ttk.Frame(left)
        filters.pack(fill="x", pady=(0, 6))
        ttk.Label(filters, text="Search").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        search = ttk.Entry(filters, textvariable=self.search_var, width=26)
        search.pack(side="left", padx=(4, 10))
        search.bind("<Escape>", lambda e: self.search_var.set(""))

        ttk.Label(filters, text="Category").pack(side="left")
        self.category_var = tk.StringVar(value="All")
        self.category_box = ttk.Combobox(filters, textvariable=self.category_var,
                                         state="readonly", width=16, values=["All"])
        self.category_box.pack(side="left", padx=(4, 10))
        self.category_box.bind("<<ComboboxSelected>>", lambda e: self._apply_filter())

        ttk.Label(filters, text="Format").pack(side="left")
        self.format_var = tk.StringVar(value="All")
        self.format_box = ttk.Combobox(filters, textvariable=self.format_var,
                                       state="readonly", width=14, values=["All"])
        self.format_box.pack(side="left", padx=(4, 10))
        self.format_box.bind("<<ComboboxSelected>>", lambda e: self._apply_filter())

        self.court_filter = CourtFilter(filters, self, self._apply_filter)

        self.modded_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(filters, text="Modded only", variable=self.modded_only,
                        command=self._apply_filter).pack(side="left")

        table = ttk.Frame(left)
        table.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(table, columns=[c[0] for c in self.COLUMNS],
                                 show="headings", selectmode="extended")
        for key, heading, width, anchor in self.COLUMNS:
            self.tree.heading(key, text=heading, command=lambda k=key: self._sort_by(k))
            self.tree.column(key, width=width, anchor=anchor,
                             stretch=(key == "name"))
        vsb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.tag_configure("modded", foreground=ui_theme.GOOD)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        # Select every row shown - a whole court, say - for Export selected.
        self.tree.bind("<Control-a>", lambda e: (
            self.tree.selection_set(self.tree.get_children()), "break")[1])

        # --- right: preview + actions
        right = ttk.Frame(body, width=410)
        right.pack(side="right", fill="y", padx=(10, 0))
        right.pack_propagate(False)

        # Pack the fixed-height panels first so the preview only takes what is
        # left over - otherwise it expands and clips the buttons underneath.
        actions = ttk.Frame(right)
        actions.pack(side="bottom", fill="x", pady=(8, 0))

        details = ttk.LabelFrame(right, text="Details", padding=6)
        details.pack(side="bottom", fill="x", pady=(8, 0))
        self.details_var = tk.StringVar(value="Select a texture.")
        ttk.Label(details, textvariable=self.details_var, justify="left",
                  anchor="w", wraplength=376).pack(fill="x")

        preview_box = ttk.LabelFrame(right, text="Preview", padding=6)
        preview_box.pack(side="top", fill="both", expand=True)
        self.canvas = tk.Canvas(preview_box, background=ui_theme.PREVIEW,
                                width=PREVIEW_MIN, height=240, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda e: self._render_preview())
        self.btn_export = ttk.Button(actions, text="Export PNG...", command=self._export)
        self.btn_export.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self.btn_export_many = ttk.Button(actions, text="Export selected...",
                                          command=self._export_many)
        self.btn_export_many.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self.btn_import = ttk.Button(actions, text="Import PNG...", command=self._import)
        self.btn_import.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        self.btn_import_folder = ttk.Button(actions, text="Import folder...",
                                            command=self._import_folder)
        self.btn_import_folder.grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        self.btn_restore = ttk.Button(actions, text="Restore original", command=self._restore)
        self.btn_restore.grid(row=2, column=0, sticky="ew", padx=2, pady=2)
        self.btn_restore_all = ttk.Button(actions, text="Restore all", command=self._restore_all)
        self.btn_restore_all.grid(row=2, column=1, sticky="ew", padx=2, pady=2)
        self.btn_folder = ttk.Button(actions, text="Open mods folder", command=self._open_mods)
        self.btn_folder.grid(row=3, column=0, columnspan=2, sticky="ew", padx=2, pady=2)
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        # --- status bar
        status = self.status_bar = ttk.Frame(root)
        status.pack(fill="x", pady=(8, 0))
        self.status_var = tk.StringVar(value="Starting...")
        ttk.Label(status, textvariable=self.status_var, anchor="w").pack(side="left")
        self.progress = ttk.Progressbar(status, mode="determinate", length=220)
        self.progress.pack(side="right")

        # Built last: it shares the worker, the status bar and the progress bar.
        self.pg2_view = PG2View(root, self)

        self.bind("<Control-f>", lambda e: search.focus_set())
        self._set_actions_enabled(False)

    def _set_actions_enabled(self, enabled: bool) -> None:
        state = "normal" if enabled else "disabled"
        for btn in (self.btn_export, self.btn_export_many, self.btn_import,
                    self.btn_import_folder, self.btn_restore, self.btn_restore_all,
                    self.btn_folder):
            btn.configure(state=state)

    def _status(self, text: str) -> None:
        self.status_var.set(text)

    def _error(self, exc: Exception, detail: str = "") -> None:
        self._status("Error.")
        self.progress.configure(value=0)
        messagebox.showerror(APP_NAME, str(exc) or detail.splitlines()[-1])

    # --- interface used by the tab modules
    set_status = _status
    report_error = _error

    # ------------------------------------------------------- the two games

    @property
    def on_pg2(self) -> bool:
        return self.game.get() == "pg2"

    def active_manager(self):
        """The manager of the game on screen: what Save, Undo and Profiles act on."""
        return self.pg2_view.manager if self.on_pg2 else self.manager

    def _game_running(self) -> bool:
        return pg2manager.game_running() if self.on_pg2 else gamepath.game_running()

    def _reload_game(self, root) -> None:
        if self.on_pg2:
            self.pg2_view.reload()
            self._refresh_profiles()
        else:
            self._open_game(root)

    def _switch_game(self) -> None:
        if self._busy_history:          # a Save or Undo is still running: stay put
            self.game.set("pg1" if self.on_pg2 else "pg2")
            return
        self.audio_tab._stop()
        self.pg2_view.audio._stop()
        if self.on_pg2:
            self.notebook.pack_forget()
            self.pg2_view.pack(fill="both", expand=True, pady=(8, 0), before=self.status_bar)
            self.rescan_btn.state(["disabled"])
            if self.pg2_view.manager is None:
                self.path_var.set("Detecting...")
                self.pg2_view.open()
            else:
                self.pg2_opened()
                self.pg2_view.load()
        else:
            self.pg2_view.pack_forget()
            self.notebook.pack(fill="both", expand=True, pady=(8, 0), before=self.status_bar)
            self.rescan_btn.state(["!disabled"])
            self.path_var.set(str(self.manager.game_root) if self.manager else "Not found")
            self._on_tab_changed()
        self._refresh_profiles()

    def pg2_opened(self) -> None:
        if self.on_pg2:
            self.path_var.set(str(self.pg2_view.manager.game_root))
            self._refresh_profiles()

    def pg2_not_found(self) -> None:
        if self.on_pg2:
            self.path_var.set("Not found")
            self._status("NBA 2K Playgrounds 2 was not found. Use Choose folder.")

    def _on_tab_changed(self, _event=None) -> None:
        tab = self.notebook.tab(self.notebook.select(), "text").strip()
        self.sounds.play("move")
        if tab == "Home":
            self.home_tab.load()
        if self.manager is None:
            return
        if tab == "Roster":
            self.roster_tab.load()
        elif tab == "Teams":
            self.teams_tab.load()
        elif tab == "Gameplay":
            self.audio_tab._stop()
            self.sliders_tab.load()
            self.camera_page.load()
            self.rules_page.load()
            self.tips_page.load()
            self.physics_page.load()
        elif tab == "Campaign":
            self.audio_tab._stop()
            self.campaign_tab.load()
        elif tab == "Import from PG2":
            self.audio_tab._stop()
            self.import_tab.load()
        elif tab == "Jersey creator":
            self.audio_tab._stop()
            self.jersey_tab.load()
        elif tab == "Courts":
            self.audio_tab._stop()
            self.courts_tab.load()
        elif tab == "PG2 Import" and self.pg2_tab is not None:
            self.audio_tab._stop()
            self.pg2_tab.load()
        elif tab == "Audio":
            self.audio_tab.load()
        elif tab == "Models":
            self.audio_tab._stop()
            self.models_tab.load()
        else:
            self.audio_tab._stop()

    def refresh_mod_state(self) -> None:
        """Re-sync the texture table's Mod column after mods change elsewhere.

        Repopulating rewrites the status bar, so the caller's message is put
        back - otherwise a roster action ends up reporting a texture count.
        """
        if self.manager is None:
            return
        self.import_tab.invalidate()
        self.jersey_tab.invalidate()
        # Adding or removing a player changes who the campaign can field, so
        # its roster is re-read the next time that tab is opened.
        if self.notebook.tab(self.notebook.select(), "text").strip() != "Campaign":
            self.campaign_tab.invalidate()
            self.camera_page.invalidate()
            self.rules_page.invalidate()
            self.tips_page.invalidate()
            self.physics_page.invalidate()
        keep = self.status_var.get()
        if self.modded_only.get():
            self._apply_filter()
        else:
            self._populate()
        self.status_var.set(keep)

    # ------------------------------------------------------------- startup

    def _startup(self) -> None:
        self._status("Looking for NBA Playgrounds...")
        self.worker.submit(gamepath.resolve_game_root, self._on_root_found, self._error)

    def _on_root_found(self, root: Path | None) -> None:
        if root is None:
            self.path_var.set("Not found")
            self._status("Game folder not found.")
            messagebox.showinfo(
                APP_NAME,
                "NBA Playgrounds could not be found automatically.\n\n"
                "Choose the folder that contains NBAPlaygrounds.exe.")
            self._choose_folder()
            return
        self._open_game(root)

    def _open_game(self, root: Path) -> None:
        self.path_var.set(str(root))
        self._status("Opening game archives...")

        def work():
            manager = modmanager.ModManager(root, staging=True)
            gamepath.remember_game_root(root)
            return manager

        def done(manager: modmanager.ModManager):
            if self.manager is not None:
                self.manager.close()
            self.manager = manager
            self.roster_tab.invalidate()
            self.teams_tab.invalidate()
            self.audio_tab.invalidate()
            self.models_tab.invalidate()
            self.sliders_tab.invalidate()
            self.campaign_tab.invalidate()
            self.import_tab.invalidate()
            self.jersey_tab.invalidate()
            self.courts_tab.invalidate()
            self._report_startup_repairs(manager)
            self._load_index()
            if self.notebook.tab(self.notebook.select(), "text").strip() == "Home":
                self.home_tab.load()
            elif self.notebook.select() == str(self.jersey_tab):
                self.jersey_tab.load()      # after an Undo its list has changed
            self._refresh_profiles()
            self.copies.check()

        self.worker.submit(work, done, self._error)

    def _report_startup_repairs(self, manager: modmanager.ModManager) -> None:
        """Tell the user when mods had to be recovered or the pak rebuilt.

        Silently repairing would leave them wondering why the game's behaviour
        changed between runs, so anything that was put back gets said out loud.
        """
        if not manager.startup_notes:
            return
        lines = list(manager.startup_notes)
        if manager.recovered:
            shown = "\n".join(
                f"  • {a.rsplit('/', 1)[-1].removesuffix('.uasset')}"
                for a in manager.recovered[:12])
            lines.append("Restored:\n" + shown)
        messagebox.showinfo(f"{APP_NAME} - mods restored", "\n\n".join(lines))

    def _choose_folder(self) -> None:
        if self.on_pg2:
            chosen = filedialog.askdirectory(title="Select the NBA 2K Playgrounds 2 folder")
            if chosen and pg2.normalise_pg2_root(chosen) is None:
                messagebox.showerror(APP_NAME, "That folder does not look like an NBA 2K "
                                               "Playgrounds 2 install.")
            elif chosen:
                self.pg2_view.open(chosen)
            return
        chosen = filedialog.askdirectory(title="Select the NBA Playgrounds folder")
        if not chosen:
            return
        resolved = gamepath.normalise_game_root(chosen)
        if resolved is None:
            messagebox.showerror(
                APP_NAME,
                "That folder does not look like an NBA Playgrounds install.\n\n"
                "Pick the folder containing NBAPlaygrounds.exe, or its "
                "NBAPlaygrounds\\Content\\Paks folder.")
            return
        self._open_game(resolved)

    def _autodetect(self) -> None:
        self._status("Detecting...")
        if self.on_pg2:
            self.worker.submit(pg2.detect_pg2_root, lambda found: self.pg2_view.open(found)
                               if found else self.pg2_not_found(), self._error)
            return
        self.worker.submit(gamepath.detect_game_root, self._on_root_found, self._error)

    # --------------------------------------------------------------- index

    def _load_index(self, force: bool = False) -> None:
        if self.manager is None:
            return
        manager = self.manager
        self._set_actions_enabled(False)
        self._status("Indexing textures...")
        self.progress.configure(value=0, maximum=100)

        def progress(done: int, total: int, found: int):
            self.worker.post(self._index_progress, done, total, found)

        def work():
            return manager.textures(progress=progress, force=force)

        def done(entries: list[catalog.TextureEntry]):
            self.entries = entries
            self.progress.configure(value=0)
            categories = ["All"] + sorted({e.category for e in entries})
            formats = ["All"] + sorted({e.pixel_format for e in entries})
            self.category_box.configure(values=categories)
            self.format_box.configure(values=formats)
            if self.category_var.get() not in categories:
                self.category_var.set("All")
            if self.format_var.get() not in formats:
                self.format_var.set("All")
            self._set_actions_enabled(True)
            self._apply_filter()
            good, msg = manager.verify_mod_pak()
            if not good:
                self._status(f"{len(entries)} textures. Warning: {msg}")
            else:
                self._status(f"{len(entries)} textures indexed. {msg}")

        self.worker.submit(work, done, self._error)

    def _batch_progress(self, verb: str, done: int, total: int) -> None:
        self.progress.configure(value=done * 100 / max(total, 1))
        self._status(f"{verb} {done}/{total}...")

    def _index_progress(self, done: int, total: int, found: int) -> None:
        self.progress.configure(value=done * 100 / max(total, 1))
        self._status(f"Indexing textures... {done}/{total} ({found} found)")

    def _rescan(self) -> None:
        if self.manager is None:
            return
        self._load_index(force=True)

    # -------------------------------------------------------------- filter

    def _apply_filter(self) -> None:
        term = self.search_var.get().strip().lower()
        category = self.category_var.get()
        pixel_format = self.format_var.get()
        modded_only = self.modded_only.get()
        is_modded = self.manager.is_modded if self.manager else (lambda a: False)

        rows = []
        for entry in self.entries:
            if category != "All" and entry.category != category:
                continue
            if pixel_format != "All" and entry.pixel_format != pixel_format:
                continue
            if term and term not in entry.name.lower() and term not in entry.asset.lower():
                continue
            if modded_only and not is_modded(entry.asset):
                continue
            if not self.court_filter.allows(entry.asset):
                continue
            rows.append(entry)

        self.view = rows
        self._sort_view()
        self._populate()

    def _sort_by(self, column: str) -> None:
        if self.sort_column == column:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_column = column
            self.sort_reverse = False
        self._sort_view()
        self._populate()

    def _sort_view(self) -> None:
        is_modded = self.manager.is_modded if self.manager else (lambda a: False)
        keys = {
            "mod": lambda e: (not is_modded(e.asset), e.name.lower()),
            "name": lambda e: e.name.lower(),
            "category": lambda e: (e.category.lower(), e.name.lower()),
            "format": lambda e: (e.pixel_format, e.name.lower()),
            "dimensions": lambda e: (e.width * e.height, e.name.lower()),
            "bytes": lambda e: (e.size, e.name.lower()),
        }
        self.view.sort(key=keys[self.sort_column], reverse=self.sort_reverse)
        for key, heading, _, _ in self.COLUMNS:
            arrow = ""
            if key == self.sort_column:
                arrow = "  v" if self.sort_reverse else "  ^"
            self.tree.heading(key, text=heading + arrow)

    def _populate(self) -> None:
        selected = {self.tree.item(i, "values")[1] for i in self.tree.selection()} \
            if self.tree.selection() else set()
        self.tree.delete(*self.tree.get_children())
        is_modded = self.manager.is_modded if self.manager else (lambda a: False)

        for index, entry in enumerate(self.view):
            modded = is_modded(entry.asset)
            self.tree.insert(
                "", "end", iid=str(index),
                values=(CHECK if modded else "", entry.name, entry.category,
                        entry.pixel_format, entry.dimensions, human_size(entry.size)),
                tags=("modded",) if modded else ())

        modded_count = self.manager.texture_mod_count if self.manager else 0
        suffix = f" | {modded_count} texture mod(s) active" if modded_count else ""
        self._status(f"Showing {len(self.view)} of {len(self.entries)} textures{suffix}")

        if selected:
            for index, entry in enumerate(self.view):
                if entry.name in selected:
                    self.tree.selection_set(str(index))
                    self.tree.see(str(index))
                    break

    def _refresh_row(self, entry: catalog.TextureEntry) -> None:
        """Update one row's Mod column without rebuilding the whole table."""
        if self.manager is None:
            return
        modded = self.manager.is_modded(entry.asset)
        for index, candidate in enumerate(self.view):
            if candidate.asset == entry.asset:
                iid = str(index)
                if self.tree.exists(iid):
                    values = list(self.tree.item(iid, "values"))
                    values[0] = CHECK if modded else ""
                    self.tree.item(iid, values=values, tags=("modded",) if modded else ())
                break

    # ------------------------------------------------------------- preview

    def _selected_entries(self) -> list[catalog.TextureEntry]:
        out = []
        for iid in self.tree.selection():
            try:
                out.append(self.view[int(iid)])
            except (ValueError, IndexError):
                continue
        return out

    def _on_select(self, _event=None) -> None:
        entries = self._selected_entries()
        if not entries:
            return
        entry = entries[0]
        self._current = entry
        self.preview_token += 1
        token = self.preview_token
        manager = self.manager
        if manager is None:
            return

        modded = manager.is_modded(entry.asset)
        record = manager.mod_record(entry.asset)
        folder = entry.folder.removeprefix("NBAPlaygrounds/Content/")
        lines = [
            entry.name,
            f"{entry.category}  |  {entry.pixel_format}  |  {entry.dimensions}",
            f"Folder: {folder}",
            f"Asset size: {human_size(entry.size)}",
            f"Import images at {entry.dimensions} (others are resized).",
        ]
        if len(entries) > 1:
            lines.append(f"{len(entries)} textures selected.")
        lines.append(f"MODDED - applied {record.applied_text}" if modded and record
                     else "Original texture.")
        self.details_var.set("\n".join(lines))
        self.btn_restore.configure(state="normal" if modded else "disabled")

        self.canvas.delete("all")
        self.canvas.create_text(self.canvas.winfo_width() // 2,
                                self.canvas.winfo_height() // 2,
                                text="Loading...", fill="#bbb")

        def work():
            return manager.load_image(entry.asset)

        def done(image: Image.Image):
            if token != self.preview_token:
                return
            self._preview_image = image
            self._render_preview()

        def failed(exc: Exception, detail: str):
            if token != self.preview_token:
                return
            self._preview_image = None
            self.canvas.delete("all")
            self.canvas.create_text(self.canvas.winfo_width() // 2,
                                    self.canvas.winfo_height() // 2,
                                    text=f"Cannot preview:\n{exc}", fill="#e77",
                                    justify="center", width=self.canvas.winfo_width() - 20)

        self.worker.submit(work, done, failed)

    def _render_preview(self) -> None:
        image = getattr(self, "_preview_image", None)
        if image is None:
            return
        width = max(self.canvas.winfo_width(), 32)
        height = max(self.canvas.winfo_height(), 32)
        scale = min(width / image.width, height / image.height)
        size = (max(int(image.width * scale), 1), max(int(image.height * scale), 1))
        shown = image.resize(size, Image.LANCZOS)

        # Composite over a checkerboard so alpha is visible rather than black.
        board = Image.new("RGBA", size, (90, 90, 90, 255))
        light = Image.new("RGBA", (16, 16), (125, 125, 125, 255))
        for y in range(0, size[1], 16):
            for x in range(0, size[0], 16):
                if (x // 16 + y // 16) % 2 == 0:
                    board.paste(light, (x, y))
        flat = Image.alpha_composite(board, shown)

        self._preview_ref = ImageTk.PhotoImage(flat)
        self.canvas.delete("all")
        self.canvas.create_image(width // 2, height // 2, image=self._preview_ref)

    # ------------------------------------------------------------- actions

    def _export(self) -> None:
        entries = self._selected_entries()
        if not entries or self.manager is None:
            messagebox.showinfo(APP_NAME, "Select a texture first.")
            return
        if len(entries) > 1:
            self._export_many()
            return
        entry = entries[0]
        dst = filedialog.asksaveasfilename(
            title="Export texture as PNG", defaultextension=".png",
            initialfile=f"{entry.name}.png", filetypes=[("PNG image", "*.png")])
        if not dst:
            return
        manager = self.manager
        self._status(f"Exporting {entry.name}...")
        self.worker.submit(
            lambda: manager.export_png(entry.asset, dst),
            lambda path: self._status(f"Exported to {path}"),
            self._error)

    def _export_many(self) -> None:
        entries = self._selected_entries()
        if not entries or self.manager is None:
            messagebox.showinfo(APP_NAME, "Select one or more textures first.")
            return
        dst_dir = filedialog.askdirectory(title=f"Export {len(entries)} textures to folder")
        if not dst_dir:
            return
        manager = self.manager
        assets = [e.asset for e in entries]
        self.progress.configure(value=0, maximum=100)

        def progress(done: int, total: int, asset: str):
            self.worker.post(self._batch_progress, "Exporting", done, total)

        def work():
            return manager.export_many(assets, dst_dir, progress)

        def done(result):
            written, errors = result
            self.progress.configure(value=0)
            self._status(f"Exported {written} texture(s) to {dst_dir}")
            if errors:
                messagebox.showwarning(
                    APP_NAME,
                    f"{written} exported, {len(errors)} failed.\n\n" +
                    "\n".join(f"{a.rsplit('/', 1)[-1]}: {m}" for a, m in errors[:8]))

        self.worker.submit(work, done, self._error)

    def _import(self) -> None:
        entries = self._selected_entries()
        if not entries or self.manager is None:
            messagebox.showinfo(APP_NAME, "Select a texture first.")
            return
        entry = entries[0]
        src = filedialog.askopenfilename(
            title=f"Choose an image for {entry.name}",
            filetypes=[("Images", "*.png *.tga *.bmp *.jpg *.jpeg *.dds *.tif *.tiff"),
                       ("All files", "*.*")])
        if not src:
            return
        manager = self.manager
        self._status(f"Importing into {entry.name}...")

        def work():
            return manager.import_image(entry.asset, src)

        def done(_record):
            self._refresh_row(entry)
            self._on_select()
            self._status(f"{entry.name} modded. {manager.mod_count} mod(s) active.")

        self.worker.submit(work, done, self._error)

    def _import_folder(self) -> None:
        if self.manager is None:
            return
        src_dir = filedialog.askdirectory(
            title="Choose a folder of PNGs named after the textures")
        if not src_dir:
            return

        by_name: dict[str, catalog.TextureEntry] = {}
        for entry in self.entries:
            by_name.setdefault(entry.name.lower(), entry)

        pairs: list[tuple[str, str]] = []
        unmatched: list[str] = []
        for filename in sorted(os.listdir(src_dir)):
            stem, ext = os.path.splitext(filename)
            if ext.lower() not in (".png", ".tga", ".bmp", ".jpg", ".jpeg", ".dds", ".tif", ".tiff"):
                continue
            entry = by_name.get(stem.lower())
            if entry is None:
                unmatched.append(filename)
            else:
                pairs.append((entry.asset, os.path.join(src_dir, filename)))

        if not pairs:
            messagebox.showinfo(
                APP_NAME,
                "No image in that folder matches a texture name.\n\n"
                "Name each file after the texture, e.g. Cards_102_Kyrie_Irving.png")
            return
        note = f"\n\n{len(unmatched)} file(s) had no matching texture." if unmatched else ""
        if not messagebox.askyesno(APP_NAME, f"Import {len(pairs)} texture(s)?{note}"):
            return

        manager = self.manager
        self.progress.configure(value=0, maximum=100)

        def progress(done: int, total: int, asset: str):
            self.worker.post(self._batch_progress, "Importing", done, total)

        def work():
            return manager.import_many(pairs, progress)

        def done(result):
            applied, errors = result
            self.progress.configure(value=0)
            self._apply_filter()
            self._status(f"Imported {applied} texture(s). {manager.mod_count} mod(s) active.")
            if errors:
                messagebox.showwarning(
                    APP_NAME,
                    f"{applied} imported, {len(errors)} failed.\n\n" +
                    "\n".join(f"{a.rsplit('/', 1)[-1]}: {m}" for a, m in errors[:8]))

        self.worker.submit(work, done, self._error)

    def _restore(self) -> None:
        entries = [e for e in self._selected_entries()
                   if self.manager and self.manager.is_modded(e.asset)]
        if not entries or self.manager is None:
            return
        manager = self.manager
        names = ", ".join(e.name for e in entries[:3])
        more = f" and {len(entries) - 3} more" if len(entries) > 3 else ""
        if not messagebox.askyesno(APP_NAME, f"Restore the original texture for {names}{more}?"):
            return

        def work():
            for entry in entries[:-1]:
                manager.restore(entry.asset, apply=False)
            manager.restore(entries[-1].asset, apply=True)
            return True

        def done(_):
            for entry in entries:
                self._refresh_row(entry)
            if self.modded_only.get():
                self._apply_filter()
            self._on_select()
            self._status(f"Restored {len(entries)} texture(s). "
                         f"{manager.mod_count} mod(s) active.")

        self.worker.submit(work, done, self._error)

    def _restore_all(self) -> None:
        if self.manager is None:
            return
        manager = self.manager
        # An added player's own textures are left out: they have no shipped
        # original to go back to, and this button is for undoing edits to the
        # game's own art, not for wiping somebody's custom player.
        assets = [a for a in manager.modded_assets()
                  if (r := manager.mod_record(a))
                  and r.kind == modmanager.TEXTURE and not r.added]
        if not assets:
            messagebox.showinfo(APP_NAME, "No texture mods are active.")
            return
        if not messagebox.askyesno(
                APP_NAME,
                f"Restore original textures for all {len(assets)} modded texture(s)?\n\n"
                "Roster edits and added players' own textures are not affected."):
            return
        self._status("Restoring all textures...")

        def work():
            for asset in assets[:-1]:
                manager.restore(asset, apply=False)
            manager.restore(assets[-1], apply=True)
            return len(assets)

        def done(removed):
            self._apply_filter()
            self._on_select()
            self.roster_tab._populate()
            self._status(f"Restored {removed} texture(s).")

        self.worker.submit(work, done, self._error)

    def _open_mods(self) -> None:
        if self.manager is None:
            return
        webbrowser.open(str(self.manager.data_dir))

    # --------------------------------------------------------------- close

    # ------------------------------------------------------- save and undo

    _TEXT_CLASSES = {"Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox"}

    def _in_text_field(self) -> bool:
        widget = self.focus_get()
        return widget is not None and widget.winfo_class() in self._TEXT_CLASSES

    def _key_undo(self, event=None):
        if self._in_text_field():
            return None                 # let the box undo its own typing
        self.undo()
        return "break"

    def _key_redo(self, event=None):
        if self._in_text_field():
            return None
        self.redo()
        return "break"

    def _refresh_savebar(self) -> None:
        m = self.active_manager()
        if m is not None and getattr(m, "staging", False) and m.history is not None:
            parts = {"pak": "mods", "config": "rules/camera", "save": "save file"}
            if m.pending:
                self.unsaved_var.set("Unsaved changes: " + ", ".join(
                    parts[p] for p in sorted(m.pending)) + " - not in the game until Save")
                if not self.title().startswith("* "):
                    self.title("* " + self.title())
            else:
                self.unsaved_var.set("")
                if self.title().startswith("* "):
                    self.title(self.title()[2:])
            h = m.history
            busy = self._busy_history
            self.save_btn.state(["!disabled"] if m.pending and not busy else ["disabled"])
            self.discard_btn.state(["!disabled"] if m.pending and not busy else ["disabled"])
            self.undo_btn.configure(text=f"Undo {h.undo_label()}".strip())
            self.redo_btn.configure(text=f"Redo {h.redo_label()}".strip())
            self.undo_btn.state(["!disabled"] if h.can_undo() and not busy else ["disabled"])
            self.redo_btn.state(["!disabled"] if h.can_redo() and not busy else ["disabled"])
        else:
            for button in (self.save_btn, self.undo_btn, self.redo_btn, self.discard_btn):
                button.state(["disabled"])
        self.after(500, self._refresh_savebar)

    def _refresh_profiles(self) -> None:
        m = self.active_manager()
        if m is None:
            return
        try:
            names, active = m.profiles.names(), m.profiles.active()
        except Exception:
            return
        self.profile_box.configure(values=names)
        self.profile_var.set(active if active in names else "")

    def _switch_profile(self) -> None:
        m = self.active_manager()
        name = self.profile_var.get()
        if m is None or not name or name == m.profiles.active():
            return
        if m.pending:
            messagebox.showinfo(APP_NAME, "Save or discard your changes before switching profile.")
            self._refresh_profiles()
            return
        if self._game_running():
            messagebox.showwarning(APP_NAME, "Close the game first.")
            self._refresh_profiles()
            return
        active = m.profiles.active()
        note = (f"Your current setup is kept as \"{active}\" first.\n\n" if active else
                "Your current setup is not in a profile - save it as one first if you "
                "want to come back to it.\n\n")
        if not messagebox.askyesno(APP_NAME, f"Switch to profile \"{name}\"?\n\n{note}"
                                   "The game gets this profile's mods, rules and camera"
                                   + (" and save file." if m.profiles.get(name)["include_save"]
                                      else "; your save file stays as it is.")):
            self._refresh_profiles()
            return
        root = m.game_root
        self._busy_history = True
        self._status(f"Switching to {name}...")

        def done(_):
            self._busy_history = False
            self._reload_game(root)
            self._status(f"Profile {name} is active.")

        def failed(exc, detail=""):
            self._busy_history = False
            self._refresh_profiles()
            self._error(exc, detail)

        self.worker.submit(lambda: m.switch_profile(name), done, failed)

    def _profile_menu(self) -> None:
        m = self.active_manager()
        if m is None:
            return
        menu = tk.Menu(self, tearoff=False)
        menu.add_command(label="Save current setup as a profile...",
                         command=self._save_profile)
        active = m.profiles.active()
        if active:
            menu.add_command(label=f"Update \"{active}\" with the current setup",
                             command=lambda: self._save_profile(active))
            menu.add_command(label=f"Rename \"{active}\"...",
                             command=lambda: self._rename_profile(active))
            menu.add_command(label=f"Delete \"{active}\"...",
                             command=lambda: self._delete_profile(active))
        menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())

    def _save_profile(self, name: str | None = None) -> None:
        from tkinter import simpledialog
        m = self.active_manager()
        if m is None:
            return
        if m.pending:
            messagebox.showinfo(APP_NAME, "Save your changes first: a profile stores what "
                                          "the game has.")
            return
        include = False
        if name is None:
            name = simpledialog.askstring(APP_NAME, "Profile name:", parent=self)
            if not name or not name.strip():
                return
            include = messagebox.askyesno(
                APP_NAME, "Should this profile carry its own save file too?\n\n"
                          "Yes keeps separate progress per profile (needed when the "
                          "profiles have different added players). No shares one save.")
        else:
            include = m.profiles.get(name)["include_save"]
        try:
            m.save_profile(name.strip(), include)
        except Exception as exc:
            self._error(exc)
            return
        self._refresh_profiles()
        self._status(f"Profile {name.strip()} saved.")

    def _rename_profile(self, name: str) -> None:
        from tkinter import simpledialog
        new = simpledialog.askstring(APP_NAME, "New name:", initialvalue=name, parent=self)
        if not new or new.strip() == name:
            return
        try:
            self.active_manager().profiles.rename(name, new)
        except Exception as exc:
            self._error(exc)
            return
        self._refresh_profiles()

    def _delete_profile(self, name: str) -> None:
        if not messagebox.askyesno(APP_NAME, f"Delete profile \"{name}\"?\n\nThe game's "
                                             "current mods are not changed."):
            return
        self.active_manager().profiles.delete(name)
        self._refresh_profiles()

    def save_all(self) -> None:
        m = self.active_manager()
        if m is None or not m.pending or self._busy_history:
            return
        if self._game_running():
            messagebox.showwarning(APP_NAME, "Close the game first - it reads mods at startup "
                                   "and holds the pak open.")
            return
        self._busy_history = True
        self._status("Saving...")

        def done(parts):
            self._busy_history = False
            self._status("Saved: " + (", ".join(parts) or "nothing to write") + ".")
            (self.pg2_view.reload if self.on_pg2 else self.home_tab.load)()
            self.copies.check()

        def failed(exc, detail=""):
            self._busy_history = False
            self._error(exc, detail)

        self.worker.submit(m.commit, done, failed)

    def _history_step(self, step: str) -> None:
        m = self.active_manager()
        if m is None or self._busy_history or m.history is None:
            return
        if (step == "undo" and not m.history.can_undo()) or \
                (step == "redo" and not m.history.can_redo()):
            return
        self._busy_history = True
        root = m.game_root

        def done(label):
            self._busy_history = False
            verb = "Undid" if step == "undo" else "Redid"
            self._reload_game(root)
            self._status(f"{verb}: {label}. Reloading...")

        def failed(exc, detail=""):
            self._busy_history = False
            self._error(exc, detail)

        self.worker.submit(getattr(m, step), done, failed)

    def undo(self) -> None:
        self._history_step("undo")

    def redo(self) -> None:
        self._history_step("redo")

    def discard_all(self) -> None:
        m = self.active_manager()
        if m is None or not m.pending or self._busy_history:
            return
        if not messagebox.askyesno(APP_NAME, "Throw away every change since the last Save?"):
            return
        self._busy_history = True
        root = m.game_root

        def done(_):
            self._busy_history = False
            self._reload_game(root)
            self._status("Changes discarded.")

        def failed(exc, detail=""):
            self._busy_history = False
            self._error(exc, detail)

        self.worker.submit(m.discard, done, failed)

    def _on_close(self) -> None:
        games = (("NBA Playgrounds", self.manager, gamepath.game_running),
                 ("NBA 2K Playgrounds 2", self.pg2_view.manager, pg2manager.game_running))
        for name, m, running in games:
            if m is None or not getattr(m, "pending", None):
                continue
            answer = messagebox.askyesnocancel(
                APP_NAME, f"Save your {name} changes to the game before closing?\n\n"
                          "Yes saves, No throws them away, Cancel keeps the app open.")
            if answer is None:
                return
            try:
                if answer:
                    if running():
                        messagebox.showwarning(APP_NAME, "Close the game first, then save.")
                        return
                    m.commit()
                else:
                    m.discard()
            except Exception as exc:
                messagebox.showerror(APP_NAME, f"Could not finish:\n{exc}")
                return
        for tab in (self.audio_tab, self.pg2_view.audio):
            try:
                tab.shutdown()
            except Exception:
                pass
        # What was just saved or played, before the managers close.
        self.withdraw()
        self.copies.run()
        for _, m, _running in games:
            if m is not None:
                try:
                    m.close()
                except Exception:
                    pass
        self.destroy()


def main() -> int:
    app = App()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
