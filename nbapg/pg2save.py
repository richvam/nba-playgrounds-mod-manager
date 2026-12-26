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

`Data.UnlockedVanityItems` has one NB2UnlockedVanityItem per owned piece of
clothing: `VanityItemID` and `FromBloodlines`. `unlock_clothes` adds to it.
`VanityItemsConfigured` lists the `VanityItemID`s a player wears; `dress` sets it.

An owned player's `Experience` is patched in place.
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
    worn: tuple = ()           # item IDs of the clothes put on him in the closet
    worn_at: tuple = ()        # (count's place, first item, end, sizes' places)


def is_free(bloodline: str) -> bool:
    """Content every copy of the game has, as opposed to a DLC's."""
    return bloodline == "CoreGame" or bloodline.startswith("FreeContentUpdate")


def _tag(name: str, kind: str, value: bytes, extra: bytes = b"") -> bytes:
    text = savegame._fstring_bytes
    return text(name) + text(kind) + struct.pack("<q", len(value)) + extra + b"\0" + value


def _from(bloodline: str) -> bytes:
    text = savegame._fstring_bytes
    return _tag("FromBloodlines", "ArrayProperty",
                struct.pack("<i", 1) + text(BLOODLINE + bloodline), text("EnumProperty"))


def _entry(character_id: str, name: str, bloodline: str) -> bytes:
    """One NB2UnlockedCharacter, byte for byte as the game writes a new one."""
    text, none = savegame._fstring_bytes, struct.pack("<i", 0)
    return (_tag("CharacterID", "StrProperty", text(character_id))
            + _tag("CharacterName", "StrProperty", text(name))
            + _tag("Experience", "IntProperty", none)
            + _from(bloodline)
            + _tag("VanityItemsConfigured", "ArrayProperty", none, text("StrProperty"))
            + _tag("ChallengesCompleted", "ArrayProperty", none, text("EnumProperty"))
            + text("None"))


