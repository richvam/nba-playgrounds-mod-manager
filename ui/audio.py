"""The Audio tab: browse, play and replace the game's sound clips.

Laid out like the Textures tab - live search, a filter, sortable columns and a
Mod column - but with a transport for auditioning clips and a queue.

Replacements are staged rather than written straight away: **Queue Replacement**
prepares a clip, **Apply Audio Mods** writes every staged clip into the game
(saving each affected original to the backups folder first), and **Restore
Audio** puts the originals back while keeping the queue, so a set of
replacements can be toggled on and off without rebuilding it.
"""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from nbapg import audio, playback

from ui import theme as ui_theme

APPLIED = "✓"
QUEUED = "•"

COLUMNS = (
    ("mod", "Mod", 46, "center"),
    ("name", "Clip", 300, "w"),
    ("category", "Category", 110, "w"),
    ("language", "Language", 100, "w"),
    ("duration", "Length", 80, "e"),
    ("format", "Audio", 120, "w"),
    ("size", "Size", 80, "e"),
)

NUMERIC = {"duration", "size"}


class AudioTab(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, padding=8)
        self.app = app
        self.sounds: list[audio.SoundEntry] = []
        self.view: list[audio.SoundEntry] = []
        self.current: audio.SoundEntry | None = None
        self.loaded = False
        self.player = playback.AudioPlayer()
        self._sort_column = "name"
        self._sort_reverse = False
        self._poll_job = None
        self._playing_original = False

        self._build_filters()
        panes = ttk.Panedwindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, pady=(6, 0))
        left = ttk.Frame(panes)
        right = ttk.Frame(panes, width=330)
        panes.add(left, weight=3)
        panes.add(right, weight=1)
        self._build_list(left)
        self._build_details(right)
        self._set_enabled(False)
        self._set_tools_enabled(False)

    # ---------------------------------------------------------------- layout

    def _build_filters(self):
        bar = ttk.Frame(self)
        bar.pack(fill="x")

        ttk.Label(bar, text="Search").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._apply_filter())
        ttk.Entry(bar, textvariable=self.search_var, width=26).pack(side="left", padx=(4, 12))

        ttk.Label(bar, text="Language").pack(side="left")
        self.language_var = tk.StringVar(value="All")
        self.language_box = ttk.Combobox(bar, textvariable=self.language_var, width=14,
                                         state="readonly", values=["All"])
        self.language_box.pack(side="left", padx=(4, 12))
        self.language_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())

        ttk.Label(bar, text="Category").pack(side="left")
        self.category_var = tk.StringVar(value="All")
        self.category_box = ttk.Combobox(bar, textvariable=self.category_var, width=14,
                                         state="readonly", values=["All"])
        self.category_box.pack(side="left", padx=(4, 12))
        self.category_box.bind("<<ComboboxSelected>>", lambda _e: self._apply_filter())

        self.modded_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Queued or modded only", variable=self.modded_only,
                        command=self._apply_filter).pack(side="left")

        self.btn_apply_mods = ttk.Button(bar, text="Apply Audio Mods",
                                         command=self._apply_mods)
        self.btn_apply_mods.pack(side="right")
        self.btn_restore_audio = ttk.Button(bar, text="Restore Audio",
                                            command=self._restore_audio)
        self.btn_restore_audio.pack(side="right", padx=6)

    def _build_list(self, parent):
        wrap = ttk.Frame(parent)
        wrap.pack(fill="both", expand=True)
        self.tree = ttk.Treeview(wrap, columns=[c[0] for c in COLUMNS],
                                 show="headings", selectmode="browse")
        for key, title, width, anchor in COLUMNS:
            self.tree.heading(key, text=title, command=lambda k=key: self._sort_by(k))
            self.tree.column(key, width=width, anchor=anchor,
                             stretch=(key == "name"))
        bar = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_double_click)

    def _build_details(self, parent):
        info = ttk.LabelFrame(parent, text="Clip", padding=8)
        info.pack(fill="x")
        self.header_var = tk.StringVar(value="Select a clip.")
        ttk.Label(info, textvariable=self.header_var, justify="left",
                  wraplength=300).pack(anchor="w")

        transport = ttk.LabelFrame(parent, text="Playback", padding=8)
        transport.pack(fill="x", pady=(8, 0))

        row = ttk.Frame(transport)
        row.pack(fill="x")
        self.btn_play = ttk.Button(row, text="Play", width=9, command=self._play)
        self.btn_play.pack(side="left")
        self.btn_original = ttk.Button(row, text="Original", width=9,
                                       command=self._play_original)
        self.btn_original.pack(side="left", padx=4)
        self.btn_pause = ttk.Button(row, text="Pause", width=8, command=self._pause)
        self.btn_pause.pack(side="left")
        self.btn_stop = ttk.Button(row, text="Stop", width=7, command=self._stop)
        self.btn_stop.pack(side="left", padx=4)

        self.position = ttk.Progressbar(transport, mode="determinate", maximum=1000)
        self.position.pack(fill="x", pady=(8, 2))
        self.playing_var = tk.StringVar(value="")
        ttk.Label(transport, textvariable=self.playing_var, foreground=ui_theme.QUIET).pack(anchor="w")

        tagging = ttk.LabelFrame(parent, text="Language", padding=8)
        tagging.pack(fill="x", pady=(8, 0))
        picker = ttk.Frame(tagging)
        picker.pack(fill="x")
        self.tag_var = tk.StringVar()
        self.tag_box = ttk.Combobox(picker, textvariable=self.tag_var, state="readonly",
                                    values=list(audio.LANGUAGES), width=20)
        self.tag_box.pack(side="left")
        self.tag_box.bind("<<ComboboxSelected>>", self._on_tag)
        ttk.Button(picker, text="Reset", width=7, command=self._reset_tag).pack(
            side="left", padx=6)
        self.tag_note = ttk.Label(tagging, text="", foreground=ui_theme.QUIET,
                                  wraplength=300, justify="left")
        self.tag_note.pack(anchor="w", pady=(6, 0))

        actions = ttk.LabelFrame(parent, text="Replacement", padding=8)
        actions.pack(fill="x", pady=(8, 0))
        self.btn_export = ttk.Button(actions, text="Export WAV...", command=self._export)
        self.btn_export.grid(row=0, column=0, sticky="ew", padx=2, pady=2)
        self.btn_export_many = ttk.Button(actions, text="Export listed...",
                                          command=self._export_many)
        self.btn_export_many.grid(row=0, column=1, sticky="ew", padx=2, pady=2)
        self.btn_queue = ttk.Button(actions, text="Queue Replacement...",
                                    command=self._queue)
        self.btn_queue.grid(row=1, column=0, sticky="ew", padx=2, pady=2)
        self.btn_remove = ttk.Button(actions, text="Remove", command=self._remove)
        self.btn_remove.grid(row=1, column=1, sticky="ew", padx=2, pady=2)
        actions.columnconfigure(0, weight=1)
        actions.columnconfigure(1, weight=1)

        self.queue_var = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self.queue_var, foreground=ui_theme.CHANGED,
                  wraplength=300, justify="left").pack(anchor="w", pady=(8, 0))

    # ----------------------------------------------------------------- load

    def load(self):
        if self.loaded or self.app.manager is None:
            return
        manager = self.app.manager
        self.loaded = True
        self.app.set_status("Reading sound clips...")

        def work():
            return manager.sounds()

        def done(sounds):
            self.sounds = sounds
            self.category_box.configure(
                values=["All"] + sorted({s.category for s in sounds}))
            self.language_box.configure(values=["All"] + manager.languages_in_use())
            self._set_tools_enabled(True)
            self._apply_filter()
            self.app.set_status(f"{len(sounds)} sound clips loaded.")

        self.app.worker.submit(work, done, self._failed_load)

    def _failed_load(self, exc):
        self.loaded = False
        self.app.report_error(exc)

    def invalidate(self):
        self.loaded = False
        self.sounds = []
        self.view = []
        self.current = None
        self.tree.delete(*self.tree.get_children())
        self.header_var.set("Select a clip.")
        self._stop()
        self._set_enabled(False)
        self._set_tools_enabled(False)

    # --------------------------------------------------------------- listing

    def _matches(self, entry: audio.SoundEntry, needle: str, language: str,
                 category: str, modded_only: bool) -> bool:
        manager = self.app.manager
        if needle and needle not in entry.name.lower() and needle not in entry.asset.lower():
            return False
        if language != "All" and manager.language_of(entry.asset) != language:
            return False
        if category != "All" and entry.category != category:
            return False
        if modded_only and not (manager.is_queued(entry.asset)
                                or manager.is_modded(entry.asset)):
            return False
        return True

    def _apply_filter(self):
        if self.app.manager is None:
            return
        needle = self.search_var.get().strip().lower()
        language = self.language_var.get()
        category = self.category_var.get()
        modded_only = self.modded_only.get()
        self.view = [e for e in self.sounds
                     if self._matches(e, needle, language, category, modded_only)]
        self._sort_view()
        self._populate()
        self.app.set_status(f"Showing {len(self.view)} of {len(self.sounds)} clips")

    def _sort_by(self, column: str):
        if self._sort_column == column:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_column = column
            self._sort_reverse = False
        self._sort_view()
        self._populate()

    def _sort_view(self):
        manager = self.app.manager
        column = self._sort_column

        def key(entry: audio.SoundEntry):
            if column == "mod":
                return (0 if manager.is_modded(entry.asset)
                        else 1 if manager.is_queued(entry.asset) else 2, entry.sort_key)
            if column == "category":
                return (entry.category.lower(), entry.sort_key)
            if column == "language":
                return (manager.language_of(entry.asset).lower(), entry.sort_key)
            if column == "duration":
                return (entry.duration, entry.sort_key)
            if column == "size":
                return (entry.payload_bytes, entry.sort_key)
            if column == "format":
                return (entry.sample_rate, entry.channels, entry.sort_key)
            return entry.sort_key

        self.view.sort(key=key, reverse=self._sort_reverse)
        for key_name, title, _w, _a in COLUMNS:
            arrow = ""
            if key_name == column:
                arrow = "  ^" if not self._sort_reverse else "  v"
            self.tree.heading(key_name, text=title + arrow)

    def _row(self, entry: audio.SoundEntry):
        manager = self.app.manager
        mark = (APPLIED if manager.is_modded(entry.asset)
                else QUEUED if manager.is_queued(entry.asset) else "")
        return (mark, entry.name, entry.category, manager.language_of(entry.asset),
                audio.format_duration(entry.duration),
                f"{entry.sample_rate} Hz {entry.channel_text}",
                f"{entry.payload_bytes / 1024:.0f} KB")

    def _populate(self):
        self.tree.delete(*self.tree.get_children())
        for i, entry in enumerate(self.view):
            self.tree.insert("", "end", iid=str(i), values=self._row(entry))
        self.current = None
        self._set_enabled(False)
        self.header_var.set("Select a clip.")
        self.queue_var.set("")

    def _refresh_row(self, entry: audio.SoundEntry):
        for i, candidate in enumerate(self.view):
            if candidate.asset == entry.asset:
                self.tree.item(str(i), values=self._row(candidate))
                return

    def refresh_marks(self):
        for i, entry in enumerate(self.view):
            self.tree.item(str(i), values=self._row(entry))

    # -------------------------------------------------------------- selection

    def _selected(self) -> audio.SoundEntry | None:
        picked = self.tree.selection()
        if not picked:
            return None
        index = int(picked[0])
        return self.view[index] if 0 <= index < len(self.view) else None

    def _on_select(self, _event=None):
        entry = self._selected()
        self.current = entry
        if entry is None:
            self._set_enabled(False)
            return
        manager = self.app.manager
        self._set_enabled(True)

        lines = [f"{entry.name}", f"{entry.category}  |  {entry.fmt}",
                 f"{entry.sample_rate} Hz  {entry.channel_text}  "
                 f"{audio.format_duration(entry.duration)}"]
        if entry.looping:
            lines.append("Looping clip.")
        if manager.is_modded(entry.asset):
            record = manager.mod_record(entry.asset)
            lines.append(f"APPLIED - {record.label or 'replacement'}, {record.applied_text}")
        queued = manager.queue_entry(entry.asset)
        if queued:
            lines.append(f"QUEUED - {queued.get('source_name', 'replacement')}")
        else:
            lines.append("No replacement queued.")
        self.header_var.set("\n".join(lines))

        guess = audio.guess_language(entry.asset)
        self.tag_var.set(manager.language_of(entry.asset))
        if manager.is_language_tagged(entry.asset):
            self.tag_note.configure(text=f"Tagged by you (guess was {guess}).")
        else:
            self.tag_note.configure(text="Best-effort guess from the clip name.")

        if queued:
            self.queue_var.set(
                f"Queued: {queued.get('source_name', '')}  "
                f"{queued.get('sample_rate', 0)} Hz "
                f"{audio.format_duration(queued.get('duration', 0.0))}\n"
                "Press Apply Audio Mods to write it into the game.")
        else:
            self.queue_var.set("")
        self.btn_remove.configure(state="normal" if queued else "disabled")

    def _on_double_click(self, _event=None):
        if self._selected() is not None:
            self._play()

    # -------------------------------------------------------------- playback

    def _play(self):
        self._start(modded=None, label="replacement" if
                    self.app.manager.is_queued(self.current.asset) else "original")

    def _play_original(self):
        self._start(modded=False, label="original")

    def _start(self, modded, label: str):
        entry = self.current
        if entry is None:
            return
        manager = self.app.manager
        if not self.player.available:
            messagebox.showerror("Audio", "Windows audio playback is not available.")
            return

        def work():
            return manager.sound_wav(entry.asset, modded)

        def done(wav):
            try:
                self.player.play_wav(wav, entry.name)
            except playback.PlaybackError as exc:
                self.app.report_error(exc)
                return
            self._playing_original = (label == "original")
            self.playing_var.set(f"Playing {label}: {entry.name}")
            self._poll()

        self.app.worker.submit(work, done, self.app.report_error)

    def _pause(self):
        state = self.player.toggle_pause()
        self.btn_pause.configure(text="Resume" if state == playback.PAUSED else "Pause")

    def _stop(self):
        try:
            self.player.stop()
        except Exception:
            pass
        self.position.configure(value=0)
        self.playing_var.set("")
        self.btn_pause.configure(text="Pause")
        if self._poll_job is not None:
            try:
                self.after_cancel(self._poll_job)
            except Exception:
                pass
            self._poll_job = None

    def _poll(self):
        state = self.player.state
        at, length = self.player.position()
        self.position.configure(value=(at * 1000 / length) if length else 0)
        self.btn_pause.configure(text="Resume" if state == playback.PAUSED else "Pause")
        if state in (playback.PLAYING, playback.PAUSED):
            self._poll_job = self.after(120, self._poll)
        else:
            self._poll_job = None
            self.position.configure(value=0)
            self.playing_var.set("")

    # -------------------------------------------------------------- language

    def _on_tag(self, _event=None):
        entry = self.current
        if entry is None:
            return
        self.app.manager.set_language(entry.asset, self.tag_var.get())
        self._refresh_row(entry)
        self._on_select()
        self.language_box.configure(
            values=["All"] + self.app.manager.languages_in_use())
        self.app.set_status(f"{entry.name} tagged as {self.tag_var.get()}.")

    def _reset_tag(self):
        entry = self.current
        if entry is None:
            return
        self.app.manager.set_language(entry.asset, None)
        self._refresh_row(entry)
        self._on_select()
        self.app.set_status(f"{entry.name} language reset to the guess.")

    # ------------------------------------------------------------- exporting

    def _export(self):
        entry = self.current
        if entry is None:
            return
        path = filedialog.asksaveasfilename(
            title="Export WAV", defaultextension=".wav",
            initialfile=f"{entry.name}.wav", filetypes=[("WAV audio", "*.wav")])
        if not path:
            return
        manager = self.app.manager

        def done(_):
            self.app.set_status(f"Exported {entry.name} to {path}")

        self.app.worker.submit(lambda: manager.export_wav(entry.asset, path, False),
                               done, self.app.report_error)

    def _export_many(self):
        if not self.view:
            return
        folder = filedialog.askdirectory(title="Export the listed clips as WAV")
        if not folder:
            return
        if not messagebox.askyesno(
                "Export WAV", f"Export {len(self.view)} clip(s) as WAV to:\n{folder}?"):
            return
        manager = self.app.manager
        assets = [e.asset for e in self.view]
        self.app.progress.configure(value=0, maximum=100)

        def progress(done, total, asset):
            self.app.worker.post(self.app._batch_progress, "Exporting", done, total)

        def done(result):
            written, errors = result
            self.app.progress.configure(value=0)
            self.app.set_status(f"Exported {written} clip(s) to {folder}")
            if errors:
                messagebox.showwarning(
                    "Export WAV",
                    f"{written} exported, {len(errors)} failed.\n\n" +
                    "\n".join(f"{a.rsplit('/', 1)[-1]}: {m}" for a, m in errors[:8]))

        self.app.worker.submit(lambda: manager.export_wavs(assets, folder, progress),
                               done, self.app.report_error)

    # ------------------------------------------------------------- the queue

    def _queue(self):
        entry = self.current
        if entry is None:
            return
        path = filedialog.askopenfilename(
            title=f"Choose a WAV to replace {entry.name}",
            filetypes=[("WAV audio", "*.wav"), ("All files", "*.*")])
        if not path:
            return
        manager = self.app.manager

        def done(info):
            self._refresh_row(entry)
            self._on_select()
            self.app.set_status(
                f"Queued {os.path.basename(path)} for {entry.name} "
                f"({manager.audio_queue_count} queued). Press Apply Audio Mods to "
                "write it into the game.")

        self.app.worker.submit(lambda: manager.queue_audio(entry.asset, path),
                               done, self.app.report_error)

    def _remove(self):
        entry = self.current
        if entry is None:
            return
        manager = self.app.manager
        if not manager.is_queued(entry.asset):
            return

        def done(_):
            self._refresh_row(entry)
            self._on_select()
            self.app.set_status(
                f"Removed the queued replacement for {entry.name} "
                f"({manager.audio_queue_count} still queued).")

        self.app.worker.submit(lambda: manager.unqueue_audio(entry.asset), done,
                               self.app.report_error)

    # ------------------------------------------------------------ apply bar

    def _apply_mods(self):
        manager = self.app.manager
        if manager is None:
            return
        if not manager.audio_queue_count:
            messagebox.showinfo(
                "Apply Audio Mods",
                "Nothing is queued.\n\nSelect a clip and use Queue Replacement first.")
            return
        if not messagebox.askyesno(
                "Apply Audio Mods",
                f"Write {manager.audio_queue_count} queued replacement(s) into the "
                "game?\n\nEach affected clip's original is backed up first, and the "
                "game's own archives are never modified."):
            return
        self._stop()
        self.app.progress.configure(value=0, maximum=100)

        def progress(done, total, asset):
            self.app.worker.post(self.app._batch_progress, "Applying", done, total)

        def done(result):
            applied, errors = result
            self.app.progress.configure(value=0)
            self.refresh_marks()
            self._on_select()
            self.app.refresh_mod_state()
            self.app.set_status(
                f"Applied {applied} audio replacement(s). "
                f"{manager.audio_mod_count} clip(s) modded.")
            if errors:
                messagebox.showwarning(
                    "Apply Audio Mods",
                    f"{applied} applied, {len(errors)} failed.\n\n" +
                    "\n".join(f"{a.rsplit('/', 1)[-1]}: {m}" for a, m in errors[:8]))

        self.app.worker.submit(lambda: manager.apply_audio_mods(progress), done,
                               self.app.report_error)

    def _restore_audio(self):
        manager = self.app.manager
        if manager is None:
            return
        if not manager.audio_mod_count:
            messagebox.showinfo("Restore Audio", "No audio mods are applied.")
            return
        if not messagebox.askyesno(
                "Restore Audio",
                f"Restore {manager.audio_mod_count} clip(s) to their originals?\n\n"
                "Your queued replacements are kept, so you can apply them again."):
            return
        self._stop()

        def done(count):
            self.refresh_marks()
            self._on_select()
            self.app.refresh_mod_state()
            self.app.set_status(
                f"Restored {count} clip(s). {manager.audio_queue_count} "
                "replacement(s) still queued.")

        self.app.worker.submit(manager.restore_audio, done, self.app.report_error)

    # -------------------------------------------------------------- enabling

    def _set_enabled(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        for button in (self.btn_play, self.btn_original, self.btn_pause, self.btn_stop,
                       self.btn_export, self.btn_queue, self.btn_remove):
            button.configure(state=state)
        self.tag_box.configure(state="readonly" if enabled else "disabled")
        if not enabled:
            self.tag_var.set("")
            self.tag_note.configure(text="")

    def _set_tools_enabled(self, enabled: bool):
        state = "normal" if enabled else "disabled"
        for button in (self.btn_apply_mods, self.btn_restore_audio,
                       self.btn_export_many):
            button.configure(state=state)

    def shutdown(self):
        self._stop()
        self.player.close()
