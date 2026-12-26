"""The player's save game - character XP and user level.

Everything else in this app edits the game's shipped `.pak` assets. Player XP is
different: it is progression, so it lives in the user's own save file,

    %LOCALAPPDATA%/NBAPlaygrounds/Saved/SaveGames/NBAPlaygrounds.sav

though the app can be pointed at any other save file - a copy from another
PC, an old backup - and every read and write then follows that one.

The file is a UE4 `GVAS` blob - the same tagged property stream as a cooked
package, but with `FString` names instead of a name table and an `int64` size.

Inside it, `UnlockedCharacters` is an array of `NBUnlockedCharacter` structs:

    CharacterID   StrProperty   "C059"      - matches the player asset's `UID`
    CharacterName StrProperty   "Aaron Gordon"
    Experience    IntProperty   200
    FromBloodlines ArrayProperty of StrProperty

and `PlayerExperience` is the user's own XP, the bar at the top of the results
screen. A character's ball icon comes from its XP alone: bronze at 0, silver at
`CharacterExperienceForLevel2` and gold at `CharacterExperienceForLevel3`, both
read from `NBDefaultContent` (600 and 1600 in the shipped game).

Only `int32` values are ever written, and an int is fixed width, so edits are
patched into the original bytes in place - the file is never re-serialised and
anything this module does not understand is carried through untouched.
"""

from __future__ import annotations

import os
import shutil
import struct
import time
from dataclasses import dataclass
from pathlib import Path

GVAS_MAGIC = b"GVAS"

SAVE_DIR = "NBAPlaygrounds/Saved/SaveGames"
SAVE_NAME = "NBAPlaygrounds.sav"

CHARACTER_ARRAY = "UnlockedCharacters"
CHARACTER_STRUCT = "NBUnlockedCharacter"
CHARACTER_ID = "CharacterID"
CHARACTER_NAME = "CharacterName"
EXPERIENCE = "Experience"
PLAYER_EXPERIENCE = "PlayerExperience"
FROM_BLOODLINES = "FromBloodlines"

# What the game itself records as the source when it unlocks an added player
# (seen on the Kobe and Jordan entries it appended to a real save).
DEFAULT_BLOODLINE = "EItemBloodline::DLCUnlockRoster"

# Fallbacks for the two thresholds in `NBDefaultContent`, used when the asset
# cannot be read. The shipped game uses exactly these.
DEFAULT_LEVEL_XP = (0, 600, 1600)

LEVEL_NAMES = ("Bronze", "Silver", "Gold")
MAX_LEVEL = len(LEVEL_NAMES)


class SaveError(RuntimeError):
    pass


# --------------------------------------------------------------------------
# levels
# --------------------------------------------------------------------------

def level_thresholds(silver: int | None = None, gold: int | None = None
                     ) -> tuple[int, int, int]:
    """XP needed for bronze, silver and gold."""
    return (0,
            DEFAULT_LEVEL_XP[1] if silver is None else int(silver),
            DEFAULT_LEVEL_XP[2] if gold is None else int(gold))


def level_of(experience: int, thresholds=DEFAULT_LEVEL_XP) -> int:
    """1 (bronze), 2 (silver) or 3 (gold) for an XP total."""
    level = 1
    for i, need in enumerate(thresholds):
        if experience >= need:
            level = i + 1
    return level


def level_name(level: int) -> str:
    return LEVEL_NAMES[max(1, min(MAX_LEVEL, level)) - 1]


def describe_level(experience: int, thresholds=DEFAULT_LEVEL_XP) -> str:
    """e.g. "Bronze - 400 XP to Silver" or "Gold (max)"."""
    level = level_of(experience, thresholds)
    name = level_name(level)
    if level >= MAX_LEVEL:
        return f"{name} (max)"
    need = thresholds[level] - experience
    return f"{name} - {need:,} XP to {level_name(level + 1)}"


# --------------------------------------------------------------------------
# GVAS reading
# --------------------------------------------------------------------------

def _fstring(data: bytes, at: int) -> tuple[str, int]:
    """Decode an FString. Returns the text and its total serialised size."""
    if at + 4 > len(data):
        raise SaveError("truncated string")
    length = struct.unpack_from("<i", data, at)[0]
    if length == 0:
        return "", 4
    if length > 0:
        raw = data[at + 4:at + 4 + length]
        return raw.split(b"\x00", 1)[0].decode("utf-8", "replace"), 4 + length
    size = -length * 2
    raw = data[at + 4:at + 4 + size]
    return raw.decode("utf-16-le", "replace").split("\x00", 1)[0], 4 + size


