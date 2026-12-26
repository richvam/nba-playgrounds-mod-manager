"""Taking a removed player out of the PG2 save, and what is known of PG1's.

Works on a save made here, and on a copy of the real PG2 save when there is one.

    python tests/test_save_remove.py
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import pg2save, savegame  # noqa: E402
from nbapg.pg2save import _entry, _tag  # noqa: E402
from test_savegame import synthetic_save  # noqa: E402

text = savegame._fstring_bytes
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def structs(name: str, kind: str, items: list[bytes]) -> bytes:
    body = b"".join(items)
    return _tag(name, "ArrayProperty", struct.pack("<i", len(items)) + text(name)
                + text("StructProperty") + struct.pack("<q", len(body)) + text(kind)
                + b"\0" * 17 + body, text("StructProperty"))


def strings(name: str, kind: str, values: list[str]) -> bytes:
    front = b"\0" * 4 if kind == "SetProperty" else b""
    return _tag(name, kind, front + struct.pack("<i", len(values))
                + b"".join(map(text, values)), text("StrProperty"))


def struct_tag(name: str, kind: str, value: bytes) -> bytes:
    return _tag(name, "StructProperty", value, text(kind) + b"\0" * 16)


def make(owned: list[str], new=(), opponents=(), stats=(), other: str = "") -> bytes:
    end = text("None")
    season = (structs("Matches", "Match", [strings("Opponents", "ArrayProperty", list(pair)) + end
                                           for pair in opponents])
              + structs("CharacterStats", "Stats",
                        [_tag("UID", "StrProperty", text(i)) + end for i in stats])
              + (_tag("Mystery", "StrProperty", text(other)) if other else b"") + end)
    data = (_tag("UserExp", "IntProperty", struct.pack("<i", 7))
            + structs("Seasons", "Season", [season])
            + structs("UnlockedCharacters", "NB2UnlockedCharacter",
                      [_entry(i, "Name " + i, "CoreGame") for i in owned])
            + strings("NewCharacterIDs", "SetProperty", list(new)) + end)
    body = (b"GVAS" + struct.pack("<iiHHHI", 2, 516, 4, 20, 0, 0) + text("++UE4") + struct.pack("<ii", 3, 0)
            + text("Save") + struct_tag("Data", "NB2LocalData", data)
            + _tag("Version", "IntProperty", struct.pack("<i", 1)) + end + b"\0" * 4)
    return hashlib.sha1(body).digest() + struct.pack("<i", len(body)) + body


def main() -> int:
    a, b, c, gone = "01CH0001", "01CH0002", "01CH0003", "01CH0611"
    print("PG2, a save made here")
    save = pg2save.PG2Save(make([a, gone, b, c], [gone, b], [(a, gone), (b, c)], [gone, a]))
    check("the save names him", save.names_player(gone) and save.digest_ok)
    check("one player removed", save.remove([gone, "01CH0999"]) == 1)
    check("the result is exactly a save without him, a stand-in in his match",
          save.to_bytes() == make([a, b, c], [b], [(a, b), (b, c)], [a]))
    check("its checksum is right", pg2save.PG2Save(save.to_bytes()).digest_ok)
    check("nobody to remove changes nothing",
          save.remove(["01CH0999"]) == 0 and save.remove([]) == 0)

    before = make([a, b], [b])
    save = pg2save.PG2Save(before)
    save.unlock([(gone, "Test", "CoreGame")])
    save.remove([gone])
    check("adding then removing gives the same bytes", save.to_bytes() == before)

    for name, data in (("named in an unknown place", make([a, gone], other=gone)),
                       ("no stand-in left", make([gone], opponents=[(gone, a)]))):
        save = pg2save.PG2Save(data)
        try:
            save.remove([gone])
            check(f"{name}: refused", False)
        except savegame.SaveError:
            check(f"{name}: refused, save as it was",
                  save.to_bytes() == data and gone in save.by_id and not save.dirty)

    real = pg2save.find_save()
    if real:
        print("PG2, a copy of the real save")
        data = real.read_bytes()
        save = pg2save.PG2Save(data)
        first = save.characters[0].character_id
        count = len(save.characters)
        check("a player goes", save.remove([first]) == 1 and len(save.characters) == count - 1
              and not pg2save.PG2Save(save.to_bytes()).names_player(first))

    print("PG1")
    save = savegame.SaveFile(synthetic_save([("C391", "Jim Jackson", 0)]))
    check("a named player is found", save.names_player("C391") and not save.names_player("C392"))

    print(f"\n{len(FAILURES)} failed" if FAILURES else "\nAll passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
