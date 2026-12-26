"""The app's look: the game's street-court colours, or plain Windows.

One palette, applied through `ttk` styles so the tabs barely know it exists.
Every tab takes its accent colours from here (`QUIET`, `CHANGED`, `GOOD`,
`BAD`...) instead of typing its own, so both looks stay readable. The raw `tk`
widgets the app uses (lists, text boxes, canvases) are reached through the
option database, which only affects widgets created afterwards - so `apply()`
runs before any tab is built.

The court look is dark asphalt with the game's orange and yellow and its court
blue for selection. It is the default; **Classic look** on the Home tab goes
back to the stock Windows theme and takes effect the next time the app starts.
"""

from __future__ import annotations

import os
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass
from tkinter import ttk

from nbapg import gamepath

COURT = "court"
CLASSIC = "classic"
CONFIG_KEY = "theme"


@dataclass(frozen=True)
class Palette:
    bg: str            # window background
    panel: str         # frames, tabs at rest
    field: str         # entries, lists, tables
    raised: str        # buttons at rest
    text: str
    quiet: str         # secondary text: hints, units, notes
    changed: str       # an edited value, an unsaved state
    good: str
    bad: str
    added: str         # an added player in the roster list
    accent: str        # the game's orange: the selected tab, default button
    accent_text: str   # text on the accent
    select: str        # selection background (court blue)
    select_text: str
    border: str
    preview: str       # behind image and 3D previews


PALETTES = {
    COURT: Palette(
        bg="#17191e", panel="#1f2329", field="#272c34", raised="#2f353e",
        text="#eceff4", quiet="#9aa3af", changed="#ffb020", good="#5cc85c",
        bad="#ff6b6b", added="#6cb6ff", accent="#f58220", accent_text="#14161a", select="#1f6fb2",
        select_text="#ffffff", border="#3a414c", preview="#101216"),
    CLASSIC: Palette(
        bg="", panel="", field="", raised="", text="#000000", quiet="#888888",
        changed="#a06000", good="#0a7d28", bad="#c62828", added="#0a5ba8", accent="", accent_text="",
        select="", select_text="", border="", preview="#2b2b2b"),
}


def chosen() -> str:
    """The look saved in the app's config; the court look unless told otherwise.

    `NBAPG_THEME` overrides it for one run (used by screenshot checks)."""
    value = os.environ.get("NBAPG_THEME") or gamepath.load_config().get(CONFIG_KEY, COURT)
    return value if value in PALETTES else COURT


def choose(name: str) -> None:
    cfg = gamepath.load_config()
    cfg[CONFIG_KEY] = name if name in PALETTES else COURT
    gamepath.save_config(cfg)


NAME = chosen()
P = PALETTES[NAME]

# What the tabs import. Read once at start-up, like the look itself.
QUIET = P.quiet
CHANGED = P.changed
GOOD = P.good
BAD = P.bad
ADDED = P.added
TEXT = P.text
PREVIEW = P.preview


def ball_image(size: int):
    """A basketball, drawn rather than shipped: the window and taskbar icon."""
    from PIL import Image, ImageDraw
    scale = 4                                   # draw large, shrink for smooth edges
    n = size * scale
    ink = (20, 22, 26, 255)
    pad = n // 16
    seam = max(2, n // 22)
    box = (pad, pad, n - pad, n - pad)
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse(box, fill=(245, 130, 32, 255))
    seams = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(seams)
    c = n // 2
    d.line((c, pad, c, n - pad), fill=(20, 22, 26, 255), width=seam)
    d.line((pad, c, n - pad, c), fill=(20, 22, 26, 255), width=seam)
    # The two side seams: wide arcs whose crowns sit a third of the way in.
    reach = int(n * 0.34)
    d.arc((reach - n, pad, reach, n - pad), -62, 62, fill=(20, 22, 26, 255), width=seam)
    d.arc((n - reach, pad, 2 * n - reach, n - pad), 118, 242, fill=(20, 22, 26, 255),
          width=seam)
    mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(mask).ellipse(box, fill=255)
    img.paste(seams, (0, 0), Image.composite(seams.getchannel("A"), mask, mask))
    ImageDraw.Draw(img).ellipse(box, outline=ink, width=seam)
    return img.resize((size, size), Image.LANCZOS)


def set_icon(root: tk.Tk) -> None:
    """Give the window (and every dialog, by default) the ball icon."""
    try:
        from PIL import ImageTk
        root._icons = [ImageTk.PhotoImage(ball_image(s), master=root) for s in (16, 32, 64)]
        root.iconphoto(True, *root._icons)
    except Exception:
        pass                                    # an icon is never worth failing over


def row_height(root: tk.Misc) -> int:
    """A table row tall enough for the default font at any display scaling."""
    return tkfont.nametofont("TkDefaultFont", root).metrics("linespace") + 8


# The game's interface font is TT Squares Black Italic, a commercial face that
# cannot be bundled. Chakra Petch Bold Italic (SIL Open Font License, from
# Google Fonts; licence beside it) has the same squared, heavy-italic look and
# ships in assets/fonts. It is registered for this process only - nothing is
# installed in Windows - and used for tabs, headings and the Home menu; body
# text stays the system font for legibility.
DISPLAY_FONT_FILE = "ChakraPetch-BoldItalic.ttf"
DISPLAY_FAMILY = "Chakra Petch"
_display: str | None = None


def _fonts_dir():
    import sys
    from pathlib import Path
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return base / "assets" / "fonts"


def display_family(root: tk.Misc) -> str | None:
    """The display font's family once loaded, or None (the system font is used)."""
    global _display
    if _display is None:
        _display = ""
        path = _fonts_dir() / DISPLAY_FONT_FILE
        try:
            import ctypes
            if path.exists() and ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, 0):
                if DISPLAY_FAMILY in tkfont.families(root):
                    _display = DISPLAY_FAMILY
        except (OSError, AttributeError):
            pass
    return _display or None