@dataclass
class Prop:
    name: str
    type: str
    value_at: int        # first byte of the value
    size: int            # bytes of value, as the tag declares
    struct_name: str = ""
    children: list = None       # nested props for structs and struct arrays
    size_at: int = -1           # where the tag's int64 size sits


def _read_header(data: bytes) -> int:
    """Skip the GVAS header and return the offset of the first property."""
    if not data.startswith(GVAS_MAGIC):
        raise SaveError("not a UE4 GVAS save file")
    p = 4
    p += 4                                          # save game file version
    p += 4                                          # package file UE4 version
    p += 2 + 2 + 2 + 4                              # engine version: major/minor/patch/CL
    _, used = _fstring(data, p)                     # engine branch, e.g. ++UE4+Release-4.14
    p += used
    p += 4                                          # custom version serialisation format
    count = struct.unpack_from("<i", data, p)[0]
    p += 4 + count * 20                             # custom versions: guid + int32
    _, used = _fstring(data, p)                     # save game class name
    return p + used


# Structs the engine serialises as raw bytes rather than a property list.
NATIVE_STRUCTS = {
    "Guid", "Vector", "Vector2D", "Rotator", "Quat", "Transform", "DateTime",
    "Timespan", "Color", "LinearColor", "IntPoint", "IntVector", "Box", "Box2D",
    "FloatRangeBound", "FloatRange", "Int32Range", "FrameNumber",
}


def _read_properties(data: bytes, at: int, stop: int | None = None) -> tuple[list[Prop], int]:
    """Read a tagged property list up to its terminating `None`."""
    props: list[Prop] = []
    p = at
    limit = len(data) if stop is None else stop
    while p < limit:
        name, used = _fstring(data, p)
        p += used
        if name == "None" or not name:
            return props, p
        type_name, used = _fstring(data, p)
        p += used
        if p + 8 > limit:
            raise SaveError(f"truncated tag for {name}")
        size_at = p
        size = struct.unpack_from("<q", data, p)[0]
        p += 8
        struct_name = ""
        inner_type = ""
        if type_name == "StructProperty":
            struct_name, used = _fstring(data, p)
            p += used + 16                          # struct guid
        elif type_name in ("ArrayProperty", "SetProperty", "ByteProperty",
                           "EnumProperty"):
            inner_type, used = _fstring(data, p)
            p += used
        # A MapProperty in this 4.14 save carries no key/value type names in its
        # tag - its body is opaque here and simply skipped.
        elif type_name == "BoolProperty":
            p += 1                                  # the value lives in the tag
        p += 1                                      # property guid flag, always 0 here
        if size < 0 or p + size > limit:
            raise SaveError(f"{name} declares {size} bytes but only {limit - p} remain")

        prop = Prop(name, type_name, p, size, struct_name, size_at=size_at)
        if type_name == "StructProperty" and size and struct_name not in NATIVE_STRUCTS:
            prop.children = _nested(_read_properties, data, p, p + size)
        elif type_name == "ArrayProperty" and inner_type == "StructProperty":
            prop.children = _nested(_read_struct_array, data, p, p + size)
        props.append(prop)
        p += size
    return props, p


def _nested(reader, data: bytes, at: int, stop: int):
    """Parse a nested value, or None when it is not a property list after all.

    A struct the engine serialises natively - an `FGuid`, say - is raw bytes
    that happen to sit where a property list would, so reading it as one has to
    be allowed to fail without taking the whole save down with it.
    """
    try:
        result = reader(data, at, stop)
    except (SaveError, struct.error, IndexError):
        return None
    return result[0] if isinstance(result, tuple) else result


def _read_struct_array(data: bytes, at: int, stop: int) -> list[list[Prop]]:
    """Read an array of structs: count, one shared tag, then each element."""
    if at + 4 > stop:
        raise SaveError("truncated array")
    count = struct.unpack_from("<i", data, at)[0]
    if not 0 <= count <= 1 << 20:
        raise SaveError(f"implausible array count {count}")
    p = at + 4
    _, used = _fstring(data, p); p += used          # field name, repeated
    _, used = _fstring(data, p); p += used          # "StructProperty"
    p += 8                                          # total byte size
    _, used = _fstring(data, p); p += used          # element struct name
    p += 16 + 1                                     # struct guid + guid flag

    elements: list[list[Prop]] = []
    for _ in range(count):
        if p >= stop:
            break
        props, p = _read_properties(data, p, stop)
        elements.append(props)
    return elements, p


