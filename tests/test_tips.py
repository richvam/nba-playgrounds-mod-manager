"""Loading tips: edit, layer with other NBDefaultContent mods, packs - in a sandbox.

    python tests/test_tips.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_tips_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, tips  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZTipsTest_P.pak"
CONTENT = rosteradd.DEFAULT_CONTENT_ASSET
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("game not found; skipped.")
        return 0
    real_pak = gamepath.mod_pak_path(root)
    real_before = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_tips_"))
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    try:
        print("read")
        shipped = mm.shipped_tips()
        check("thirty shipped tips", len(shipped) == 30 and all(shipped))
        check("nothing changed yet", mm.loading_tips() == shipped and not mm.tip_edits())

        print("\nedit")
        n = mm.set_loading_tips({0: "  Dunk   early, dunk often.  ", 5: shipped[5]})
        check("an unchanged tip is dropped, spaces tidied",
              n == 1 and mm.tip_edits() == {0: "Dunk early, dunk often."}, str(mm.tip_edits()))
        built = tips.read_tips(mm.read_effective(CONTENT))
        check("the built package carries it",
              built[0] == "Dunk early, dunk often." and built[1:] == shipped[1:])
        for bad in ({0: ""}, {30: "x"}, {1: "x" * (tips.MAX_LENGTH + 1)}):
            try:
                mm.set_loading_tips(bad)
                check(f"refuses {list(bad)[0]}", False)
            except modmanager.ModManagerError:
                pass
        check("bad edits are refused and leave the good one", mm.tip_edits() == {0: "Dunk early, dunk often."})

        print("\nlayering")
        mm.apply_campaign({}, apply=False)
        roster_count = rosteradd.read_roster_list(mm.read_effective(CONTENT)).count
        check("the roster list is untouched", roster_count == 351 + len(mm.added_assets()),
              str(roster_count))
        mm.commit()
        names = __import__("nbapg.upak", fromlist=["x"]).read_index(str(mm.mod_pak_path))[1]
        check("NBDefaultContent is in the pak", CONTENT in names)

        print("\npacks")
        path = tmp / "tips.pgmod"
        pack = modpack.export(mm, path, "Tips")
        check("tips are exported", any(e.kind == "tips" for e in pack.entries))
        mm.set_loading_tips({})
        check("clearing removes the NBDefaultContent mod", CONTENT not in mm.modded_assets())
        mm.set_loading_tips({2: "Mine."})
        conflicts = modpack.conflicts(mm, modpack.read(path))
        check("a pack over other tips offers a merge",
              any(c.entry.kind == "tips" and c.mergeable for c in conflicts))
        done, problems = modpack.install(mm, modpack.read(path), work_dir=tmp / "x",
                                         choices={"tips": modpack.MERGE})
        check("merge keeps both", not problems and mm.tip_edits() == {
            0: "Dunk early, dunk often.", 2: "Mine."}, f"{problems} {mm.tip_edits()}")
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        test_pak = gamepath.mod_pak_path(root).with_name(TEST_PAK)
        if test_pak.exists():
            test_pak.unlink()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(_STORE, ignore_errors=True)

    real_after = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    check("the real override pak was never touched", real_after == real_before)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
