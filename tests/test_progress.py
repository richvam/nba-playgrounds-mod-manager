"""Tournament progress in the save: read, reset, complete - on a copy of the save.

    python tests/test_progress.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
_STORE = tempfile.mkdtemp(prefix="nbapg_progress_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, tips  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZProgressTest_P.pak"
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
    from nbapg import savegame
    real_save = Path(_REAL_LOCALAPPDATA) / savegame.SAVE_DIR / savegame.SAVE_NAME
    if not real_save.is_file():
        print("No save to copy; skipped.")
        return 0
    real_hash = real_save.read_bytes()
    save = tmp / "NBAPlaygrounds.sav"
    shutil.copy2(real_save, save)
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, save_path=save, staging=True)
    try:
        rows = mm.tournament_progress()
        check("13 tournaments with 4 rounds", len(rows) == 13
              and all(len(r["rounds"]) == 4 for r in rows))
        name = rows[-1]["tournament"]
        mm.set_tournament_progress([name], "reset")
        mm.commit()
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK, save_path=save, staging=True)
        r = next(x for x in mm.tournament_progress() if x["tournament"] == name)
        check("reset is saved", r["challenges"] == 0 and not r["Finished"]
              and r["rounds"][0]["Unlocked"] and not r["rounds"][1]["Unlocked"], str(r))
        check("same file size", save.stat().st_size == len(real_hash))
        others = [x for x in mm.tournament_progress() if x["tournament"] != name]
        check("other tournaments untouched",
              others == [x for x in rows if x["tournament"] != name])
        mm.set_tournament_progress([name], "complete")
        mm.commit()
        r = next(x for x in mm.tournament_progress() if x["tournament"] == name)
        check("complete marks every round", r["challenges"] == 4 and r["Finished"]
              and all(x["Played"] for x in r["rounds"]))
        print("fresh start")
        mm.fresh_start_campaign()
        rows2 = mm.tournament_progress()
        check("first open, the rest locked, nothing played",
              rows2[0]["Unlocked"] and rows2[0]["rounds"][0]["Unlocked"]
              and not any(r["Unlocked"] for r in rows2[1:])
              and not any(x["Played"] or x["ChallengeDone"] for r in rows2 for x in r["rounds"]))
        mm.commit()
        print("game writes the save after a Save")
        mm.close()
        changed = savegame.load(save)
        changed.set_tournament_progress(name, "reset")
        changed.write(save)          # as if the game had played since
        mm = modmanager.ModManager(root, pak_name=TEST_PAK, save_path=save, staging=True)
        r = next(x for x in mm.tournament_progress() if x["tournament"] == name)
        check("the app reads the newer real save, not its old staged copy",
              r["challenges"] == 0, str(r["challenges"]))
        try:
            mm.set_tournament_progress(["Atlantis"], "reset")
            check("an unknown tournament is refused", False)
        except modmanager.ModManagerError:
            check("an unknown tournament is refused", True)
    finally:
        try:
            mm.close()
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(_STORE, ignore_errors=True)
    check("the real save was never touched", real_save.read_bytes() == real_hash)
    real_after = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    check("the real override pak was never touched", real_after == real_before)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
