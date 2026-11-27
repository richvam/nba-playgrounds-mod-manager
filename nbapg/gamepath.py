"""Locate the NBA Playgrounds install, and remember a manual override.

Auto-detection is best-effort and cross-machine: it walks the Steam library
registration rather than assuming a drive letter, so the app works on someone
else's PC without editing anything. The user can always point it at a folder by
hand, and that choice wins.
"""

from __future__ import annotations

import json
import os
import re
import string
from pathlib import Path

STEAM_APP_ID = "545270"
INSTALL_DIR_NAME = "NBAPlaygrounds"
BASE_PAK = "NBAPlaygrounds-WindowsNoEditor.pak"
PATCH_PAK = "NBAPlaygrounds-WindowsNoEditor_P.pak"

# Our override pak must sort after the shipped "_P" patch pak so UE4 resolves it
# last and it wins. "Z..." > "P..." at the first differing character.
MOD_PAK_NAME = "NBAPlaygrounds-WindowsNoEditor_ZZZModManager_P.pak"

APP_DIR_NAME = "NBAPlaygroundsModManager"


def app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    path = Path(base) / APP_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return app_data_dir() / "config.json"


def load_config() -> dict:
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_config(cfg: dict) -> None:
    config_path().write_text(json.dumps(cfg, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------
# validation
# --------------------------------------------------------------------------

def paks_dir(game_root: str | os.PathLike) -> Path:
    return Path(game_root) / INSTALL_DIR_NAME / "Content" / "Paks"


def is_valid_game_root(path: str | os.PathLike | None) -> bool:
    """True if `path` is the folder containing NBAPlaygrounds.exe and the paks."""
    if not path:
        return False
    return (paks_dir(path) / BASE_PAK).is_file()


def normalise_game_root(path: str | os.PathLike) -> Path | None:
    """Accept the game root, the inner content folder, or the Paks folder."""
    p = Path(path)
    if not p.exists():
        return None
    if p.is_file():
        p = p.parent
    for candidate in (p, p.parent, p.parent.parent, p.parent.parent.parent):
        if is_valid_game_root(candidate):
            return candidate.resolve()
    return None


def pak_files(game_root: str | os.PathLike) -> list[str]:
    """Shipped paks in load order - the patch pak must come after the base."""
    d = paks_dir(game_root)
    found = [str(d / name) for name in (BASE_PAK, PATCH_PAK) if (d / name).is_file()]
    if not found:
        raise FileNotFoundError(f"no NBA Playgrounds paks under {d}")
    return found


def mod_pak_path(game_root: str | os.PathLike) -> Path:
    return paks_dir(game_root) / MOD_PAK_NAME


# --------------------------------------------------------------------------
# detection
# --------------------------------------------------------------------------

def _steam_roots() -> list[Path]:
    """Steam installs, from the registry where available."""
    roots: list[Path] = []
    try:
        import winreg

        for hive, key, value in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        ):
            try:
                with winreg.OpenKey(hive, key) as k:
                    roots.append(Path(winreg.QueryValueEx(k, value)[0]))
            except OSError:
                continue
    except ImportError:
        pass

    for guess in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        roots.append(Path(guess))
    return roots


def _steam_libraries() -> list[Path]:
    """Every Steam library folder, read from libraryfolders.vdf."""
    libraries: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        key = str(p).lower().rstrip("\\/")
        if key not in seen:
            seen.add(key)
            libraries.append(p)

    for root in _steam_roots():
        if not root.exists():
            continue
        add(root)
        for vdf in (root / "steamapps" / "libraryfolders.vdf",
                    root / "config" / "libraryfolders.vdf"):
            try:
                text = vdf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for match in re.finditer(r'"path"\s*"([^"]+)"', text):
                add(Path(match.group(1).replace("\\\\", "\\")))
    return libraries


def _fixed_drives() -> list[Path]:
    drives = []
    for letter in string.ascii_uppercase:
        root = Path(f"{letter}:\\")
        if root.exists():
            drives.append(root)
    return drives


def detect_game_root() -> Path | None:
    """Find the install, or None. Steam registration first, then a light scan."""
    candidates: list[Path] = []

    for library in _steam_libraries():
        candidates.append(library / "steamapps" / "common" / INSTALL_DIR_NAME)
        # Honour the manifest's installdir in case it was renamed.
        manifest = library / "steamapps" / f"appmanifest_{STEAM_APP_ID}.acf"
        try:
            text = manifest.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"installdir"\s*"([^"]+)"', text)
            if m:
                candidates.append(library / "steamapps" / "common" / m.group(1))
        except OSError:
            pass

    for drive in _fixed_drives():
        candidates.append(drive / "SteamLibrary" / "steamapps" / "common" / INSTALL_DIR_NAME)
        candidates.append(drive / "Program Files (x86)" / "Steam" / "steamapps" / "common" / INSTALL_DIR_NAME)
        candidates.append(drive / "GOG Games" / "NBA Playgrounds")
        candidates.append(drive / "Games" / INSTALL_DIR_NAME)

    for candidate in candidates:
        if is_valid_game_root(candidate):
            return candidate.resolve()
    return None


def resolve_game_root(explicit: str | os.PathLike | None = None) -> Path | None:
    """Manual argument, then saved config, then auto-detection."""
    if explicit:
        found = normalise_game_root(explicit)
        if found:
            return found

    saved = load_config().get("game_root")
    if saved and is_valid_game_root(saved):
        return Path(saved)

    return detect_game_root()


def remember_game_root(game_root: str | os.PathLike) -> None:
    cfg = load_config()
    cfg["game_root"] = str(Path(game_root).resolve())
    save_config(cfg)


# --------------------------------------------------------------------------
# save file
# --------------------------------------------------------------------------
#
# The game keeps one save in the user's profile, but people hold several -
# a backup taken before an experiment, a copy from another machine, a second
# Windows account's. The app therefore remembers whichever one the user last
# pointed it at, and falls back to the profile's own when nothing is set.

def remembered_save_path() -> Path | None:
    """The save file the user chose, or None to use the default location."""
    saved = load_config().get("save_path")
    return Path(saved) if saved else None


def remember_save_path(save_path: str | os.PathLike | None) -> None:
    """Remember a save file. `None` goes back to the default location."""
    cfg = load_config()
    if save_path is None:
        cfg.pop("save_path", None)
    else:
        cfg["save_path"] = str(Path(save_path).resolve())
    save_config(cfg)


GAME_EXE = "NBAPlaygrounds-Win64-Shipping.exe"


def game_running() -> bool:
    """True while the game's process is alive (Windows only; False elsewhere)."""
    if os.name != "nt":
        return False
    import subprocess
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return GAME_EXE.lower() in out.lower()


def launch_game() -> None:
    """Start the game through Steam, so Steam features and the overlay work."""
    os.startfile(f"steam://rungameid/{STEAM_APP_ID}")  # type: ignore[attr-defined]
