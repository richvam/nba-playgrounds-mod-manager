"""Game plugins: install the loader and switch plugins on and off.

The loader is a small DLL built from `plugins/loader/` and named after one the
game imports, XAPOFX1_5.dll. Windows looks beside the exe first, so placing
it in `NBAPlaygrounds/Binaries/Win64/` gets it loaded; it forwards the one
function the game uses to the real DLL in the system folder and loads every
plugin DLL in `nbapg_plugins/` next to it (see `plugins/include/nbapg_plugin.h`).

The shipped paks are never touched. Only a file this app wrote - recognised by
the marker string inside it - is ever replaced or deleted, so an XAPOFX1_5.dll
from another tool is left alone and reported instead.

Plugins are code that runs inside the game. Nothing here enables one without
being asked, and a mod pack can only say which plugins it wants.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

LOADER_NAME = "XAPOFX1_5.dll"
MARKER = b"NBAPG-PLUGIN-LOADER/"
PLUGIN_DIR = "nbapg_plugins"
LOG_NAME = "loader.log"


class PluginError(RuntimeError):
    pass


@dataclass
class Plugin:
    name: str             # file stem: "hello"
    description: str
    path: Path            # the built DLL this app installs from
    exclusive: str = ""   # plugins sharing a group cannot be on together ("camera")


def binaries_dir(game_root: str | Path) -> Path:
    return Path(game_root) / "NBAPlaygrounds" / "Binaries" / "Win64"


def plugin_dir(game_root: str | Path) -> Path:
    return binaries_dir(game_root) / PLUGIN_DIR


def build_dir() -> Path:
    """Where the built loader and plugins are: beside the app when frozen,
    `plugins/build` in a source checkout (`python tools/build_plugins.py`)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "plugins"
    return Path(__file__).resolve().parents[1] / "plugins" / "build"


def _is_ours(path: Path) -> bool:
    try:
        return MARKER in path.read_bytes()
    except OSError:
        return False


def loader_state(game_root: str | Path) -> str:
    """"ours", "foreign" (someone else's XAPOFX1_5.dll is there) or "none"."""
    path = binaries_dir(game_root) / LOADER_NAME
    if not path.exists():
        return "none"
    return "ours" if _is_ours(path) else "foreign"


def available() -> list[Plugin]:
    """The plugins this app can install."""
    out = []
    folder = build_dir()
    for dll in sorted(folder.glob("*.dll")):
        if dll.name.lower() == LOADER_NAME.lower():
            continue
        about = dll.with_suffix(".txt")
        lines = about.read_text(encoding="utf-8").splitlines() if about.exists() else []
        text, group = "", ""
        for line in lines:
            key, _, value = line.partition(":")
            if key.strip().lower() == "exclusive" and value.strip():
                group = value.strip().lower()
            elif line.strip() and not text:
                text = line.strip()
        out.append(Plugin(dll.stem, text, dll, group))
    return out


def loader_built() -> bool:
    return (build_dir() / LOADER_NAME).exists()


def enabled(game_root: str | Path) -> list[str]:
    folder = plugin_dir(game_root)
    return sorted(p.stem for p in folder.glob("*.dll")) if folder.exists() else []


def _copy(src: Path, dst: Path) -> None:
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_suffix(dst.suffix + ".tmp")
        shutil.copyfile(src, tmp)
        tmp.replace(dst)
    except PermissionError as exc:
        raise PluginError(f"{dst.name} is in use - close the game first") from exc
    except OSError as exc:
        raise PluginError(f"could not write {dst}: {exc}") from exc


def install_loader(game_root: str | Path) -> None:
    src = build_dir() / LOADER_NAME
    if not src.exists():
        raise PluginError("the plugin loader has not been built "
                          "(python tools/build_plugins.py)")
    state = loader_state(game_root)
    if state == "foreign":
        raise PluginError(f"another tool's {LOADER_NAME} is already beside the game; "
                          "it was left alone")
    _copy(src, binaries_dir(game_root) / LOADER_NAME)
    plugin_dir(game_root).mkdir(parents=True, exist_ok=True)


def set_enabled(game_root: str | Path, name: str, on: bool) -> None:
    target = plugin_dir(game_root) / f"{name}.dll"
    if on:
        shipped = available()
        match = next((p for p in shipped if p.name == name), None)
        if match is None:
            raise PluginError(f"no plugin called {name}")
        if loader_state(game_root) != "ours":
            install_loader(game_root)
        if match.exclusive:
            # Only one of a group runs - two camera plugins would fight.
            for other in shipped:
                if other.name != name and other.exclusive == match.exclusive:
                    set_enabled(game_root, other.name, False)
        _copy(match.path, target)
    elif target.exists():
        try:
            target.unlink()
        except PermissionError as exc:
            raise PluginError(f"{target.name} is in use - close the game first") from exc


def remove_all(game_root: str | Path) -> bool:
    """Take the loader and every plugin out. True if anything was removed."""
    removed = False
    folder = plugin_dir(game_root)
    try:
        for dll in list(folder.glob("*.dll")) if folder.exists() else []:
            dll.unlink()
            removed = True
        loader = binaries_dir(game_root) / LOADER_NAME
        if loader_state(game_root) == "ours":
            loader.unlink()
            removed = True
        if folder.exists():
            log = folder / LOG_NAME
            if log.exists():
                log.unlink()
            if not any(folder.iterdir()):
                folder.rmdir()
    except PermissionError as exc:
        raise PluginError("the plugins are in use - close the game first") from exc
    return removed


def last_log(game_root: str | Path, lines: int = 40) -> str:
    log = plugin_dir(game_root) / LOG_NAME
    try:
        return "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return ""
