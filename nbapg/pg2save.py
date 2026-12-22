"""NBA Playgrounds 2 save file: player XP, and what each player record holds.

    %LOCALAPPDATA%/NBAPlaygrounds2/Saved/SaveGames/NBA2KPlaygrounds2.sav

Layout:

    20 bytes   SHA-1 of the rest after the length (plain, unsalted)
    int32      length of the rest
    GVAS ...   a UE 4.20 save: `Data` (NB2LocalData), `Version`

`Data.UnlockedCharacters` has one NB2UnlockedCharacter per owned player:
`CharacterID` (the blueprint's `ItemID`, "01CH0104"), `CharacterName`,
`Experience`, `FromBloodlines` (what granted him), `VanityItemsConfigured` and
`ChallengesCompleted`. Ratings are not stored; the game adds level and
challenge bonuses to the blueprint's base values.

Two edits are offered. An owned player's `Experience` is patched in place.
`unlock` adds players, each marked with the free content he belongs to, exactly
as the game marks one found in a card pack; `DLCUnlockRoster`, which stands for
the paid roster unlock, is refused. Currency, purchases and the user's own
level (which pays out coins) are deliberately left alone. The game also keeps
an online profile, which may overwrite a local edit.
"""

from __future__ import annotations

import hashlib
import os
import struct
from dataclasses import dataclass
from pathlib import Path

from . import savegame
from .savegame import SaveError

SAVE_DIR = "NBAPlaygrounds2/Saved/SaveGames"
SAVE_NAME = "NBA2KPlaygrounds2.sav"
HEADER = 24                    # digest + length
BLOODLINE = "EItemBloodline::"

LEVEL_NAMES = savegame.LEVEL_NAMES
# DefaultContentProgression.ExperienceToLevelUpCharacter: (silver, gold) by
# rarity. Read as totals, like PG1's; the asset does not say.
LEVEL_XP = {"Common": (600, 900), "Epic": (900, 1300), "Legendary": (1300, 1800)}


@dataclass
class Character:
    character_id: str
    name: str
    experience: int
    bloodlines: tuple
    challenges: tuple
    offset: int                # of the XP int32, in the whole file


def is_free(bloodline: str) -> bool:
    """Content every copy of the game has, as opposed to a DLC's."""
    return bloodline == "CoreGame" or bloodline.startswith("FreeContentUpdate")


def _entry(character_id: str, name: str, bloodline: str) -> bytes:
    """One NB2UnlockedCharacter, byte for byte as the game writes a new one."""
    text = savegame._fstring_bytes

    def tag(name, kind, value, extra=b""):
        return text(name) + text(kind) + struct.pack("<q", len(value)) + extra + b"\0" + value

    none = struct.pack("<i", 0)
    return (tag("CharacterID", "StrProperty", text(character_id))
            + tag("CharacterName", "StrProperty", text(name))
            + tag("Experience", "IntProperty", none)
            + tag("FromBloodlines", "ArrayProperty",
                  struct.pack("<i", 1) + text(BLOODLINE + bloodline), text("EnumProperty"))
            + tag("VanityItemsConfigured", "ArrayProperty", none, text("StrProperty"))
            + tag("ChallengesCompleted", "ArrayProperty", none, text("EnumProperty"))
            + text("None"))


def level_of(experience: int, rarity: str = "Common") -> int:
    """1 bronze, 2 silver, 3 gold."""
    return 1 + sum(experience >= need for need in LEVEL_XP.get(rarity, LEVEL_XP["Common"]))


