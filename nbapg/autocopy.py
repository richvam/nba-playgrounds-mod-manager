"""Automatic progress files: a new `.pgsave` in a folder of the user's, whenever
the save or the mods change.

The folder is a setting (`progress_copies` in config.json) shared by both games.
What was copied when is in `progress_copies.json`, in this app's own folder.

Old copies are thinned out, but only ones listed there. That is the point of the
list: after a reinstall the save starts over and so does the list, so copies of
the old progress are never deleted to make room for the new.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from . import gamepath, progressfile
from .restorepoints import SAVE, RestorePoints

SETTING = "progress_copies"
NEWEST, DAYS = 10, 14           # kept: these, the last of these days, of every month
_lock = threading.Lock()        # the worker's check and the one at closing


def folder() -> Path | None:
    saved = gamepath.load_config().get(SETTING)
    return Path(saved) if saved else None


def set_folder(path: str | os.PathLike | None) -> None:
    cfg = gamepath.load_config()
    if path:
        cfg[SETTING] = str(Path(path).resolve())
    else:
        cfg.pop(SETTING, None)
    gamepath.save_config(cfg)


def _state_path() -> Path:
    return gamepath.app_data_dir() / "progress_copies.json"


def _all_states() -> dict:
    try:
        blob = json.loads(_state_path().read_text(encoding="utf-8"))
        return blob if isinstance(blob, dict) else {}
    except (OSError, ValueError):
        return {}


def state(game: str) -> dict:
    """{"folder", "seen", "content", "made": [[time, path, size]], "error"}, or less."""
    return _all_states().get(game, {})


def _keep_state(game: str, row: dict) -> None:
    blob = {**_all_states(), game: row}
    tmp = _state_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(blob, indent=1), encoding="utf-8")
    os.replace(tmp, _state_path())


def _seen(files: dict[str, Path]) -> str:
    """Changes when a file does; quick, so it can be asked every minute."""
    rows = [(k, p.stat().st_size, p.stat().st_mtime_ns) for k, p in sorted(files.items())]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def _content(files: dict[str, Path]) -> str:
    rows = [(k, hashlib.sha256(p.read_bytes()).hexdigest()) for k, p in sorted(files.items())]
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def to_drop(made: list) -> list:
    """The copies that are no longer worth keeping."""
    rows = sorted(made, reverse=True)
    keep, days, months = {r[1] for r in rows[:NEWEST]}, set(), set()
    for when, path, _size in rows:
        day = time.strftime("%Y-%m-%d", time.localtime(when))
        if day not in days and len(days) < DAYS:
            keep.add(path)
        days.add(day)
        if day[:7] not in months:
            keep.add(path)
        months.add(day[:7])
    return [r for r in rows if r[1] not in keep]


def check(game: str, points: RestorePoints, export, running, now: float | None = None
          ) -> Path | None:
    """Make a copy if anything changed since the last. Returns the new file.

    `export(path)` writes a progress file; `running()` is asked only when there
    is something to copy, and a running game may be writing its save, so it
    waits. A failure is kept in the state and raised; the next check tries again.
    """
    with _lock:
        where = folder()
        if where is None:
            return None
        row = state(game)
        if row.get("folder") != str(where):
            row = {"folder": str(where), "made": []}
        try:
            files = points._current_files()
            if SAVE not in files:
                return None
            seen, made = _seen(files), row["made"]
            whole = bool(made) and Path(made[-1][1]).is_file()
            if whole and row.get("seen") == seen and not row.get("error"):
                return None
            if running():
                return None
            if not where.is_dir():
                raise OSError(f"The folder for automatic copies cannot be reached: {where}")
            content, target = _content(files), None
            if not whole or row.get("content") != content:
                now = time.time() if now is None else now
                stem = (f"{progressfile.TITLES[game]} progress "
                        f"{time.strftime('%Y-%m-%d %H-%M-%S', time.localtime(now))}")
                target, n = where / (stem + progressfile.SUFFIX), 1
                while target.exists():
                    n += 1
                    target = where / f"{stem} ({n}){progressfile.SUFFIX}"
                export(target)
                made.append([now, str(target), target.stat().st_size])
            row.update(seen=seen, content=content)
            row.pop("error", None)
            _keep_state(game, row)
        except Exception as exc:
            _keep_state(game, {**row, "error": str(exc)})
            raise
        if target is not None:
            _thin(game, row)
        return target


def _thin(game: str, row: dict) -> None:
    gone = []
    for old in to_drop(row["made"]):
        path = Path(old[1])
        try:
            # Not the file this app wrote any more: leave it, and forget it.
            if path.is_file() and path.stat().st_size == old[2]:
                path.unlink()
        except OSError:
            continue                    # in use, or syncing: next time
        gone.append(old)
    if gone:
        row["made"] = [r for r in row["made"] if r not in gone]
        _keep_state(game, row)
