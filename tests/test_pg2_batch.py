"""Batch PG2 import: several players in one run, in a sandbox.

Reads the PG2 install only; the PG1 override pak is redirected to a temp
folder. Run:
    python tests/test_pg2_batch.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    sandbox = tempfile.mkdtemp(prefix="nbapg_pg2batch_")
    real_local = os.environ.get("LOCALAPPDATA", "")
    os.environ["LOCALAPPDATA"] = sandbox

    from nbapg import gamepath, modmanager, pg2, rosteradd, upak

    pg2_root, pg1_root = pg2.resolve_pg2_root(), gamepath.resolve_game_root()
    if pg2_root is None or pg1_root is None:
        print("NBA Playgrounds and/or NBA Playgrounds 2 not found; skipped.")
        return 0
    pak_path = Path(sandbox) / "pg2_batch_test.pak"

    class SandboxManager(modmanager.ModManager):
        @property
        def mod_pak_path(self) -> Path:          # never the game folder
            return pak_path

    real_pak = gamepath.mod_pak_path(pg1_root)
    real_before = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    archive = pg2.PG2Archive(pg2_root)
    mm = SandboxManager(pg1_root)
    try:
        players = pg2.list_players(archive)
        pg2.mark_in_pg1(players, [p.name for p in mm.players()])
        fresh = [p for p in players if not p.in_pg1]
        with_head = [p for p in fresh if p.head_mesh][:2]
        without = [p for p in fresh if not p.head_mesh][:1]
        picked = with_head + without
        check("PG2-only players to pick from", len(with_head) == 2, f"{len(fresh)} new")
        before = mm.added_player_count()
        steps = []
        records, errors = mm.import_pg2_batch(archive, picked,
                                              lambda i, n, name: steps.append(i))
        check("every picked player imported", len(records) == len(picked) and not errors,
              str(errors))
        check("progress reported", steps and steps[-1] == len(picked))
        check("added player count grows", mm.added_player_count() == before + len(picked))
        names = {p.name for p in mm.players()}
        check("they are on the roster", all(p.name in names for p in picked),
              str([p.name for p in picked]))
        listing = rosteradd.read_roster_list(mm.read_effective(rosteradd.DEFAULT_CONTENT_ASSET))
        check("and in the roster list", all(listing.has(rosteradd.package_path_of(r.asset))
                                            for r in records))
        from nbapg import pg2_numbers
        numbered = [r for r, p in zip(records, picked) if pg2_numbers.number_for(p.name)]
        check("players on the number list get their own numbered jersey",
              all(r.added.get("pg2", {}).get("own_jersey") for r in numbered),
              str([r.added.get("pg2", {}).get("own_jersey") for r in numbered]))
        own = [r for r in records if r.added.get("pg2", {}).get("own_head")]
        check("players with a PG2 head got their own", len(own) == len(with_head))
        check("one pak for the whole batch", pak_path.is_file()
              and all(r.asset in upak.read_index(str(pak_path))[1] for r in records))
    finally:
        try:
            mm.close()
        except Exception:
            pass
        os.environ["LOCALAPPDATA"] = real_local
        shutil.rmtree(sandbox, ignore_errors=True)
    real_after = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    check("the real override pak was never touched", real_after == real_before)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