class PG2Save:
    def __init__(self, data: bytes, path: str | os.PathLike | None = None):
        self.path = Path(path) if path else None
        self.data = bytearray(data)
        if data[HEADER:HEADER + 4] != savegame.GVAS_MAGIC:
            raise SaveError("not an NBA Playgrounds 2 save file")
        self.digest_ok = (struct.unpack_from("<i", data, 20)[0] == len(data) - HEADER
                          and hashlib.sha1(data[HEADER:]).digest() == data[:20])
        self.dirty = False
        self._parse(bytes(data))

    def _parse(self, body: bytes) -> None:
        self.characters: list[Character] = []
        self.user_experience = 0
        # Where `unlock` puts entries, and every int64 size around that place.
        self._list_at = self._list_end = 0
        self._list_sizes: tuple = ()
        # The GVAS header helper reads from the start of its input.
        start = HEADER + savegame._read_header(body[HEADER:])
        try:
            top, _ = self._tags(body, start)
            for name, _, extra, at, _, size_at in top:
                if name == "Data" and extra == "NB2LocalData":
                    self._read_data(body, at, size_at)
        except (struct.error, IndexError) as exc:
            raise SaveError(f"the save could not be read: {exc}") from exc
        self.by_id = {c.character_id: c for c in self.characters}

    @staticmethod
    def _tags(d: bytes, p: int) -> tuple[list[tuple], int]:
        """(name, type, extra, value offset, size, offset of the size) up to `None`."""
        text, out = savegame._fstring, []
        while True:
            name, used = text(d, p)
            p += used
            if name in ("None", ""):
                return out, p
            kind, used = text(d, p)
            p += used
            size, size_at = struct.unpack_from("<i", d, p)[0], p
            p += 8
            extra = ""
            if kind == "StructProperty":
                extra, used = text(d, p)
                p += used + 16
            elif kind in ("ArrayProperty", "SetProperty", "ByteProperty", "EnumProperty"):
                extra, used = text(d, p)
                p += used
            elif kind == "MapProperty":
                p += text(d, p)[1]
                p += text(d, p)[1]
            elif kind == "BoolProperty":
                p += 1
            p += 17 if d[p] else 1
            if size < 0 or p + size > len(d):
                raise SaveError(f"{name} runs past the end of the save")
            out.append((name, kind, extra, p, size, size_at))
            p += size

    def _read_data(self, d: bytes, at: int, data_size_at: int) -> None:
        text = savegame._fstring

        def strings(at):
            out, p = [], at + 4
            for _ in range(struct.unpack_from("<i", d, at)[0]):
                value, used = text(d, p)
                p += used
                out.append(value.rsplit("::", 1)[-1])
            return tuple(out)

        for name, kind, extra, p, size, size_at in self._tags(d, at)[0]:
            if name == "UserExp" and kind == "IntProperty":
                self.user_experience = struct.unpack_from("<i", d, p)[0]
            if name != "UnlockedCharacters" or extra != "StructProperty":
                continue
            count, q = struct.unpack_from("<i", d, p)[0], p + 4
            q += text(d, q)[1]
            q += text(d, q)[1]
            inner_size_at = q
            q += 8
            q += text(d, q)[1] + 17
            self._list_at, self._list_end = p, p + size
            self._list_sizes = (data_size_at, size_at, inner_size_at)
            for _ in range(count):
                tags, q = self._tags(d, q)
                f = {t[0]: t[3] for t in tags}
                self.characters.append(Character(
                    text(d, f["CharacterID"])[0], text(d, f["CharacterName"])[0],
                    struct.unpack_from("<i", d, f["Experience"])[0],
                    strings(f["FromBloodlines"]), strings(f["ChallengesCompleted"]),
                    f["Experience"]))
            if q != p + size:
                raise SaveError("the player list does not end where it should")

    def experience_map(self) -> dict[str, int]:
        return {c.character_id: c.experience for c in self.characters}

    def unknown_characters(self, item_ids) -> list[Character]:
        """Saved players a roster does not have (PG1 crashes on these)."""
        known = set(item_ids)
        return [c for c in self.characters if c.character_id not in known]

    def set_experience(self, character_id: str, value: int) -> bool:
        """Set an owned player's XP. False if not owned or unchanged."""
        entry = self.by_id.get(character_id)
        value = max(0, min(1_000_000, int(value)))
        if entry is None or entry.experience == value:
            return False
        struct.pack_into("<i", self.data, entry.offset, value)
        entry.experience = value
        self.dirty = True
        return True

    def unlock(self, players) -> int:
        """Add `(character id, name, free bloodline)` players who are not owned.

        Returns how many were added.
        """
        new = {}
        for character_id, name, bloodline in players:
            if not is_free(bloodline):
                raise SaveError(f"{name} does not belong to the free content")
            if character_id and character_id not in self.by_id:
                new.setdefault(character_id, _entry(character_id, name, bloodline))
        if not new:
            return 0
        if not self._list_sizes:
            raise SaveError("the save has no player list yet: start the game once and "
                            "open the first card packs")
        if not self.digest_ok:
            raise SaveError("the save was already damaged when it was opened")
        block = b"".join(new.values())
        data = bytearray(self.data)
        for at, step in ((self._list_at, "<i"), *((at, "<q") for at in self._list_sizes)):
            grow = len(new) if step == "<i" else len(block)
            struct.pack_into(step, data, at, struct.unpack_from(step, data, at)[0] + grow)
        data[self._list_end:self._list_end] = block
        struct.pack_into("<i", data, 20, len(data) - HEADER)
        before = len(self.characters)
        self.data = data
        self._parse(bytes(data))
        if len(self.characters) != before + len(new):
            raise SaveError("the players could not be added")
        self.dirty = True
        return len(new)

    def to_bytes(self) -> bytes:
        """The save with its SHA-1 brought up to date."""
        if not self.dirty:
            return bytes(self.data)
        if not self.digest_ok:
            raise SaveError("the save was already damaged when it was opened")
        body = bytes(self.data[HEADER:])
        return hashlib.sha1(body).digest() + bytes(self.data[20:HEADER]) + body

    def write(self, path: str | os.PathLike, backup_dir: str | os.PathLike) -> Path:
        """Write to `path`, backing up whatever is there first."""
        target, data = Path(path), self.to_bytes()
        if target.is_file():
            savegame.backup(target, backup_dir)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, target)
        self.data, self.dirty = bytearray(data), False
        return target


def find_save() -> Path | None:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
    path = Path(base) / SAVE_DIR / SAVE_NAME
    return path if path.is_file() else None


def load(path: str | os.PathLike) -> PG2Save:
    return PG2Save(Path(path).read_bytes(), path)
