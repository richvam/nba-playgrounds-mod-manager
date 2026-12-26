"""Export and import of progress files, for both games' Home tabs."""

from __future__ import annotations

import os
import time
from tkinter import filedialog, messagebox, ttk

from nbapg import autocopy, gamepath, pg2, pg2manager, pg2save, progressfile
from nbapg.restorepoints import RestorePoints

from ui import theme as ui_theme

FILE_TYPES = [("Progress file", "*" + progressfile.SUFFIX), ("All files", "*.*")]


def buttons(parent, export, bring_in) -> None:
    row = ttk.Frame(parent)
    row.pack(fill="x", pady=(6, 0))
    ttk.Button(row, text="Export progress...", command=export).pack(side="left")
    ttk.Button(row, text="Import progress...", command=bring_in).pack(side="left", padx=6)
    ttk.Label(row, foreground=ui_theme.QUIET, wraplength=560, justify="left",
              text="Your save and mods in one file. Keep it on another drive or in the "
                   "cloud: a new PC or a reinstall can then pick up where you left off."
              ).pack(side="left", padx=(6, 0))


def _describe(summary: dict) -> str:
    return ", ".join(f"{value:,} {key}" for key, value in summary.items()) or "no save"


def export_dialog(manager, game: str, worker, set_status, on_error) -> None:
    if manager is None:
        return
    if manager.pending:
        messagebox.showinfo("Export progress", "Save or discard your changes first.")
        return
    path = filedialog.asksaveasfilename(
        title="Export progress", defaultextension=progressfile.SUFFIX,
        initialfile=progressfile.default_name(game), filetypes=FILE_TYPES)
    if not path:
        return
    set_status("Exporting progress...")
    worker.submit(lambda: manager.export_progress(path),
                  lambda pack: set_status(f"Exported {_describe(pack.summary)} to {path}."),
                  on_error)


def import_dialog(manager, game: str, worker, on_done, on_error) -> None:
    if manager.pending:
        messagebox.showinfo("Import progress", "Save or discard your changes first.")
        return
    path = filedialog.askopenfilename(title="Import progress", filetypes=FILE_TYPES)
    if not path:
        return

    def work():
        pack = progressfile.read(path)
        progressfile.expect(pack, game)
        try:
            now = _describe(manager.progress_summary())
        except Exception:
            now = "a save that cannot be read"
        return pack, now

    def ask(result):
        pack, now = result
        answer = messagebox.askyesnocancel(
            "Import progress",
            f"In the file ({pack.when}): {_describe(pack.summary)}.\n"
            f"In the game now: {now}.\n\n"
            "The file's progress replaces what is there now. That is kept first, as a save "
            "backup and a restore point.\n\n"
            "Bring back the mods from the file too?\n\n"
            "Yes: progress and mods; the file's mods replace the ones here.\n"
            "No: progress only; your mods stay as they are.")
        if answer is None:
            return
        worker.submit(lambda: manager.import_progress(pack, answer), lambda _: on_done(pack),
                      on_error)

    worker.submit(work, ask, on_error)


class Copies:
    """Runs the automatic copies for the app: once a minute, for both games."""

    EVERY_MS = 60_000

    def __init__(self, app):
        self.app = app
        self.panels: list[CopiesPanel] = []
        self.busy = False
        self.told = ""

    def start(self) -> None:
        self.check()
        self.app.after(self.EVERY_MS, self.start)

    def check(self) -> None:
        if self.busy or autocopy.folder() is None:
            return
        self.busy = True
        self.app.worker.submit(self.run, self._done, self._done)

    def run(self) -> list[str]:
        """Both games, one after the other. Returns what went wrong."""
        problems = []
        for job in (self._pg1, self._pg2):
            try:
                job()
            except Exception as exc:
                problems.append(str(exc))
        return problems

    def _pg1(self) -> None:
        m = self.app.manager
        if m is not None and not m.pending:
            autocopy.check(progressfile.PG1, m.restore_points, m.export_progress,
                           gamepath.game_running)

    def _pg2(self) -> None:
        m = self.app.pg2_view.manager
        if m is not None:
            if not m.pending:
                autocopy.check(progressfile.PG2, m.points, m.export_progress,
                               pg2manager.game_running)
            return
        # The app starts on PG1, and PG2 is the game with no cloud save: look
        # at its files without opening it, and open it only to make a copy.
        data = gamepath.app_data_dir() / "pg2"
        if pg2save.find_save() is None:
            return

        def export(path):
            root = pg2.resolve_pg2_root()
            if root is None:
                raise OSError("NBA 2K Playgrounds 2 was not found, so its save is not copied. "
                              "Switch to it and choose its folder.")
            manager = pg2manager.PG2Manager(root)
            try:
                return manager.export_progress(path)
            finally:
                manager.close()

        autocopy.check(progressfile.PG2,
                       RestorePoints(data / "restore_points", data / "mods", data / "no-config",
                                     pg2save.find_save), export, pg2manager.game_running)

    def _done(self, problems, _detail="") -> None:
        self.busy = False
        text = " ".join(problems) if isinstance(problems, list) else str(problems)
        if text and text != self.told:
            self.app.set_status(f"Automatic copy failed: {text}")
        self.told = text
        self.refresh()

    def refresh(self) -> None:
        for panel in self.panels:
            panel.refresh()

    def choose(self) -> None:
        start = autocopy.folder() or os.environ.get("OneDrive") or None
        path = filedialog.askdirectory(
            title="Folder for automatic copies (another drive or a cloud folder)",
            initialdir=start, mustexist=True)
        if path:
            autocopy.set_folder(path)
            self.refresh()
            self.check()

    def stop(self) -> None:
        autocopy.set_folder(None)
        self.told = ""
        self.refresh()
        self.app.set_status("Automatic copies are off. The copies already made are kept.")


class CopiesPanel(ttk.Frame):
    """The setting and how it is going, for one game's Home tab."""

    def __init__(self, parent, game: str, copies: Copies):
        super().__init__(parent)
        self.game, self.copies = game, copies
        self.pick = ttk.Button(self, command=copies.choose)
        self.pick.pack(side="left")
        self.off = ttk.Button(self, text="Stop", command=copies.stop)
        self.label = ttk.Label(self, wraplength=700, justify="left")
        self.label.pack(side="left", padx=(12, 0))
        self.pack(fill="x", pady=(6, 0))
        copies.panels.append(self)
        self.refresh()

    def refresh(self) -> None:
        where = autocopy.folder()
        self.pick.configure(text="Change folder..." if where else "Copy automatically...")
        if where is None:
            self.off.pack_forget()
            self.label.configure(foreground=ui_theme.QUIET, text=(
                "Off. Pick a folder, and both games' progress is copied there whenever it "
                "changes while this app is open, and when you next open it."))
            return
        self.off.pack(side="left", padx=(6, 0), after=self.pick)
        row = autocopy.state(self.game)
        row = row if row.get("folder") == str(where) else {}
        made = row.get("made")
        last = (time.strftime("Last copy %Y-%m-%d %H:%M.", time.localtime(made[-1][0]))
                if made else "No copy of this game yet.")
        error = row.get("error")
        self.label.configure(
            text=f"Copying to {where}. {last}" + (f"\nThe latest try failed: {error}"
                                                   if error else ""),
            foreground=ui_theme.BAD if error else ui_theme.QUIET)
