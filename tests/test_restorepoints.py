"""Restore points, entirely inside a temporary folder.

    python tests/test_restorepoints.py
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nbapg.restorepoints import RestorePoints  # noqa: E402

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        store, config, save = tmp / "mods", tmp / "Game.ini", tmp / "x.sav"
        (store / "files").mkdir(parents=True)
        (store / "backups").mkdir()
        (store / "files" / "a.uasset").write_bytes(b"A1")
        (store / "mods.json").write_text("{}")
        (store / "backups" / "ignored.bin").write_bytes(b"zzz")
        config.write_text("[x]\nk=1\n")
        save.write_bytes(b"SAVE1")
        rp = RestorePoints(tmp / "rp", store, config, lambda: save)

        first = rp.capture("start")
        check("a first point is taken", first is not None)
        check("backups/ is left out", not any("backups" in k for k in first.files))
        check("an unchanged state is not kept twice", rp.capture("again") is None)

        (store / "files" / "a.uasset").write_bytes(b"A2")
        (store / "files" / "b.uasset").write_bytes(b"B")
        config.write_text("[x]\nk=2\n")
        save.write_bytes(b"SAVE2")
        second = rp.capture("changed")
        check("a change makes a new point", second is not None and len(rp.list()) == 2)
        check("newest first", rp.list()[0].id == second.id)
        blobs = sum(1 for _ in (tmp / "rp" / "blobs").glob("*/*"))
        check("unchanged files are stored once", blobs == 8, f"{blobs} blobs")

        rp.restore(first.id, include_save=False)
        check("files come back", (store / "files" / "a.uasset").read_bytes() == b"A1")
        check("files added since are removed", not (store / "files" / "b.uasset").exists())
        check("Game.ini comes back", config.read_text() == "[x]\nk=1\n")
        check("the save is kept when asked", save.read_bytes() == b"SAVE2")
        check("backups/ is untouched", (store / "backups" / "ignored.bin").exists())
        rp.restore(first.id)
        check("the save comes back too", save.read_bytes() == b"SAVE1")
        rp.restore(second.id)
        check("and forward again", (store / "files" / "b.uasset").read_bytes() == b"B"
              and save.read_bytes() == b"SAVE2")

        for i in range(5):
            (store / "files" / "a.uasset").write_bytes(f"N{i}".encode())
            rp.capture(f"n{i}")
        rp.prune(keep=3)
        check("pruning keeps the newest", len(rp.list()) == 3)
        live = {h for p in rp.list() for h in p.files.values()}
        left = {b.name for b in (tmp / "rp" / "blobs").glob("*/*")}
        check("pruning drops unreferenced blobs", left == live)

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
