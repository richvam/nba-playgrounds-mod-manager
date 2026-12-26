"""Restore points - a dated snapshot after every write, kept deduplicated.

A point records three things: the whole mod store (`mods/`, minus its own
`backups/`), the user `Game.ini` and the save file. Files are stored once by
content hash under `restore_points/blobs/`, so a point that differs from the
last one by a single slider asset costs that one asset; points identical to
the newest one are not kept at all.

A point is taken *after* each write, so "go back to before that change" means
restoring the point before it. Restoring writes the files back; the caller
then reloads the manager and rebuilds the pak from the restored store.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

MAX_POINTS = 40
STORE_EXCLUDE = {"backups"}            # top-level folders under mods/ left out
STORE = "store"
CONFIG = "config"
SAVE = "save"


@dataclass
class RestorePoint:
    id: str
    created: float
    label: str
    files: dict          # "store/<rel>" | "config" | "save" -> blob hash

    @property
    def when(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.created))


class RestorePoints:
    def __init__(self, root: Path, store_dir: Path, config_path: Path,
                 save_path_fn):
        self.root = Path(root)
        self.blobs = self.root / "blobs"
        self.points_dir = self.root / "points"
        self.store_dir = Path(store_dir)
        self.config_path = Path(config_path)
        self.save_path_fn = save_path_fn          # the save can be re-pointed
        self.blobs.mkdir(parents=True, exist_ok=True)
        self.points_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ reading

    def list(self) -> list[RestorePoint]:
        """Newest first."""
        out = []
        for path in self.points_dir.glob("*.json"):
            try:
                blob = json.loads(path.read_text(encoding="utf-8"))
                out.append(RestorePoint(blob["id"], blob["created"],
                                        blob.get("label", ""), blob["files"]))
            except (OSError, ValueError, KeyError):
                continue
        return sorted(out, key=lambda p: (p.created, p.id), reverse=True)

    def _current_files(self) -> dict[str, Path]:
        files: dict[str, Path] = {}
        if self.store_dir.is_dir():
            for path in self.store_dir.rglob("*"):
                rel = path.relative_to(self.store_dir)
                if path.is_file() and rel.parts[0] not in STORE_EXCLUDE \
                        and not path.name.endswith(".tmp"):
                    files[f"{STORE}/{rel.as_posix()}"] = path
        if self.config_path.is_file():
            files[CONFIG] = self.config_path
        save = self.save_path_fn()
        if save and Path(save).is_file():
            files[SAVE] = Path(save)
        return files

    # ------------------------------------------------------------ writing

    def _put(self, path: Path) -> str:
        return self.put_bytes(path.read_bytes())

    def put_bytes(self, data: bytes) -> str:
        digest = hashlib.sha1(data).hexdigest()
        target = self.blobs / digest[:2] / digest
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        return digest

    def snapshot(self) -> dict[str, str]:
        """Store every current file as a blob; the key -> hash map."""
        return {key: self._put(path) for key, path in self._current_files().items()}

    def capture(self, label: str) -> RestorePoint | None:
        """Snapshot now. None when nothing changed since the newest point."""
        files = self.snapshot()
        points = self.list()
        if points and points[0].files == files:
            return None
        return self.add(label, files)

    def add(self, label: str, files: dict[str, str]) -> RestorePoint:
        """Keep a point for files whose blobs are already stored."""
        now = time.time()
        point = RestorePoint(f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}"
                             f"-{int(now * 1000) % 1000:03d}", now, label, files)
        path = self.points_dir / f"{point.id}.json"
        path.write_text(json.dumps({"id": point.id, "created": point.created,
                                    "label": label, "files": files}, indent=1),
                        encoding="utf-8")
        self.prune()
        return point

    def prune(self, keep: int = MAX_POINTS) -> None:
        points = self.list()
        for old in points[keep:]:
            (self.points_dir / f"{old.id}.json").unlink(missing_ok=True)
        live = {h for p in points[:keep] for h in p.files.values()}
        for blob in self.blobs.glob("*/*"):
            if blob.is_file() and blob.name not in live:
                blob.unlink(missing_ok=True)

    def restore(self, point_id: str, include_save: bool = True) -> RestorePoint:
        """Put the store, Game.ini and (optionally) the save back as they were."""
        point = next((p for p in self.list() if p.id == point_id), None)
        if point is None:
            raise KeyError(f"no restore point {point_id}")
        self.put_back(point.files, include_save)
        return point

    def put_back(self, files: dict[str, str], include_save: bool = True,
                 drop_missing_save: bool = False) -> None:
        """Write a key -> hash map back over the live files."""
        for key, digest in files.items():
            if not (self.blobs / digest[:2] / digest).is_file():
                raise FileNotFoundError(f"snapshot is missing {key}")

        # The store: drop files the snapshot does not have, write back the rest.
        wanted = {k[len(STORE) + 1:]: h for k, h in files.items()
                  if k.startswith(STORE + "/")}
        for key, path in self._current_files().items():
            if key.startswith(STORE + "/") and key[len(STORE) + 1:] not in wanted:
                path.unlink(missing_ok=True)
        for rel, digest in wanted.items():
            self._write(self.store_dir / rel, digest)

        if CONFIG in files:
            self._write(self.config_path, files[CONFIG])
        elif self.config_path.is_file():
            self.config_path.write_bytes(b"")
        save = self.save_path_fn()
        if include_save and save:
            if SAVE in files:
                self._write(Path(save), files[SAVE])
            elif drop_missing_save:
                Path(save).unlink(missing_ok=True)

    def blob(self, digest: str) -> bytes:
        return (self.blobs / digest[:2] / digest).read_bytes()

    def _write(self, target: Path, digest: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".restore.tmp")
        shutil.copyfile(self.blobs / digest[:2] / digest, tmp)
        os.replace(tmp, target)


# --------------------------------------------------------------------------
# edit history - the undo/redo list for staged (unsaved) edits
# --------------------------------------------------------------------------

MAX_HISTORY = 100


class EditHistory:
    """A linear undo list of snapshots, with a cursor.

    Shares the blob layout of `RestorePoints` (its own folder). Each entry is
    the state *after* an edit, so undo moves the cursor back one entry and
    writes that state over the live files; a new edit after an undo cuts off
    everything ahead of the cursor, as in any editor.
    """

    def __init__(self, root: Path, store_dir: Path, config_path: Path, save_path_fn):
        self.points = RestorePoints(root, store_dir, config_path, save_path_fn)
        self.index_path = Path(root) / "history.json"
        self.entries: list[dict] = []
        self.pos = -1
        try:
            blob = json.loads(self.index_path.read_text(encoding="utf-8"))
            self.entries, self.pos = blob["entries"], int(blob["pos"])
        except (OSError, ValueError, KeyError):
            pass

    def _save(self) -> None:
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"entries": self.entries, "pos": self.pos}),
                       encoding="utf-8")
        os.replace(tmp, self.index_path)
        live = {h for e in self.entries for h in e["files"].values()}
        for blob in self.points.blobs.glob("*/*"):
            if blob.is_file() and blob.name not in live:
                blob.unlink(missing_ok=True)

    def capture(self, label: str) -> bool:
        """Record the current state as a new step. False when nothing changed."""
        files = self.points.snapshot()
        if 0 <= self.pos < len(self.entries) and self.entries[self.pos]["files"] == files:
            return False
        del self.entries[self.pos + 1:]
        self.entries.append({"label": label, "files": files, "at": time.time()})
        if len(self.entries) > MAX_HISTORY:
            del self.entries[:len(self.entries) - MAX_HISTORY]
        self.pos = len(self.entries) - 1
        self._save()
        return True

    def can_undo(self) -> bool:
        return self.pos > 0

    def can_redo(self) -> bool:
        return self.pos < len(self.entries) - 1

    def undo_label(self) -> str:
        return self.entries[self.pos]["label"] if self.can_undo() else ""

    def redo_label(self) -> str:
        return self.entries[self.pos + 1]["label"] if self.can_redo() else ""

    def _go(self, pos: int) -> None:
        self.points.put_back(self.entries[pos]["files"], drop_missing_save=True)
        self.pos = pos
        self._save()

    def undo(self) -> str:
        """Step back; returns the label of the edit undone."""
        if not self.can_undo():
            return ""
        label = self.undo_label()
        self._go(self.pos - 1)
        return label

    def redo(self) -> str:
        if not self.can_redo():
            return ""
        label = self.redo_label()
        self._go(self.pos + 1)
        return label

    def squash(self, since: int, label: str) -> None:
        """Fold every step after `since` into one, so one Undo takes it all back."""
        if self.pos <= since + 1 and self.pos == len(self.entries) - 1:
            if self.pos == since + 1:
                self.entries[self.pos]["label"] = label
                self._save()
            return
        last = self.entries[self.pos]
        last["label"] = label
        del self.entries[since + 1:]
        self.entries.append(last)
        self.pos = len(self.entries) - 1
        self._save()

    def reset(self, label: str = "Saved") -> None:
        """Start over from the current state (after a Save or Discard)."""
        self.entries, self.pos = [], -1
        self.capture(label)


# --------------------------------------------------------------------------
# profiles - named setups the user switches between
# --------------------------------------------------------------------------

class Profiles:
    """Named snapshots of the mod store and Game.ini, and optionally the save.

    Uses its own blob folder, so pruning restore points never touches them.
    `profiles.json` holds {name: {"files", "include_save", "saved"}} and the
    name of the active profile.
    """

    def __init__(self, root: Path, store_dir: Path, config_path: Path, save_path_fn):
        self.points = RestorePoints(root, store_dir, config_path, save_path_fn)
        self.index_path = Path(root) / "profiles.json"

    def _read(self) -> dict:
        try:
            return json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"active": "", "profiles": {}}

    def _write_index(self, blob: dict) -> None:
        tmp = self.index_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(blob, indent=1), encoding="utf-8")
        os.replace(tmp, self.index_path)
        live = {h for p in blob["profiles"].values() for h in p["files"].values()}
        for b in self.points.blobs.glob("*/*"):
            if b.is_file() and b.name not in live:
                b.unlink(missing_ok=True)

    def names(self) -> list[str]:
        return sorted(self._read()["profiles"], key=str.lower)

    def active(self) -> str:
        return self._read().get("active", "")

    def get(self, name: str) -> dict:
        try:
            return self._read()["profiles"][name]
        except KeyError:
            raise KeyError(f"no profile called {name!r}") from None

    def save(self, name: str, include_save: bool = False) -> None:
        name = name.strip()
        if not name:
            raise ValueError("a profile needs a name")
        files = self.points.snapshot()
        if not include_save:
            files.pop(SAVE, None)
        blob = self._read()
        blob["profiles"][name] = {"files": files, "include_save": bool(include_save),
                                  "saved": time.time()}
        blob["active"] = name
        self._write_index(blob)

    def load(self, name: str) -> None:
        profile = self.get(name)
        self.points.put_back(profile["files"], include_save=profile["include_save"])
        blob = self._read()
        blob["active"] = name
        self._write_index(blob)

    def delete(self, name: str) -> None:
        blob = self._read()
        blob["profiles"].pop(name, None)
        if blob.get("active") == name:
            blob["active"] = ""
        self._write_index(blob)

    def rename(self, old: str, new: str) -> None:
        new = new.strip()
        blob = self._read()
        if not new or new in blob["profiles"]:
            raise ValueError(f"{new!r} is empty or already taken")
        blob["profiles"][new] = blob["profiles"].pop(old)
        if blob.get("active") == old:
            blob["active"] = new
        self._write_index(blob)
