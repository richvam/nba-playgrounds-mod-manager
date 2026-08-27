"""Save game parsing and XP editing.

The real save is never touched: it is copied into a temporary LOCALAPPDATA and
every check runs against that copy. Run:
    python tests/test_savegame.py

Without a real save the parser is still exercised against a synthesised one,
so this passes on a machine that has never run the game.
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import savegame

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


# --------------------------------------------------------------------------
# a save built by hand, so the parser is tested without a real one
# --------------------------------------------------------------------------

def fstring(text: str) -> bytes:
    raw = text.encode("ascii") + b"\x00"
    return struct.pack("<i", len(raw)) + raw


def prop(name: str, type_name: str, tag: bytes, value: bytes) -> bytes:
    return (fstring(name) + fstring(type_name) + struct.pack("<q", len(value))
            + tag + b"\x00" + value)


def int_prop(name: str, value: int) -> bytes:
    return prop(name, "IntProperty", b"", struct.pack("<i", value))


def str_prop(name: str, text: str) -> bytes:
    return prop(name, "StrProperty", b"", fstring(text))


def character(uid: str, name: str, experience: int) -> bytes:
    return (str_prop("CharacterID", uid) + str_prop("CharacterName", name)
            + int_prop("Experience", experience) + fstring("None"))


def synthetic_save(entries, player_experience: int = 1234) -> bytes:
    body = b"".join(character(*e) for e in entries)
    inner = (struct.pack("<i", len(entries))
             + fstring("UnlockedCharacters") + fstring("StructProperty")
             + struct.pack("<q", len(body)) + fstring("NBUnlockedCharacter")
             + b"\x00" * 16 + b"\x00" + body)
    array = (fstring("UnlockedCharacters") + fstring("ArrayProperty")
             + struct.pack("<q", len(inner)) + fstring("StructProperty")
             + b"\x00" + inner)
    progression = array + int_prop("PlayerExperience", player_experience) + fstring("None")
    data = (fstring("ProgressionData") + fstring("StructProperty")
            + struct.pack("<q", len(progression)) + fstring("ProgressionData")
            + b"\x00" * 16 + b"\x00" + progression)
    outer = data + fstring("None")
    top = (fstring("Data") + fstring("StructProperty") + struct.pack("<q", len(outer))
           + fstring("SaveData") + b"\x00" * 16 + b"\x00" + outer)
    # a native struct in the middle, which is raw bytes rather than properties
    top += prop("SaveDataHash", "StructProperty", fstring("Guid") + b"\x00" * 16,
                bytes(range(16)))
    top += fstring("None")

    header = (b"GVAS" + struct.pack("<i", 2) + struct.pack("<i", 508)
              + struct.pack("<HHHI", 4, 14, 3, 0) + fstring("++UE4+Release-4.14")
              + struct.pack("<i", 3) + struct.pack("<i", 0) + fstring("NBGameSaveData"))
    return header + top


def check_synthetic() -> None:
    print("\na save built from scratch")
    entries = [("C001", "Alpha Player", 0), ("C002", "Beta Player", 700),
               ("C003", "Gamma Player", 1600)]
    save = savegame.SaveFile(synthetic_save(entries))
    check("every character is found", len(save) == 3, f"{len(save)} found")
    check("ids, names and XP decode",
          [(c.character_id, c.name, c.experience) for c in save.characters]
          == entries)
    check("the user's own XP decodes", save.player_experience == 1234,
          str(save.player_experience))
    check("levels follow the thresholds",
          [c.level() for c in save.characters] == [1, 2, 3])

    check("setting XP reports the change", save.set_experience("C001", 600))
    check("setting the same XP again is a no-op", not save.set_experience("C001", 600))
    check("unknown characters are refused", not save.set_experience("C999", 10))
    check("XP reads back", save.experience_of("C001") == 600)

    before = len(save.data)
    changed = save.set_all_experience(1600)
    check("maxing changes only what is not already maxed", changed == 2, str(changed))
    check("the file never changes length", len(save.data) == before)
    round_trip = savegame.SaveFile(bytes(save.data))
    check("the patched save re-reads",
          [c.experience for c in round_trip.characters] == [1600, 1600, 1600])
    check("the user's XP survives an edit elsewhere",
          round_trip.player_experience == 1234)
    check("the user's XP is editable too",
          save.set_player_experience(50280)
          and savegame.SaveFile(bytes(save.data)).player_experience == 50280)


def check_levels() -> None:
    print("\nbronze, silver and gold")
    t = savegame.DEFAULT_LEVEL_XP
    check("thresholds are 0 / 600 / 1600", t == (0, 600, 1600), str(t))
    check("XP below silver is bronze", savegame.level_of(599, t) == 1)
    check("silver starts exactly at its threshold", savegame.level_of(600, t) == 2)
    check("gold starts exactly at its threshold", savegame.level_of(1600, t) == 3)
    check("XP beyond gold stays gold", savegame.level_of(999999, t) == 3)
    check("level names read out", [savegame.level_name(i) for i in (1, 2, 3)]
          == ["Bronze", "Silver", "Gold"])
    check("the gap to the next level is described",
          savegame.describe_level(200, t) == "Bronze - 400 XP to Silver",
          savegame.describe_level(200, t))
    check("gold is described as the maximum",
          savegame.describe_level(1600, t) == "Gold (max)")
    check("the game's own thresholds win over the fallbacks",
          savegame.level_thresholds(500, 1200) == (0, 500, 1200))


def check_real_save(tmp: Path) -> None:
    """Copy the user's save into a temporary profile and edit it there."""
    real = savegame.find_save()
    print("\nthe installed save file")
    if real is None:
        print("  no save file on this machine; skipped")
        return

    profile = tmp / "profile"
    folder = profile / savegame.SAVE_DIR
    folder.mkdir(parents=True)
    copy = folder / savegame.SAVE_NAME
    shutil.copy2(real, copy)
    original = copy.read_bytes()

    save = savegame.load(copy)
    check("the real save parses", len(save) > 0, f"{len(save)} characters")
    check("every character has an id", all(c.character_id for c in save.characters))
    check("ids look like the assets' UID",
          all(c.character_id.startswith("C") for c in save.characters))

    sample = save.characters[0]
    save.set_experience(sample.character_id, 1600)
    save.write(backup_dir=tmp / "backups")
    check("a backup was taken",
          len(list((tmp / "backups").glob("*.sav"))) == 1)
    check("the backup is the file that was there",
          next((tmp / "backups").glob("*.sav")).read_bytes() == original)

    again = savegame.load(copy)
    check("the edit is in the file", again.experience_of(sample.character_id) == 1600)
    check("the file is the same size", copy.stat().st_size == len(original))
    differing = sum(a != b for a, b in zip(original, copy.read_bytes()))
    check("only that one integer changed", 0 < differing <= 4, f"{differing} bytes")

    maxed = again.set_all_experience(1600)
    again.write()
    final = savegame.load(copy)
    check("every character can be maxed at once",
          all(c.experience == 1600 for c in final.characters), f"{maxed} changed")

    # the save is found through LOCALAPPDATA, which is how the app locates it
    old = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = str(profile)
    try:
        check("the save is found in the user's profile", savegame.find_save() == copy,
              str(savegame.find_save()))
    finally:
        if old is None:
            os.environ.pop("LOCALAPPDATA", None)
        else:
            os.environ["LOCALAPPDATA"] = old


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="nbapg-save-"))
    try:
        check_levels()
        check_synthetic()
        check_real_save(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
