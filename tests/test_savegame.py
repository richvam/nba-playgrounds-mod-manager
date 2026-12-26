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

from nbapg import gamepath, savegame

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


def check_unlock() -> None:
    print("\nunlocking a character")
    entries = [("C001", "Alpha Player", 0), ("C002", "Beta Player", 700)]
    save = savegame.SaveFile(synthetic_save(entries))
    check("an already listed character is not added twice",
          not save.unlock_character("C001", "Alpha Player"))
    check("a new character is appended", save.unlock_character("C388", "Michael Jordan"))
    again = savegame.SaveFile(bytes(save.data))
    check("the grown save re-reads with every size field fixed",
          [c.character_id for c in again.characters] == ["C001", "C002", "C388"])
    check("the new entry has 0 XP and the old XP is kept",
          again.experience_of("C388") == 0 and again.experience_of("C002") == 700)
    check("properties after the array still parse",
          again.player_experience == 1234
          and any(p.name == "SaveDataHash" for p in again._props))
    check("XP of the new entry is editable", save.set_experience("C388", 600)
          and savegame.SaveFile(bytes(save.data)).experience_of("C388") == 600)

    real = savegame.find_save()
    if real is not None:
        data = real.read_bytes()
        template = savegame._element_bytes("C388", "Michael Jordan",
                                           savegame.DEFAULT_BLOODLINE)
        if b"Michael Jordan" in data:
            # The template starts at 0 XP; a played save has moved on since.
            xp = savegame.SaveFile(data).experience_of("C388") or 0
            marker = savegame._tag(savegame.EXPERIENCE, "IntProperty", struct.pack("<i", 0))
            template = template.replace(
                marker, savegame._tag(savegame.EXPERIENCE, "IntProperty", struct.pack("<i", xp)))
            check("the entry is byte-identical to one the game wrote",
                  template in data, f"XP {xp}")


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

    # Anything but what this character already has - a save from someone who
    # has used "Max all players' XP" is already sitting at the gold total.
    sample = save.characters[0]
    target = 1600 if sample.experience != 1600 else 123
    save.set_experience(sample.character_id, target)
    save.write(backup_dir=tmp / "backups")
    check("a backup was taken",
          len(list((tmp / "backups").glob("*.sav"))) == 1)
    check("the backup is the file that was there",
          next((tmp / "backups").glob("*.sav")).read_bytes() == original)

    again = savegame.load(copy)
    check("the edit is in the file", again.experience_of(sample.character_id) == target)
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


def check_save_choice(tmp: Path) -> None:
    """A save anywhere on disk can be edited, and the choice is remembered."""
    print("\nchoosing which save file to edit")
    profile = tmp / "choice" / "profile"
    (profile / savegame.SAVE_DIR).mkdir(parents=True)
    default = profile / savegame.SAVE_DIR / savegame.SAVE_NAME
    default.write_bytes(synthetic_save([("C001", "One", 0)]))

    elsewhere = tmp / "choice" / "from another PC"
    elsewhere.mkdir(parents=True)
    other = elsewhere / "NBAPlaygrounds.sav"
    other.write_bytes(synthetic_save([("C001", "One", 5), ("C002", "Two", 5)]))

    not_a_save = tmp / "choice" / "notes.txt"
    not_a_save.write_text("hello", encoding="utf-8")

    check("a save is recognised by its magic", savegame.looks_like_save(other))
    check("anything else is not", not savegame.looks_like_save(not_a_save))
    check("a missing file is not", not savegame.looks_like_save(tmp / "nope.sav"))

    save = savegame.load(other)
    check("a save outside the profile loads", len(save) == 2, f"{len(save)} characters")
    check("it knows where it came from", save.path == other)

    save.set_all_experience(1600)
    save.write(backup_dir=tmp / "choice" / "backups")
    check("the chosen save is the one written",
          savegame.load(other).characters[0].experience == 1600)
    check("the default save is left alone",
          savegame.load(default).characters[0].experience == 0)
    check("its backup went to the app's folder",
          len(list((tmp / "choice" / "backups").glob("*.sav"))) == 1)

    missing = savegame.load(other).path
    other.unlink()
    try:
        savegame.load(missing)
        check("a save that has gone is reported", False)
    except savegame.SaveError as exc:
        check("a save that has gone is reported", "no longer there" in str(exc),
              str(exc).splitlines()[0])

    # The choice is stored in the app's config, which follows LOCALAPPDATA.
    old = os.environ.get("LOCALAPPDATA")
    os.environ["LOCALAPPDATA"] = str(tmp / "choice" / "appdata")
    try:
        check("nothing is remembered to begin with",
              gamepath.remembered_save_path() is None)
        gamepath.remember_save_path(default)
        check("the chosen save is remembered across runs",
              gamepath.remembered_save_path() == default.resolve(),
              str(gamepath.remembered_save_path()))
        gamepath.remember_save_path(None)
        check("clearing it goes back to the default",
              gamepath.remembered_save_path() is None)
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
        check_unlock()
        check_save_choice(tmp)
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
