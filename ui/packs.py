"""Mod pack dialogs: export a chosen set of active mods, and install a pack.

Both show a checklist. Installing previews what each entry will do (new,
replaces one of your mods, or skipped and why) before anything changes, and
then stages the result like any other edit: Save writes it to the game.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from nbapg import modpack

from ui import theme as ui_theme

FILE_TYPES = [("Mod pack", "*" + modpack.FILE_SUFFIX), ("All files", "*.*")]


class ScrollArea(ttk.Frame):
    """A vertically scrolling frame; put children in `.inner`."""

    def __init__(self, parent, height: int = 520):
        super().__init__(parent)
        canvas = tk.Canvas(self, height=height, width=540, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        self.inner = ttk.Frame(canvas)
        self.inner.bind("<Configure>",
                        lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self.inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        canvas.bind("<Enter>", lambda e: canvas.bind_all(
            "<MouseWheel>", lambda ev: canvas.yview_scroll(-ev.delta // 120, "units")))
        canvas.bind("<Leave>", lambda e: canvas.unbind_all("<MouseWheel>"))


class Checklist(ttk.Frame):
    """A scrollable list of (id, text, enabled) rows with ticks."""

    def __init__(self, parent, rows, max_height: int = 260):
        super().__init__(parent)
        canvas = tk.Canvas(self, height=min(max_height, 24 * max(1, len(rows)) + 4),
                           highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=bar.set)
        canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.vars: dict[str, tk.BooleanVar] = {}
        for entry_id, text, enabled in rows:
            var = tk.BooleanVar(value=enabled)
            box = ttk.Checkbutton(inner, text=text, variable=var)
            if not enabled:
                box.state(["disabled"])
            box.pack(anchor="w")
            self.vars[entry_id] = var

    def chosen(self) -> list[str]:
        return [k for k, v in self.vars.items() if v.get()]


def export_dialog(app) -> None:
    manager = app.manager
    if manager is None:
        return
    pack, _ = modpack.collect(manager)
    if not pack.entries:
        messagebox.showinfo("Mod packs", "There are no active mods to export.")
        return
    win = tk.Toplevel(app)
    win.title("Export mod pack")
    win.transient(app)
    body = ttk.Frame(win, padding=12)
    body.pack(fill="both", expand=True)
    form = ttk.Frame(body)
    form.pack(fill="x")
    fields = {}
    for row, (key, label, default) in enumerate((("name", "Pack name", "My mods"),
                                                 ("author", "Author", ""),
                                                 ("description", "Description", ""))):
        ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=2)
        var = tk.StringVar(value=default)
        ttk.Entry(form, textvariable=var, width=50).grid(row=row, column=1, sticky="w")
        fields[key] = var
    ttk.Label(body, text="Include:").pack(anchor="w", pady=(10, 2))
    checklist = Checklist(body, [(e.id, f"{modpack.KIND_TITLES[e.kind]}: {e.title}", True)
                                 for e in pack.entries])
    checklist.pack(fill="both", expand=True)
    note = ("Packs carry your own imported files and recipes, never the game's files. "
            "Added players are rebuilt on the other PC; PG2 players need NBA "
            "Playgrounds 2 there too.")
    if pack.skipped:
        note += "\n\nLeft out: " + "; ".join(pack.skipped)
    ttk.Label(body, text=note, wraplength=460, foreground=ui_theme.QUIET,
              justify="left").pack(anchor="w", pady=(8, 0))

    def go():
        chosen = checklist.chosen()
        if not chosen:
            return
        name = fields["name"].get().strip() or "My mods"
        path = filedialog.asksaveasfilename(parent=win, title="Save mod pack",
                                            defaultextension=modpack.FILE_SUFFIX,
                                            initialfile=name + modpack.FILE_SUFFIX,
                                            filetypes=FILE_TYPES)
        if not path:
            return
        # Read the fields here: the worker thread must not touch Tk.
        author = fields["author"].get().strip()
        description = fields["description"].get().strip()
        win.destroy()
        app.worker.submit(
            lambda: modpack.export(manager, path, name, author, description, chosen),
            lambda p: app.set_status(f"Exported {len(p.entries)} item(s) to {path}."),
            app.report_error)

    buttons = ttk.Frame(body)
    buttons.pack(fill="x", pady=(10, 0))
    ttk.Button(buttons, text="Export...", command=go).pack(side="right")
    ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right", padx=6)


def install_dialog(app, on_done=None) -> None:
    manager = app.manager
    if manager is None:
        return
    path = filedialog.askopenfilename(parent=app, title="Install mod pack",
                                      filetypes=FILE_TYPES)
    if not path:
        return
    try:
        pack = modpack.read(path)
    except modpack.PackError as exc:
        messagebox.showerror("Mod packs", str(exc))
        return

    def show(result):
        rows, clashes = result
        clash_by_id = {c.entry.id: c for c in clashes}
        win = tk.Toplevel(app)
        win.title(f"Install {pack.name}")
        win.transient(app)
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        head = pack.name + (f" by {pack.author}" if pack.author else "")
        ttk.Label(body, text=head, font=("Segoe UI", 11, "bold")).pack(anchor="w")
        if pack.description:
            ttk.Label(body, text=pack.description, wraplength=520).pack(anchor="w")

        plain = [(e, what, ok) for e, what, ok in rows if e.id not in clash_by_id]
        area = ScrollArea(body, height=min(520, 60 + 26 * len(plain) + 110 * len(clashes)))
        area.pack(fill="both", expand=True, pady=(8, 0))
        content = area.inner
        checklist = None
        if plain:
            ttk.Label(content, text="New from this pack:").pack(anchor="w", pady=(2, 2))
            checklist = Checklist(content, [
                (e.id, f"{modpack.KIND_TITLES[e.kind]}: {e.title}  -  {what}", ok)
                for e, what, ok in plain])
            checklist.pack(fill="x")

        picks: dict[str, tk.StringVar] = {}
        if clashes:
            ttk.Label(content, text=f"Also changed by your own mods ({len(clashes)}):",
                      font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(10, 2))
            box = ttk.Frame(content)
            box.pack(fill="x")
            usable = {e.id for e, _, ok in rows if ok}
            for c in clashes:
                e = c.entry
                frame = ttk.LabelFrame(box, text=f"{modpack.KIND_TITLES[e.kind]}: {e.title}",
                                       padding=6)
                frame.pack(fill="x", pady=2)
                detail = c.lines[:6] + ([f"... and {len(c.lines) - 6} more"]
                                        if len(c.lines) > 6 else [])
                ttk.Label(frame, text="\n".join(detail) or "identical",
                          foreground=ui_theme.QUIET, justify="left",
                          wraplength=500).pack(anchor="w")
                default = modpack.KEEP if c.same or e.id not in usable else modpack.TAKE
                var = tk.StringVar(value=default)
                picks[e.id] = var
                choice = ttk.Frame(frame)
                choice.pack(anchor="w", pady=(4, 0))
                options = [(modpack.KEEP, "Keep mine"), (modpack.TAKE, "Use pack's")]
                if c.mergeable:
                    options.append((modpack.MERGE, "Merge (pack's values win)"))
                for value, text in options:
                    button = ttk.Radiobutton(choice, text=text, value=value, variable=var)
                    if value != modpack.KEEP and e.id not in usable:
                        button.state(["disabled"])
                    button.pack(side="left", padx=(0, 10))

        ttk.Label(body, foreground=ui_theme.QUIET, wraplength=520, justify="left",
                  text="Nothing reaches the game until you press Save, and Undo "
                       "takes the whole install back.").pack(anchor="w", pady=(8, 0))

        def go():
            chosen = checklist.chosen() if checklist else []
            choices = {i: v.get() for i, v in picks.items()}
            chosen += [i for i, v in choices.items() if v != modpack.KEEP]
            win.destroy()
            if not chosen:
                return
            app.set_status(f"Installing {pack.name}...")

            def done(result):
                applied, problems = result
                msg = f"Installed {len(applied)} item(s) from {pack.name}. Save to play them."
                app.set_status(msg)
                if problems:
                    messagebox.showwarning("Mod packs", msg + "\n\nNot installed:\n"
                                           + "\n".join(problems))
                if on_done:
                    on_done()

            app.worker.submit(lambda: modpack.install(manager, pack, chosen,
                                                      choices=choices),
                              done, app.report_error)

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Install", command=go).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right", padx=6)

    app.worker.submit(lambda: (modpack.preview(manager, pack),
                               modpack.conflicts(manager, pack)),
                      show, app.report_error)