def _clothing_entry(item_id: str, bloodline: str) -> bytes:
    """One NB2UnlockedVanityItem, byte for byte as the game writes it."""
    text = savegame._fstring_bytes
    return _tag("VanityItemID", "StrProperty", text(item_id)) + _from(bloodline) + text("None")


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
        self.clothes: list[str] = []            # item IDs, "01VO0050"
        # {list: (start, end, where every int64 size around it is)}
        self._lists: dict[str, tuple] = {}
        # Each place clothes are named: (item, start, end, count's place, sizes' places).
        self._mentions: list[tuple] = []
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
            if name not in ("UnlockedCharacters", "UnlockedVanityItems") \
                    or extra != "StructProperty":
                continue
            count, q = struct.unpack_from("<i", d, p)[0], p + 4
            q += text(d, q)[1]
            q += text(d, q)[1]
            inner_size_at = q
            q += 8
            q += text(d, q)[1] + 17
            self._lists[name] = (p, p + size, (data_size_at, size_at, inner_size_at))
            for _ in range(count):
                first = q
                tags, q = self._tags(d, q)
                f = {t[0]: t[3] for t in tags}
                if name == "UnlockedVanityItems":
                    item_id = text(d, f["VanityItemID"])[0]
                    self.clothes.append(item_id)
                    self._mentions.append((item_id, first, q, p, self._lists[name][2]))
                    continue
                # What he wears: one string per item, counted in front.
                worn, r = f["VanityItemsConfigured"], f["VanityItemsConfigured"] + 4
                worn_size_at = next(t[5] for t in tags if t[0] == "VanityItemsConfigured")
                wears = []
                for _ in range(struct.unpack_from("<i", d, worn)[0]):
                    item_id, used = text(d, r)
                    self._mentions.append((item_id, r, r + used, worn,
                                           (*self._lists[name][2], worn_size_at)))
                    r += used
                    wears.append(item_id)
                self.characters.append(Character(
                    text(d, f["CharacterID"])[0], text(d, f["CharacterName"])[0],
                    struct.unpack_from("<i", d, f["Experience"])[0],
                    strings(f["FromBloodlines"]), strings(f["ChallengesCompleted"]),
                    f["Experience"], tuple(wears),
                    (worn, worn + 4, r, (*self._lists[name][2], worn_size_at))))
            if q != p + size:
                raise SaveError(f"the {name} list does not end where it should")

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
        return self._append("UnlockedCharacters", new)

    def unlock_clothes(self, items) -> int:
        """Add `(item id, free bloodline)` clothes that are not owned."""
        new = {}
        for item_id, bloodline in items:
            if not is_free(bloodline):
                raise SaveError(f"{item_id} does not belong to the free content")
            if item_id and item_id not in self.clothes:
                new.setdefault(item_id, _clothing_entry(item_id, bloodline))
        return self._append("UnlockedVanityItems", new)

    def lock_clothes(self, item_ids) -> int:
        """Take clothes back, off anyone wearing them too. Returns how many were owned."""
        gone = set(item_ids) & set(self.clothes)
        self._cut([m[1:] for m in self._mentions if m[0] in gone])
        return len(gone)

    def dress(self, outfits: dict[str, list[str]]) -> int:
        """Set what owned players wear: `{character id: item ids}`, empty for their
        uniform. Returns how many changed. The items have to be owned."""
        todo = [(self.by_id[uid], tuple(items)) for uid, items in outfits.items()
                if uid in self.by_id and self.by_id[uid].worn != tuple(items)]
        if not todo:
            return 0
        if not self.digest_ok:
            raise SaveError("the save was already damaged when it was opened")
        missing = {i for _, items in todo for i in items} - set(self.clothes)
        if missing:
            raise SaveError(f"clothes that are not in the closet: {', '.join(sorted(missing))}")
        data = bytearray(self.data)
        # From the end, so the places still to be changed do not move.
        for who, items in sorted(todo, key=lambda t: -t[0].worn_at[0]):
            count_at, start, end, sizes = who.worn_at
            block = b"".join(map(savegame._fstring_bytes, items))
            struct.pack_into("<i", data, count_at, len(items))
            for at in sizes:
                struct.pack_into("<q", data, at, struct.unpack_from("<q", data, at)[0]
                                 + len(block) - (end - start))
            data[start:end] = block
        struct.pack_into("<i", data, 20, len(data) - HEADER)
        self.data = data
        self._parse(bytes(data))
        self.dirty = True
        return len(todo)

    def _naming(self, ids: set[str]) -> tuple[list[tuple], list[tuple]]:
        """Where the save names these players: entries to cut, and names to swap.

        A cut is what `_cut` takes. A swap is `(start, end, the whole list)`: a
        season match keeps both opponents, so one cannot simply be dropped.
        """
        d, text = bytes(self.data), savegame._fstring
        cuts, swaps = [], []

        def walk(tags, sizes, entry):
            for name, kind, extra, p, size, size_at in tags:
                inside = (*sizes, size_at)
                if name in ("CharacterID", "UID") and entry and text(d, p)[0] in ids:
                    cuts.append(entry)
                elif kind == "StructProperty" and size and extra not in savegame.NATIVE_STRUCTS:
                    walk(self._tags(d, p)[0], inside, entry)
                elif kind in ("ArrayProperty", "SetProperty") and extra == "StrProperty":
                    # A set has the number of removed values in front of its count.
                    count_at = p + 4 * (kind == "SetProperty")
                    q, found = count_at + 4, []
                    for _ in range(struct.unpack_from("<i", d, count_at)[0]):
                        value, used = text(d, q)
                        found.append((value, q, q + used))
                        q += used
                    for value, start, end in found:
                        if value in ids and name == "Opponents":
                            swaps.append((start, end, {f[0] for f in found}))
                        elif value in ids:
                            cuts.append((start, end, count_at, inside))
                elif kind == "ArrayProperty" and extra == "StructProperty" and size > 4:
                    q = p + 4
                    q += text(d, q)[1]
                    q += text(d, q)[1]
                    inner = (*inside, q)
                    q += 8
                    q += text(d, q)[1] + 17
                    for _ in range(struct.unpack_from("<i", d, p)[0]):
                        first = q
                        item, q = self._tags(d, q)
                        walk(item, inner, (first, q, p, inner))

        walk(self._tags(d, HEADER + savegame._read_header(d[HEADER:]))[0], (), None)
        return list(dict.fromkeys(cuts)), swaps

    def names_player(self, character_id: str) -> bool:
        """Whether the save mentions a player at all, owned or not."""
        return savegame._fstring_bytes(character_id) in self.data

    def remove(self, item_ids) -> int:
        """Forget these players, so nothing in the save names them any more.

        They leave the owned and "new" lists and the season's statistics. Where
        one was the opponent in a season match, an owned player stands in.
        Returns how many of them the save named.
        """
        gone = {i for i in item_ids if i}
        cuts, swaps = self._naming(gone)
        named = {i for i in gone if self.names_player(i)}
        if not named:
            return 0
        if not self.digest_ok:
            raise SaveError("the save was already damaged when it was opened")
        before, dirty = bytes(self.data), self.dirty
        try:
            for start, end, others in swaps:
                other = next((c.character_id for c in self.characters
                              if c.character_id not in gone | others
                              and len(savegame._fstring_bytes(c.character_id)) == end - start), None)
                if other is None:
                    raise SaveError("no owned player can take the removed player's place "
                                    "in the season")
                self.data[start:end] = savegame._fstring_bytes(other)
                others.add(other)
            self._cut(cuts)
            if any(self.names_player(i) for i in named):
                raise SaveError("the save names the player somewhere this app does not know")
        except SaveError:
            self.data, self.dirty = bytearray(before), dirty
            self._parse(before)
            raise
        self.dirty = True
        return len(named)

    def _cut(self, cuts: list[tuple]) -> None:
        """Take `(start, end, count's place, sizes' places)` entries out of their lists."""
        if not cuts:
            return
        if not self.digest_ok:
            raise SaveError("the save was already damaged when it was opened")
        data = bytearray(self.data)
        for start, end, count_at, sizes in cuts:
            struct.pack_into("<i", data, count_at,
                             struct.unpack_from("<i", data, count_at)[0] - 1)
            for at in sizes:
                struct.pack_into("<q", data, at,
                                 struct.unpack_from("<q", data, at)[0] - (end - start))
        for start, end, *_ in sorted(cuts, reverse=True):
            del data[start:end]
        struct.pack_into("<i", data, 20, len(data) - HEADER)
        self.data = data
        self._parse(bytes(data))
        self.dirty = True

    def _append(self, name: str, new: dict[str, bytes]) -> int:
        if not new:
            return 0
        if name not in self._lists:
            raise SaveError("the save has no list to add to yet: start the game once and "
                            "open the first card packs")
        if not self.digest_ok:
            raise SaveError("the save was already damaged when it was opened")
        start, end, sizes = self._lists[name]
        block = b"".join(new.values())
        data = bytearray(self.data)
        struct.pack_into("<i", data, start, struct.unpack_from("<i", data, start)[0] + len(new))
        for at in sizes:
            struct.pack_into("<q", data, at, struct.unpack_from("<q", data, at)[0] + len(block))
        data[end:end] = block
        struct.pack_into("<i", data, 20, len(data) - HEADER)
        before = len(self.characters) + len(self.clothes)
        self.data = data
        self._parse(bytes(data))
        if len(self.characters) + len(self.clothes) != before + len(new):
            raise SaveError("the save could not be added to")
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


def default_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
    return Path(base) / SAVE_DIR / SAVE_NAME


def find_save() -> Path | None:
    path = default_path()
    return path if path.is_file() else None


def load(path: str | os.PathLike) -> PG2Save:
    return PG2Save(Path(path).read_bytes(), path)
