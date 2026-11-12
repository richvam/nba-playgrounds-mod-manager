"""Mod pack dialogs: export a chosen set of active mods, and install a pack.

Both show a checklist. Installing previews what each entry will do (new,
replaces one of your mods, or skipped and why) before anything changes, and
then stages the result like any other edit: Save writes it to the game.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from nbapg import modpack

FILE_TYPES = [("Mod pack", "*" + modpack.FILE_SUFFIX), ("All files", "*.*")]


class Checklist(ttk.Frame):
    """A scrollable list of (id, text, enabled) rows with ticks."""

    def __init__(self, parent, rows):
        super().__init__(parent)
        canvas = tk.Canvas(self, height=260, highlightthickness=0)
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
    ttk.Label(body, text=note, wraplength=460, foreground="#666",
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
        win.destroy()
        app.worker.submit(
            lambda: modpack.export(manager, path, name, fields["author"].get().strip(),
                                   fields["description"].get().strip(), chosen),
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

    def show(rows):
        win = tk.Toplevel(app)
        win.title(f"Install {pack.name}")
        win.transient(app)
        body = ttk.Frame(win, padding=12)
        body.pack(fill="both", expand=True)
        head = pack.name + (f" by {pack.author}" if pack.author else "")
        ttk.Label(body, text=head, font=("Segoe UI", 11, "bold")).pack(anchor="w")
        if pack.description:
            ttk.Label(body, text=pack.description, wraplength=460).pack(anchor="w")
        ttk.Label(body, text="What it will change:").pack(anchor="w", pady=(10, 2))
        checklist = Checklist(body, [
            (e.id, f"{modpack.KIND_TITLES[e.kind]}: {e.title}  -  {what}", ok)
            for e, what, ok in rows])
        checklist.pack(fill="both", expand=True)
        ttk.Label(body, foreground="#666", wraplength=460, justify="left",
                  text="Nothing reaches the game until you press Save, and Undo "
                       "takes the whole install back.").pack(anchor="w", pady=(8, 0))

        def go():
            chosen = checklist.chosen()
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

            app.worker.submit(lambda: modpack.install(manager, pack, chosen), done,
                              app.report_error)

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Install", command=go).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right", padx=6)

    app.worker.submit(lambda: modpack.preview(manager, pack), show, app.report_error)