def apply(root: tk.Tk) -> None:
    """Style the whole app. Call before building any widget."""
    style = ttk.Style(root)
    if NAME == CLASSIC:
        try:
            style.theme_use("vista")
        except tk.TclError:
            pass
        style.configure("Treeview", rowheight=row_height(root))
        style.configure("Accent.TButton")
        style.configure("Title.TLabel", font=("Segoe UI", 14, "bold"))
        style.configure("Menu.TButton", padding=(10, 8), justify="center")
        return

    p = P
    style.theme_use("clam")
    base = tkfont.nametofont("TkDefaultFont", root)
    family = base.actual("family")
    size = base.actual("size")
    heading = (family, size, "bold")
    display = display_family(root)
    # The game's look for titles: squared heavy italic, a size up.
    title = (display, size + 1, "bold italic") if display else heading
    menu = (display, size + 1, "bold italic") if display else (family, size + 1, "bold italic")
    root.configure(background=p.bg)

    style.configure(".", background=p.panel, foreground=p.text, fieldbackground=p.field,
                    bordercolor=p.border, darkcolor=p.panel, lightcolor=p.panel,
                    troughcolor=p.bg, focuscolor=p.accent, selectbackground=p.select,
                    selectforeground=p.select_text, insertcolor=p.text, arrowcolor=p.text)
    style.map(".", foreground=[("disabled", p.quiet)],
              background=[("disabled", p.panel)])
    style.configure("TFrame", background=p.panel)
    style.configure("TLabel", background=p.panel, foreground=p.text)
    style.configure("TLabelframe", background=p.panel, bordercolor=p.border)
    style.configure("TLabelframe.Label", background=p.panel, foreground=p.accent,
                    font=title)

    style.configure("TButton", background=p.raised, foreground=p.text, bordercolor=p.border,
                    padding=(10, 4), relief="flat")
    style.map("TButton",
              background=[("disabled", p.field), ("pressed", p.accent),
                          ("active", "#3b434e")],
              foreground=[("disabled", p.quiet), ("pressed", p.accent_text)],
              bordercolor=[("focus", p.accent)])

    style.configure("Accent.TButton", background=p.accent, foreground=p.accent_text,
                    font=title, padding=(16, 5))
    style.map("Accent.TButton", background=[("disabled", p.panel), ("pressed", "#ffb347"),
                                            ("active", "#ff9a3c")],
              foreground=[("disabled", p.quiet)])
    style.configure("Title.TLabel", foreground=p.accent,
                    font=(display, size + 8, "bold italic") if display
                    else ("Segoe UI", 14, "bold"))
    # Home menu tiles: the game's blue menu buttons, orange when pointed at.
    style.configure("Menu.TButton", background="#1d5fa8", foreground="#ffffff",
                    font=menu, padding=(10, 4),
                    justify="center", bordercolor="#3f86d6")
    style.map("Menu.TButton", background=[("pressed", "#ffb347"), ("active", p.accent)],
              foreground=[("active", p.accent_text), ("pressed", p.accent_text)])

    box = max(12, tkfont.nametofont("TkDefaultFont", root).metrics("ascent") - 2)
    style.configure("TCheckbutton", background=p.panel, foreground=p.text,
                    indicatorbackground=p.field, indicatorforeground=p.accent,
                    indicatorsize=box, indicatormargin=(2, 2, 6, 2))
    style.map("TCheckbutton", background=[("active", p.panel)],
              indicatorbackground=[("selected", p.field)])
    style.configure("TRadiobutton", background=p.panel, foreground=p.text,
                    indicatorbackground=p.field, indicatorforeground=p.accent,
                    indicatorsize=box, indicatormargin=(2, 2, 6, 2))
    style.map("TRadiobutton", background=[("active", p.panel)])

    for widget in ("TEntry", "TCombobox", "TSpinbox"):
        style.configure(widget, fieldbackground=p.field, foreground=p.text,
                        bordercolor=p.border, insertcolor=p.text, arrowcolor=p.text,
                        background=p.raised)
        style.map(widget, fieldbackground=[("readonly", p.field), ("disabled", p.panel)],
                  foreground=[("disabled", p.quiet)], bordercolor=[("focus", p.accent)],
                  selectbackground=[("readonly", p.field)],
                  selectforeground=[("readonly", p.text)])
    # The combobox's drop-down list is a plain Tk listbox.
    root.option_add("*TCombobox*Listbox.background", p.field)
    root.option_add("*TCombobox*Listbox.foreground", p.text)
    root.option_add("*TCombobox*Listbox.selectBackground", p.select)
    root.option_add("*TCombobox*Listbox.selectForeground", p.select_text)

    style.configure("TNotebook", background=p.bg, bordercolor=p.border, tabmargins=(2, 4, 2, 0))
    style.configure("TNotebook.Tab", background=p.panel, foreground=p.quiet,
                    padding=(14, 6), bordercolor=p.border, font=title)
    style.map("TNotebook.Tab", background=[("selected", p.accent), ("active", p.raised)],
              foreground=[("selected", p.accent_text), ("active", p.text)],
              expand=[("selected", (1, 2, 1, 0))])

    style.configure("Treeview", background=p.field, fieldbackground=p.field,
                    foreground=p.text, bordercolor=p.border, rowheight=row_height(root))
    style.map("Treeview", background=[("selected", p.select)],
              foreground=[("selected", p.select_text)])
    style.configure("Treeview.Heading", background=p.raised, foreground=p.text,
                    bordercolor=p.border, font=heading, relief="flat")
    style.map("Treeview.Heading", background=[("active", "#3b434e")])

    style.configure("Horizontal.TScale", background=p.accent, troughcolor=p.raised,
                    bordercolor=p.border, sliderlength=box + 6)
    style.configure("Horizontal.TProgressbar", background=p.accent, troughcolor=p.field)
    style.configure("TScrollbar", background=p.raised, troughcolor=p.bg,
                    bordercolor=p.bg, arrowcolor=p.quiet)
    style.map("TScrollbar", background=[("active", "#3b434e")])
    style.configure("TPanedwindow", background=p.bg)
    style.configure("Sash", sashthickness=6, background=p.bg)
    style.configure("TSeparator", background=p.border)

    # Plain Tk widgets the tabs create directly.
    for cls in ("Listbox", "Text"):
        root.option_add(f"*{cls}.background", p.field)
        root.option_add(f"*{cls}.foreground", p.text)
        root.option_add(f"*{cls}.selectBackground", p.select)
        root.option_add(f"*{cls}.selectForeground", p.select_text)
        root.option_add(f"*{cls}.highlightBackground", p.border)
        root.option_add(f"*{cls}.highlightColor", p.accent)
        root.option_add(f"*{cls}.insertBackground", p.text)
    root.option_add("*Canvas.background", p.panel)
    root.option_add("*Canvas.highlightThickness", 0)
    root.option_add("*Toplevel.background", p.panel)
    root.option_add("*Menu.background", p.field)
    root.option_add("*Menu.foreground", p.text)
    root.option_add("*Menu.activeBackground", p.select)
    root.option_add("*Menu.activeForeground", p.select_text)
    root.option_add("*Entry.background", p.field)
    root.option_add("*Entry.foreground", p.text)
    root.option_add("*Entry.insertBackground", p.text)
    root.option_add("*Spinbox.background", p.field)
    root.option_add("*Spinbox.foreground", p.text)


