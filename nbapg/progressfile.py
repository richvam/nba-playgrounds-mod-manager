"""Progress files - one `.pgsave` that carries a game's save and mod setup.

NBA 2K Playgrounds 2 keeps its save on this PC only (no Steam Cloud), so a new
PC or a reinstall starts it over. A progress file is what to keep elsewhere.

It is a zip:

    manifest.json    format, version, game, when, a summary, and the size and
                     SHA-256 of every other file
    save             the game's save file, byte for byte
    config           PG1's own Game.ini (PG2's is rebuilt from the store)
    store/...        the mod store, as in a restore point
    app/...          PG2: the lists of players and clothes this app ever added

The mods come along because a save that names an added player crashes a game
that does not have him. The store holds built game files, so this is a personal
backup; a mod pack is the thing to share.

Everything is checked before anything is written, and an import goes through
the restore points, so it can be taken back like any other step.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .restorepoints import CONFIG, SAVE, STORE, RestorePoints

SUFFIX = ".pgsave"
FORMAT, VERSION = "nbapg-progress", 1
MANIFEST = "manifest.json"
APP = "app"
PG1, PG2 = "pg1", "pg2"
TITLES = {PG1: "NBA Playgrounds", PG2: "NBA 2K Playgrounds 2"}
# Stands for this app's data folder in the store's lists: it has the Windows
# user's name in it, and is somewhere else on another PC.
HERE = "%MOD_MANAGER_DATA%"


class ProgressError(ValueError):
    pass


@dataclass
class ProgressFile:
    path: Path
    game: str
    made: float
    summary: dict               # what the save holds, for the user to recognise it by
    files: dict[str, bytes]

    @property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.made))

    @property
    def save(self) -> bytes:
        return self.files[SAVE]

    def notes(self) -> dict[str, bytes]:
        """The `app/` files by name."""
        return {k[len(APP) + 1:]: v for k, v in self.files.items() if k.startswith(APP + "/")}


def default_name(game: str) -> str:
    return f"{TITLES[game]} progress {time.strftime('%Y-%m-%d')}{SUFFIX}"


def _is_list(key: str) -> bool:
    return key.startswith(STORE + "/") and key.count("/") == 1 and key.endswith(".json")


def _swap(data: bytes, old: str, new: str) -> bytes:
    """Replace a folder inside JSON text, where a backslash is written twice."""
    return data.replace(json.dumps(old)[1:-1].encode(), json.dumps(new)[1:-1].encode())


def write(path: str | os.PathLike, game: str, points: RestorePoints, data_dir: Path,
          summary: dict, notes: dict[str, Path] | None = None) -> ProgressFile:
    """Write what `points` covers now, then read the file back to prove it."""
    files = {key: source.read_bytes() for key, source in points._current_files().items()}
    if SAVE not in files:
        raise ProgressError("There is no save file to export yet: play the game once.")
    for key in filter(_is_list, files):
        files[key] = _swap(files[key], str(data_dir), HERE)
    for name, source in (notes or {}).items():
        if source.is_file():
            files[f"{APP}/{name}"] = source.read_bytes()
    manifest = {"format": FORMAT, "version": VERSION, "game": game, "made": time.time(),
                "app_version": __version__, "summary": summary,
                "files": {k: {"size": len(v), "sha256": hashlib.sha256(v).hexdigest()}
                          for k, v in files.items()}}
    target = Path(path)
    tmp = target.with_name(target.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(MANIFEST, json.dumps(manifest, indent=1))
            for key, data in files.items():
                z.writestr(key, data)
        done = read(tmp)
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    done.path = target
    return done


def _safe(key: str) -> bool:
    if key in (SAVE, CONFIG):
        return True
    parts = key.split("/")
    return (len(parts) > 1 and parts[0] in (STORE, APP) and not set(key) & set('\\:*?"<>|\0')
            and all(p.strip(" .") for p in parts))


def read(path: str | os.PathLike) -> ProgressFile:
    """Open and check a progress file. Raises ProgressError when anything is off."""
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            blob = json.loads(z.read(MANIFEST))
            if blob["format"] != FORMAT:
                raise KeyError("format")
            if blob["version"] > VERSION:
                raise ProgressError("This progress file was made by a newer version of the "
                                    "mod manager. Update the app first.")
            game, made, listed = blob["game"], float(blob["made"]), blob["files"]
            if game not in TITLES or SAVE not in listed:
                raise KeyError("save")
            files = {}
            for key, row in listed.items():
                if not _safe(key):
                    raise ProgressError(f"The progress file names a place it may not: {key}")
                if z.getinfo(key).file_size != row["size"]:
                    raise ProgressError(f"The progress file is damaged ({key}).")
                files[key] = z.read(key)
                if hashlib.sha256(files[key]).hexdigest() != row["sha256"]:
                    raise ProgressError(f"The progress file is damaged ({key}).")
            return ProgressFile(path, game, made, dict(blob.get("summary", {})), files)
    except ProgressError:
        raise
    except (OSError, zipfile.BadZipFile, ValueError, KeyError, TypeError, AttributeError,
            EOFError, RuntimeError, NotImplementedError, zipfile.zlib.error) as exc:
        raise ProgressError(f"{path.name} is not a progress file, or is damaged.") from exc


def expect(pack: ProgressFile, game: str) -> None:
    if pack.game != game:
        raise ProgressError(f"This file holds {TITLES[pack.game]} progress. Switch the app to "
                            "that game to import it.")


def add_point(pack: ProgressFile, points: RestorePoints, data_dir: Path, with_mods: bool):
    """The file as a restore point, ready to go to. Without mods: today's, and its save."""
    if with_mods:
        files = {key: points.put_bytes(_swap(data, HERE, str(data_dir)) if _is_list(key) else data)
                 for key, data in pack.files.items() if not key.startswith(APP + "/")}
    else:
        files = {**points.snapshot(), SAVE: points.put_bytes(pack.save)}
    return points.add(f"Imported from {pack.path.name}"[:120], files)