def _walk(props: list[Prop]):
    """Every property in the tree, depth first."""
    for prop in props:
        yield prop
        if prop.type == "StructProperty" and prop.children:
            yield from _walk(prop.children)


def _find_struct_array(props: list[Prop], name: str) -> Prop | None:
    for prop in _walk(props):
        if prop.name == name and prop.type == "ArrayProperty" and prop.children:
            return prop
    return None


def _path_to(props: list[Prop], name: str, trail=()) -> list[Prop] | None:
    """The chain of structs down to the named struct array, outermost first."""
    for prop in props:
        if prop.name == name and prop.type == "ArrayProperty" and prop.children:
            return [*trail, prop]
        if prop.type == "StructProperty" and prop.children:
            found = _path_to(prop.children, name, (*trail, prop))
            if found:
                return found
    return None


def _fstring_bytes(text: str) -> bytes:
    try:
        raw = text.encode("ascii") + b"\x00"
        return struct.pack("<i", len(raw)) + raw
    except UnicodeEncodeError:
        raw = text.encode("utf-16-le") + b"\x00\x00"
        return struct.pack("<i", -(len(raw) // 2)) + raw


def _tag(name: str, type_name: str, value: bytes, extra: bytes = b"") -> bytes:
    return (_fstring_bytes(name) + _fstring_bytes(type_name)
            + struct.pack("<q", len(value)) + extra + b"\x00" + value)


def _element_bytes(character_id: str, name: str, bloodline: str) -> bytes:
    """One serialised `NBUnlockedCharacter`, byte for byte as the game writes it.

    `FromBloodlines` is an array of enum bytes, which a 4.14 save stores as the
    enum value names (`ByteProperty` inner type, one FString per entry).
    """
    bloodlines = (struct.pack("<i", 1) + _fstring_bytes(bloodline)
                  if bloodline else struct.pack("<i", 0))
    return (_tag(CHARACTER_ID, "StrProperty", _fstring_bytes(character_id))
            + _tag(CHARACTER_NAME, "StrProperty", _fstring_bytes(name))
            + _tag(EXPERIENCE, "IntProperty", struct.pack("<i", 0))
            + _tag(FROM_BLOODLINES, "ArrayProperty", bloodlines,
                   _fstring_bytes("ByteProperty"))
            + _fstring_bytes("None"))


def _find(props: list[Prop], name: str, type_name: str) -> Prop | None:
    for prop in _walk(props):
        if prop.name == name and prop.type == type_name:
            return prop
    return None


def _int_at(data: bytes, prop: Prop) -> int:
    return struct.unpack_from("<i", data, prop.value_at)[0]


def _str_of(data: bytes, props: list[Prop], name: str) -> str:
    for prop in props:
        if prop.name == name and prop.type == "StrProperty":
            return _fstring(data, prop.value_at)[0]
    return ""


# --------------------------------------------------------------------------
# the save file
# --------------------------------------------------------------------------

@dataclass
class CharacterProgress:
    character_id: str    # "C059"
    name: str            # "Aaron Gordon"
    experience: int
    offset: int          # where the int32 sits in the file

    def level(self, thresholds=DEFAULT_LEVEL_XP) -> int:
        return level_of(self.experience, thresholds)


class SaveFile:
    """A parsed save, with in-place patching of the XP integers."""

    def __init__(self, data: bytes, path: str | os.PathLike | None = None):
        self.path = Path(path) if path else None
        self.data = bytearray(data)
        self.dirty = False

        props, _ = _read_properties(self.data, _read_header(self.data))
        self._props = props

        self.characters: list[CharacterProgress] = []
        array = _find_struct_array(props, CHARACTER_ARRAY)
        if array is not None:
            for element in array.children:
                xp = next((p for p in element
                           if p.name == EXPERIENCE and p.type == "IntProperty"), None)
                if xp is None:
                    continue
                self.characters.append(CharacterProgress(
                    character_id=_str_of(self.data, element, CHARACTER_ID),
                    name=_str_of(self.data, element, CHARACTER_NAME),
                    experience=_int_at(self.data, xp),
                    offset=xp.value_at))
        self.by_id = {c.character_id: c for c in self.characters if c.character_id}

        user = _find(props, PLAYER_EXPERIENCE, "IntProperty")
        self.player_experience = _int_at(self.data, user) if user else 0
        self._player_experience_at = user.value_at if user else -1

    # ------------------------------------------------------------- reading

    def __len__(self) -> int:
        return len(self.characters)

    def experience_of(self, character_id: str) -> int | None:
        entry = self.by_id.get(character_id)
        return None if entry is None else entry.experience

    def experience_map(self) -> dict[str, int]:
        return {c.character_id: c.experience for c in self.characters if c.character_id}

    # ------------------------------------------------------------- editing

    def set_experience(self, character_id: str, value: int) -> bool:
        """Set one character's XP. False when the save does not list them."""
        entry = self.by_id.get(character_id)
        if entry is None:
            return False
        value = max(0, int(value))
        if value == entry.experience:
            return False
        struct.pack_into("<i", self.data, entry.offset, value)
        entry.experience = value
        self.dirty = True
        return True

    def set_player_experience(self, value: int) -> bool:
        if self._player_experience_at < 0:
            return False
        value = max(0, int(value))
        if value == self.player_experience:
            return False
        struct.pack_into("<i", self.data, self._player_experience_at, value)
        self.player_experience = value
        self.dirty = True
        return True

    def set_all_experience(self, value: int, character_ids=None) -> int:
        """Set XP for every listed character. Returns how many changed."""
        ids = list(self.by_id) if character_ids is None else list(character_ids)
        return sum(1 for cid in ids if self.set_experience(cid, value))

    # ----------------------------------------------------------- unlocking

    def is_unlocked(self, character_id: str) -> bool:
        return character_id in self.by_id

    def names_player(self, character_id: str) -> bool:
        """Whether the save mentions a player at all: owned, on a card in an
        unopened pack, a favourite or in the "new" list.

        There is no `remove` to go with it. The save ends with a `Checksum`
        (40 hex digits; the `SaveDataHash` before it is the same GUID in every
        save) that nobody has reproduced, and the game takes a save whose lists
        changed length for damaged. A removed player therefore stays behind in
        the roster as a hidden placeholder: see `rosteradd.placeholder`.
        """
        return _fstring_bytes(character_id) in self.data

    def unlock_character(self, character_id: str, name: str,
                         bloodline: str = DEFAULT_BLOODLINE) -> bool:
        """Append a character to `UnlockedCharacters`. False if already there.

        The new entry copies the shape the game itself writes when it unlocks
        an added player (see `DEFAULT_BLOODLINE`), with 0 XP. This is the one
        edit that resizes the save, so every enclosing size field - the array's
        tag, its count, the shared element tag and each parent struct's tag -
        is grown by the same amount, then the save is re-parsed.
        """
        if not character_id or character_id in self.by_id:
            return False
        props, _ = _read_properties(self.data, _read_header(self.data))
        path = _path_to(props, CHARACTER_ARRAY)
        if path is None:
            raise SaveError("save has no UnlockedCharacters array")
        array = path[-1]
        element = _element_bytes(character_id, name, bloodline)
        grow = len(element)
        end = array.value_at + array.size
        self.data[end:end] = element
        # array count, then the element tag's own int64 size field
        count = struct.unpack_from("<i", self.data, array.value_at)[0]
        struct.pack_into("<i", self.data, array.value_at, count + 1)
        p = array.value_at + 4
        p += _fstring(self.data, p)[1]
        p += _fstring(self.data, p)[1]
        inner = struct.unpack_from("<q", self.data, p)[0]
        struct.pack_into("<q", self.data, p, inner + grow)
        for prop in path:
            at = prop.size_at
            struct.pack_into("<q", self.data, at,
                             struct.unpack_from("<q", self.data, at)[0] + grow)
        self.dirty = True
        self.__init__(bytes(self.data), self.path)
        self.dirty = True
        return True

    # ---------------------------------------------------- tournament progress
    #
    # `Data.Tournaments` holds one struct per tournament: its enum, flags for
    # Unlocked / IsNew / Finished / TournamentRewardsShown / BallRewardShown,
    # and four rounds each with Unlocked / Played / ChallengeDone. Every flag
    # is a BoolProperty, whose value is a byte inside the tag (two bytes before
    # the empty payload), so changing progress never resizes the file. The
    # map's "2/4" next to a tournament counts its done challenges.

    def _tournament_structs(self):
        props, _ = _read_properties(bytes(self.data), _read_header(bytes(self.data)))
        data = next((p for p in props if p.name == "Data"), None)
        lst = next((p for p in (data.children or []) if p.name == "Tournaments"), None) \
            if data else None
        if lst is None or not lst.children:
            raise SaveError("this save has no tournament progress")
        return lst.children

    def _flag(self, prop: Prop) -> bool:
        return bool(self.data[prop.value_at - 2])

    def tournament_progress(self) -> list[dict]:
        """Per tournament: name, flags and per-round flags, in campaign order."""
        out = []
        for element in self._tournament_structs():
            f = {p.name: p for p in element}
            name = _fstring(bytes(self.data), f["Tournament"].value_at)[0].split("::")[-1]
            rounds = [{p.name: self._flag(p) for p in r if p.type == "BoolProperty"}
                      for r in (f["Rounds"].children or [])]
            row = {k: self._flag(v) for k, v in f.items() if v.type == "BoolProperty"}
            row.update(tournament=name.removeprefix("Tournament_"), rounds=rounds,
                       challenges=sum(1 for r in rounds if r.get("ChallengeDone")))
            out.append(row)
        return out

    def set_tournament_progress(self, tournament: str, mode: str) -> bool:
        """`mode` "reset": back to never played (the tournament stays unlocked,
        its first round open). "complete": every round won with its challenge,
        the tournament finished. Rewards already shown are left alone on
        complete, so finishing it this way does not hand out packs again.
        Returns True if anything changed."""
        if mode not in ("reset", "complete", "lock"):
            raise SaveError(f"unknown mode {mode}")
        changed = False
        for element in self._tournament_structs():
            f = {p.name: p for p in element}
            name = _fstring(bytes(self.data), f["Tournament"].value_at)[0]
            if name.split("::")[-1].removeprefix("Tournament_") != tournament:
                continue
            want: list[tuple[Prop, bool]] = []
            if mode in ("reset", "lock"):
                # "lock" is a reset that also closes the tournament, as on a
                # new save where only the first one is open.
                want += [(f["Finished"], False), (f["TournamentRewardsShown"], False),
                         (f["BallRewardShown"], False), (f["Unlocked"], mode == "reset")]
                if "IsNew" in f:
                    want.append((f["IsNew"], False))
                for i, r in enumerate(f["Rounds"].children or []):
                    rf = {p.name: p for p in r}
                    want += [(rf["Unlocked"], i == 0 and mode == "reset"), (rf["Played"], False),
                             (rf["ChallengeDone"], False)]
            else:
                want += [(f["Finished"], True), (f["Unlocked"], True)]
                for r in f["Rounds"].children or []:
                    rf = {p.name: p for p in r}
                    want += [(rf["Unlocked"], True), (rf["Played"], True),
                             (rf["ChallengeDone"], True)]
            for prop, value in want:
                if self._flag(prop) != value:
                    self.data[prop.value_at - 2] = 1 if value else 0
                    changed = True
            if changed:
                self.dirty = True
            return changed
        raise SaveError(f"no tournament {tournament} in this save")

    # -------------------------------------------------------------- saving

    def write(self, path: str | os.PathLike | None = None,
              backup_dir: str | os.PathLike | None = None) -> Path:
        """Write the save back, copying the current file aside first."""
        target = Path(path) if path else self.path
        if target is None:
            raise SaveError("no save file path to write to")
        if backup_dir and target.is_file():
            backup(target, backup_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(bytes(self.data))
        os.replace(tmp, target)
        self.dirty = False
        return target


def backup(save_path: str | os.PathLike, backup_dir: str | os.PathLike) -> Path:
    """Copy a save aside as `NBAPlaygrounds-<timestamp>.sav`."""
    save_path = Path(save_path)
    folder = Path(backup_dir)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    target = folder / f"{save_path.stem}-{stamp}.sav"
    if target.exists():                              # two writes in one second
        target = folder / f"{save_path.stem}-{stamp}-{int(time.time() * 1000) % 1000}.sav"
    shutil.copy2(save_path, target)
    return target


def save_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~/AppData/Local")
    return Path(base) / SAVE_DIR


def find_save() -> Path | None:
    """The user's save file, or None when the game has never been run."""
    path = save_dir() / SAVE_NAME
    return path if path.is_file() else None


def looks_like_save(path) -> bool:
    """True when `path` starts with the GVAS magic, so it is worth opening."""
    try:
        with open(path, "rb") as handle:
            return handle.read(4) == GVAS_MAGIC
    except OSError:
        return False


def load(path: str | os.PathLike | None = None) -> SaveFile:
    """Parse the save at `path`, or the one in the user's profile."""
    resolved = Path(path) if path else find_save()
    if resolved is None or not Path(resolved).is_file():
        if path:
            raise SaveError(
                f"The save file {resolved} is no longer there.\n\n"
                "Point the app at another save file, or switch back to the "
                "default one.")
        raise SaveError(
            "No NBA Playgrounds save file was found.\n\n"
            f"Expected: {save_dir() / SAVE_NAME}\n\n"
            "Play a game once so the game creates it, or point the app at a "
            "save file kept somewhere else.")
    return SaveFile(Path(resolved).read_bytes(), resolved)
