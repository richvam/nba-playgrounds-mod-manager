"""Profiles: save, switch, and the guard against dropping a played player.

Private store (LOCALAPPDATA redirected before import), a test-only pak name
and a copy of the save, so a real install is never touched:

    python tests/test_profiles.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_profiles_store_")
_REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from nbapg import gamepath, modmanager, savegame  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZProfileTest_P.pak"
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    real_save = Path(_REAL_LOCALAPPDATA) / savegame.SAVE_DIR / savegame.SAVE_NAME
    if root is None or not real_save.is_file():
        print("game or save not found; skipped.")
        return 0
    real_pak = gamepath.mod_pak_path(root)
    real_before = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_profiles_"))
    save = tmp / "NBAPlaygrounds.sav"
    shutil.copy2(real_save, save)

    def open_mm():
        return modmanager.ModManager(root, pak_name=TEST_PAK, save_path=save, staging=True)

    mm = open_mm()
    test_pak = mm.mod_pak_path
    try:
        print("two setups")
        mm.save_profile("Stock")
        check("a first profile is saved and active", mm.profiles.active() == "Stock")
        texture = next(t.asset for t in mm.textures() if t.name == "Basketball_Ball_02_D")
        png = tmp / "ball.png"
        Image.new("RGBA", (64, 64), (20, 200, 30, 255)).save(png)
        mm.import_image(texture, png, apply=False)
        mm.apply_rules({"FarPointValue": "4"})
        try:
            mm.save_profile("Green ball")
            check("saving a profile with unsaved changes is refused", False)
        except modmanager.ModManagerError:
            check("saving a profile with unsaved changes is refused", True)
        mm.commit()
        mm.save_profile("Green ball")
        check("both profiles are listed", mm.profiles.names() == ["Green ball", "Stock"],
              str(mm.profiles.names()))

        print("\nswitching")
        mm.switch_profile("Stock")
        mm.close()
        mm = open_mm()
        check("Stock has no mods", mm.mod_count == 0 and not mm.user_rules())
        check("the pak follows (removed)", not test_pak.exists())
        check("nothing is left unsaved", not mm.unsaved, str(mm.pending))
        check("Stock is active", mm.profiles.active() == "Stock")
        mm.switch_profile("Green ball")
        mm.close()
        mm = open_mm()
        check("Green ball brings the texture back", texture in mm.modded_assets())
        check("and the rules", mm.user_rules() == {"FarPointValue": "4"})
        check("and the pak", test_pak.is_file() and mm.verify_mod_pak()[0])

        print("\nthe played-player guard")
        donor = next(p for p in mm.players() if p.name.startswith("Aaron")).asset
        record = mm.add_player(donor, "Test", "Player", apply=False)
        uid = record.added["uid"]
        mm.commit()
        played = mm.save_game()
        played.unlock_character(uid, "Test Player")
        mm.write_save_game()
        mm.commit()
        def left_behind(m) -> bool:
            return [r.is_placeholder for r in m._mods.values()
                    if r.added.get("uid") == uid] == [True]

        mm.save_profile("With player", include_save=True)
        mm.switch_profile("Stock")
        mm.close()
        mm = open_mm()
        check("switching away from a played added player leaves a placeholder",
              left_behind(mm) and not mm.added_players())
        mm.switch_profile("With player")
        mm.close()
        mm = open_mm()
        check("and switching back brings him back",
              [p.name for p in mm.added_players()] == ["Test Player"])
        check("a profile can carry its own save",
              mm.profiles.get("With player")["include_save"])
        points = [p for p in mm.restore_points.list() if p.label.startswith("Saved")]
        if points:
            mm.go_back_to(points[-1].id, include_save=False)
            mm.close()
            mm = open_mm()
            check("going back past the player leaves one too", left_behind(mm))
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.restore_rules()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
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