class Splash(tk.Toplevel):
    """A small borderless card shown while the main window is built."""

    def __init__(self, root: tk.Tk, title: str, version: str):
        super().__init__(root)
        self.overrideredirect(True)
        bg = P.panel or "#1f2329"
        fg = P.text if NAME == COURT else "#eceff4"
        accent = P.accent or "#f58220"
        self.configure(background=bg, highlightthickness=2, highlightbackground=accent)
        scale = row_height(root) / 28
        size = int(96 * max(1.0, scale))
        try:
            from PIL import ImageTk
            self._ball = ImageTk.PhotoImage(ball_image(size), master=self)
            tk.Label(self, image=self._ball, background=bg).pack(padx=40, pady=(28, 10))
        except Exception:
            pass
        base = tkfont.nametofont("TkDefaultFont", root)
        family, points = base.actual("family"), base.actual("size")
        face = display_family(root) if NAME == COURT else None
        tk.Label(self, text=title, background=bg, foreground=accent,
                 font=(face or family, points + 6, "bold italic")).pack(padx=40)
        tk.Label(self, text=f"v{version}  -  getting the court ready...", background=bg,
                 foreground=fg, font=(family, points)).pack(padx=40, pady=(4, 28))
        self.update_idletasks()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = (self.winfo_screenwidth() - w) // 2
        y = (self.winfo_screenheight() - h) // 2
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.lift()
        self.update()

    def close(self) -> None:
        try:
            self.destroy()
        except tk.TclError:
            pass
