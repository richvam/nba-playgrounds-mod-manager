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
        data = path.read_bytes()
        digest = hashlib.sha1(data).hexdigest()
        target = self.blobs / digest[:2] / digest
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        return digest

    def capture(self, label: str) -> RestorePoint | None:
        """Snapshot now. None when nothing changed since the newest point."""
        files = {key: self._put(path) for key, path in self._current_files().items()}
        points = self.list()
        if points and points[0].files == files:
            return None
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
        for key, digest in point.files.items():
            if not (self.blobs / digest[:2] / digest).is_file():
                raise FileNotFoundError(f"restore point {point_id} is missing {key}")

        # The store: drop files the point does not have, write back the rest.
        wanted = {k[len(STORE) + 1:]: h for k, h in point.files.items()
                  if k.startswith(STORE + "/")}
        for key, path in self._current_files().items():
            if key.startswith(STORE + "/") and key[len(STORE) + 1:] not in wanted:
                path.unlink(missing_ok=True)
        for rel, digest in wanted.items():
            self._write(self.store_dir / rel, digest)

        if CONFIG in point.files:
            self._write(self.config_path, point.files[CONFIG])
        elif self.config_path.is_file():
            self.config_path.write_bytes(b"")
        save = self.save_path_fn()
        if include_save and SAVE in point.files and save:
            self._write(Path(save), point.files[SAVE])
        return point

    def _write(self, target: Path, digest: str) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".restore.tmp")
        shutil.copyfile(self.blobs / digest[:2] / digest, tmp)
        os.replace(tmp, target)
