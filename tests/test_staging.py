"""Staged edits: nothing reaches the game until Save; undo, redo and discard.

Runs against a private mod store (LOCALAPPDATA redirected before import), a
test-only pak name and a copy of the save, so a real install is never touched:

    python tests/test_staging.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_staging_store_")
_REAL_LOCALAPPDATA = os.environ.get("LOCALAPPDATA", "")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gameconfig, gamepath, modmanager, savegame  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZStagingTest_P.pak"
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; skipped.")
        return 0
    real_pak = gamepath.mod_pak_path(root)
    real_before = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)

    real_save = Path(_REAL_LOCALAPPDATA) / savegame.SAVE_DIR / savegame.SAVE_NAME
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_staging_"))
    save = tmp / "NBAPlaygrounds.sav"
    if not real_save.is_file():
        print("No save to copy; skipped.")
        return 0
    shutil.copy2(real_save, save)
    save_bytes = save.read_bytes()

    def open_mm():
        return modmanager.ModManager(root, pak_name=TEST_PAK, save_path=save, staging=True)

    mm = open_mm()
    test_pak = mm.mod_pak_path
    game_ini = gameconfig.user_config_path()
    try:
        check("starts with nothing unsaved", not mm.unsaved, str(mm.pending))

        print("\nedits are staged")
        mm.apply_rules({"FarPointValue": "4"})
        check("rules read back staged", mm.user_rules() == {"FarPointValue": "4"})
        check("the real Game.ini is untouched", not game_ini.exists()
              or "FarPointValue" not in game_ini.read_text())
        mm.apply_sliders(mm.slider_presets()["Rookie"], preset="Rookie")
        check("a slider set does not write the pak", not test_pak.exists())
        uid = mm.save_game().characters[0].character_id
        old_xp = mm.save_game().experience_of(uid)
        new_xp = 600 if old_xp != 600 else 1600
        mm.set_character_experience(uid, new_xp)
        check("XP reads back staged", mm.save_game().experience_of(uid) == new_xp)
        check("the real save is untouched", save.read_bytes() == save_bytes)
        check("all three parts are unsaved", mm.pending == {"pak", "config", "save"},
              str(mm.pending))

        print("\nundo and redo")
        labels = [e["label"] for e in mm.history.entries]
        check("each edit is a history step", len(labels) >= 4, str(labels))
        undone = mm.undo()
        mm.close()
        mm = open_mm()
        check("undo names the edit", undone == "Save file changed", undone)
        check("undo puts the XP back", mm.save_game().experience_of(uid) == old_xp)
        check("the rules edit survives that undo", mm.user_rules() == {"FarPointValue": "4"})
        mm.undo()
        mm.close()
        mm = open_mm()
        check("a second undo drops the sliders", not mm.sliders_active)
        mm.redo()
        mm.redo()
        mm.close()
        mm = open_mm()
        check("redo brings both back", mm.sliders_active
              and mm.save_game().experience_of(uid) == new_xp)
        check("still unsaved after reopening", mm.unsaved, str(mm.pending))

        print("\nsave")
        done = mm.commit()
        check("Save writes all three", set(done) >= {"mod pak", "Game.ini", "save file"},
              str(done))
        check("the pak now exists", test_pak.is_file())
        ok, why = mm.verify_mod_pak()
        check("the pak matches the store", ok, why)
        check("the real Game.ini has the rule", "FarPointValue=4" in game_ini.read_text())
        check("the real save has the XP",
              savegame.load(save).experience_of(uid) == new_xp)
        check("the save was backed up first", bool(mm.save_game_backups()))
        check("nothing unsaved after Save", not mm.unsaved)
        check("a restore point records the Save",
              mm.restore_points.list()[0].label.startswith("Saved"))

        print("\ndiscard")
        mm.apply_rules({"FarPointValue": "5"})
        check("a new edit is unsaved", mm.unsaved)
        mm.discard()
        mm.close()
        mm = open_mm()
        check("discard goes back to the last Save",
              mm.user_rules() == {"FarPointValue": "4"} and not mm.unsaved,
              f"{mm.user_rules()} {mm.pending}")
        check("the real Game.ini kept the saved value", "FarPointValue=4" in game_ini.read_text())

        print("\nundo past a Save")
        mm.undo()
        mm.close()
        mm = open_mm()
        check("stepping back past Save marks it unsaved", mm.unsaved)

        print("\nclosing without saving, and losing the pak")
        mm.discard()
        gordon = next(p.asset for p in mm.players() if p.name == "Aaron Gordon")
        mm.edit_player(gordon, {"DNK": 3}); mm.commit()
        saved = test_pak.read_bytes()
        mm.edit_player(gordon, {"DNK": 4}); mm.close(); mm = open_mm()
        check("an unsaved edit stays out of the pak on reopening",
              test_pak.read_bytes() == saved and mm.unsaved)
        mm.restore_all(); mm.close(); mm = open_mm()
        check("an unsaved Restore all leaves the pak in place", test_pak.read_bytes() == saved)
        mm.discard(); mm.close(); test_pak.unlink(); mm = open_mm()
        check("a lost pak is really rebuilt on opening",
              test_pak.is_file() and mm.verify_mod_pak()[0] and not mm.unsaved,
              f"{test_pak.is_file()} {mm.pending} {mm.startup_notes}")

        print("\nplaying between two Saves")
        def play(xp):
            """The game writes its save, and somebody edits Game.ini."""
            game = savegame.load(save)
            game.set_experience(uid, xp)
            game.write(path=save)
            game_ini.write_text(f"[Mine]\nPlayed={xp}\n", encoding="utf-8")
            return save.read_bytes(), game_ini.read_bytes()

        def kept(now):
            return (save.read_bytes(), game_ini.read_bytes()) == now
        mm.close()
        now = play(2100)
        script = modmanager.ModManager(root, pak_name=TEST_PAK, save_path=save)
        script.edit_player(gordon, {"DNK": 5}); script.close()
        mm = open_mm()
        check("a mod changed outside the app leaves only the pak unsaved",
              mm.pending == {"pak"}, str(mm.pending))
        check("saving keeps the newer save and Game.ini",
              mm.commit() == ["mod pak"] and kept(now))
        mm.edit_player(gordon, {"DNK": 6}); mm.commit(); mm.close()
        now = play(2200)
        mm = open_mm()
        check("playing is not an unsaved edit", not mm.unsaved, str(mm.pending))
        now = play(2300)                    # with the app open this time
        mm.undo(); mm.close(); mm = open_mm()
        check("undoing a player edit leaves only the pak unsaved",
              mm.pending == {"pak"}, str(mm.pending))
        check("saving the undo keeps the newer save and Game.ini",
              mm.commit() == ["mod pak"] and kept(now))
        now = play(2400)
        mm.apply_rules({"FarPointValue": "5"}); mm.commit()
        text = game_ini.read_text(encoding="utf-8")
        check("a new rule is added to the newer Game.ini",
              "Played=2400" in text and "FarPointValue=5" in text
              and save.read_bytes() == now[0], text)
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
