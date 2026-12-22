"""NBA Playgrounds 2 roster: read, resolve and edit player and team blueprints.

A pure data layer. It works on package bytes, never writes to disk except in
`PG2Roster.export` (to a path the caller names), and never touches the install.

How PG2 differs from PG1 (see `roster.py`):

* **One tier of ratings.** `DNK`, `PT3`, `PT2`, `STL`, `BLK`, `SPD`, `STM` and
  `RBD` are 25-99 and drive play directly; there is no separate 0-10 card
  value. The game turns each into "real stats" (sprint speed, shot chance, ...)
  using `RangeCharacterRealStats`, a (low, high) pair per real stat which every
  player inherits from `_DefaultPlayerParameters`. Storing a pair on a player
  gives that player his own range - the nearest thing to PG1's separate
  gameplay and movement numbers.
* **Growth lives in the save.** Silver and gold add 8 each to every rating but
  speed, and challenges add up to 8 more, so the shipped base values stop at 75
  (75 + 24 = 99, the game's `MaxStatValue`).
* **Inherited fields can be edited.** A cooked blueprint stores only what
  differs from its parent. This module inserts a missing property instead of
  refusing, so nothing is read-only.
* **Trivia is in a string table** (`Loc_Biographies`). An edit replaces the
  table reference with text of its own.
* **The roster list** is `Data/DefaultContentInstallable`'s `Characters` array:
  521 soft class paths. `Data/DefaultContentCharacters` holds a subset of 49.

"Asset" here is a content path without extension, as `pg2.PG2Archive` uses.
"""

from __future__ import annotations

import csv
import json
import random
import re
import struct
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from . import pg2, pg2pkg, roster, upackage

PARAMETERS_DIR = pg2.PARAMETERS_DIR
TEAMS_DIR = "Teams/Blueprints/"
DEFAULT_PLAYER = PARAMETERS_DIR + "_DefaultPlayerParameters"
ROSTER_LIST = "Data/DefaultContentInstallable"
CORE_LIST = "Data/DefaultContentCharacters"
BIOGRAPHIES = "Localization/StringTables/Biographies/Loc_Biographies"

ENGINE_DEFAULT = "(engine default)"
STAT_FLOOR, STAT_CEILING = 25, 99        # MinStatValue / MaxStatValue
FORMAT, FORMAT_VERSION = "nbapg2-roster", 1

Files = tuple[bytes, bytes]              # (.uasset, .uexp)
Reader = Callable[[str], Files]


class PG2RosterError(ValueError):
    pass


# --------------------------------------------------------------------------
# field metadata
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Field:
    key: str
    label: str
    group: str
    kind: str                       # "int", "float", "bool" or "enum"
    minimum: float = 0              # what an edit is clamped to
    maximum: float = 1
    shipped: tuple | None = None    # (lowest, highest) a shipped player stores
    note: str = ""
    enum: str = ""                  # enum type name
    choices: tuple = ()             # its values, without the type prefix
    default: object = 0             # native value when no blueprint stores it
    prop: str = ""                  # property name, when not the key itself
    index: int = 0                  # static-array element
    part: int = -1                  # 0 / 1 = X / Y of a Vector2D element

    @property
    def property_name(self) -> str:
        return self.prop or self.key


RATINGS, SEASON, BODY, STYLE, STAMINA, RANGES = (
    "Ratings", "Real-life season stats", "Height and weight", "Build and style",
    "Movement and stamina", "Real stat ranges")


def _rating(key, label, lo, hi, note=""):
    # The floor sits below the game's own 25 because a few shipped players do.
    return Field(key, label, RATINGS, "int", 20, STAT_CEILING, (lo, hi), note)


def _season(key, label, hi, shipped):
    return Field(key, label, SEASON, "float", -1, hi, shipped, "-1 shows as not available",
                 default=0.0)


def _shared(key, label, hi, value, kind="float", shipped=None, note=""):
    return Field(key, label, STAMINA, kind, 0, hi, shipped or (value, value),
                 note or "Shared by the whole roster unless set here", default=0.0)


# (enum name, label, shipped low, shipped high, limit, rating that drives it).
# The order is the game's ENB2CharacterRealStats and is the array index.
# None = not in the range array. The driving rating is inferred from the names.
REAL_STATS = (
    ("NormalSpeed", "Run speed", 420, 598, 3000, "SPD"),
    ("NormalSpeedWithBall", "Run speed (ball)", 340, 503, 3000, "SPD"),
    ("SprintSpeed", "Sprint speed", 500, 742, 3000, "SPD"),
    ("SprintWithBall", "Sprint speed (ball)", 410, 635, 3000, "SPD"),
    ("MaxBackwardSpeed", "Backward speed", 440, 440, 3000, "SPD"),
    ("TwoPoints", "Two point", 85, 100, 100, "PT2"),
    ("FingerRoll", "Finger roll", 85, 100, 100, "PT2"),
    ("ThreePoints", "Three point", 30, 50, 100, "PT3"),
    ("ThreePointContest", None, None, None, None, "PT3"),
    ("OtherSideShot", "Far side shot", 5, 10, 100, "PT3"),
    ("DunkStaminaCost", "Dunk stamina cost", 500, 200, 2000, "STM"),
    ("AlleyOopStaminaCost", "Alley-oop stamina cost", 700, 450, 2000, "STM"),
    ("DoubleAlleyOopStaminaCost", "Double alley-oop stamina cost", 700, 450, 2000, "STM"),
    ("AutoAlleyOppStaminaCost", "Self alley-oop stamina cost", 700, 450, 2000, "STM"),
    ("Dunk", "Dunk", 90, 100, 100, "DNK"),
    ("AlleyOpp", "Alley-oop", 90, 100, 100, "DNK"),
    ("DoubleAlley", "Double alley-oop", 90, 100, 100, "DNK"),
    ("AutoAlleyOpp", "Self alley-oop", 90, 100, 100, "DNK"),
    ("RecoverStaminaPerSec", "Stamina recovery/sec", 280, 380, 5000, "STM"),
    ("Steal", "Steal", 30, 70, 100, "STL"),
    ("BackSteal", "Back steal", 5, 15, 100, "STL"),
    ("StealStaminaCost", "Steal stamina cost", 300, 300, 2000, "STM"),
    ("Block", "Block", 30, 70, 100, "BLK"),
    ("DunkBlock", "Dunk block", 20, 40, 100, "BLK"),
    ("FingerRollBlock", "Finger roll block", 25, 50, 100, "BLK"),
    ("Rebound", "Rebound", 35, 80, 100, "RBD"),
    ("MaxBackwardSpeedPushed", "Backward speed (pushed)", 187, 275, 3000, "SPD"),
)
RANGE_PROPERTY = "RangeCharacterRealStats"

BODY_TYPES = ("SmallSlim", "SmallStrong", "MediumSlim", "MediumStrong", "TallSlim",
              "TallStrong")

FIELDS: tuple[Field, ...] = (
    _rating("DNK", "DNK  Dunk", 25, 75),
    _rating("PT3", "3PT  Three point", 25, 75),
    _rating("PT2", "2PT  Two point", 27, 75),
    _rating("STL", "STL  Steal", 25, 75),
    _rating("BLK", "BLK  Block", 24, 75),
    _rating("SPD", "SPD  Speed", 42, 91, "Does not grow with levels; ships as 42, 62 or 91"),
    _rating("STM", "STM  Stamina", 25, 75),
    _rating("RBD", "RBD  Rebound", 23, 75),
    Field("HeightFeet", "Height - feet", BODY, "int", 0, 8, (5, 7)),
    Field("HeightInches", "Height - inches", BODY, "int", 0, 11, (1, 11)),
    Field("Weight", "Weight (lbs)", BODY, "int", 0, 500, (133, 323)),
    Field("BodyType", "Body type", STYLE, "enum", enum="ENB2CharacterBody",
          choices=BODY_TYPES, default="SmallSlim",
          note="Picks the body model: height class and build"),
    Field("CharacterForce", "Strength", STYLE, "enum", enum="ECharacterForceEnum",
          choices=("Weak", "Normal", "Strong"), default="Normal",
          note="Who wins a push"),
    Field("bIsPivot", "Pivot (centre)", STYLE, "bool", default=False),
    Field("bIsLeftHanded", "Left-handed", STYLE, "bool", default=False),
    _season("MinutesPerGame", "Minutes per game", 48, (-1.0, 45.8)),
    _season("PointsPerGame", "Points per game", 100, (-1.0, 30.1)),
    _season("ReboundsPerGame", "Rebounds per game", 50, (-1.0, 22.9)),
    _season("Assits", "Assists per game", 50, (-1.0, 11.2)),
    _season("Blocks", "Blocks per game", 50, (-1.0, 3.5)),
    _season("FieldGoalPercent", "Field goal %", 100, (-1.0, 67.3)),
    _season("ThreePointPercent", "Three point %", 100, (-1.0, 100.0)),
    _season("FreeThrowPercent", "Free throw %", 100, (-1.0, 90.5)),
    _shared("JumpHeight", "Jump height", 3000, 600.0,
            note="No effect seen in game: animation drives the jumps"),
    _shared("TotalStamina", "Total stamina", 20000, 1000.0),
    _shared("SprintStaminaCostPerSec", "Sprint stamina cost/sec", 5000, 200.0),
    _shared("DribbleStaminaCost", "Dribble move stamina cost", 5000, 500.0),
    _shared("PushStaminaCost", "Push stamina cost", 5000, 900.0),
    _shared("ElbowDefenseStaminaCost", "Elbow defence stamina cost", 5000, 150.0),
    _shared("AnkleBreakerStaminaCost", "Ankle breaker stamina cost", 5000, 400.0),
    _shared("MaxDistanceToStealBall", "Steal reach", 1000, 150.0, shipped=(150.0, 155.0)),
    _shared("BankShotTendency", "Bank shot tendency", 100, 50, "int", (50, 80)),
) + tuple(
    Field(f"{name}.{side}", f"{label} at rating {rating}", RANGES, "float", 0, limit,
          (float(value), float(value)), f"Follows {stat}; shared unless set here",
          default=0.0, prop=RANGE_PROPERTY, index=i, part=part)
    for i, (name, label, low, high, limit, stat) in enumerate(REAL_STATS) if label
    for part, (side, value, rating) in enumerate(
        (("low", low, STAT_FLOOR), ("high", high, STAT_CEILING)))
)
ALL_FIELDS: dict[str, Field] = {f.key: f for f in FIELDS}
FIELD_GROUPS: list[tuple[str, list[Field]]] = [
    (g, [f for f in FIELDS if f.group == g])
    for g in (RATINGS, BODY, STYLE, SEASON, STAMINA, RANGES)]
RATING_KEYS = tuple(f.key for f in FIELDS if f.group == RATINGS)

IDENTITY_KEYS = ("first_name", "last_name", "short_name", "team", "facts", "did_you_know")
IDENTITY_LABELS = dict(zip(IDENTITY_KEYS, (
    "First name", "Last name", "Short name", "Team", "Facts", "Did you know")))
_TEXTS = {"facts": "Facts", "did_you_know": "DidYouKnow"}

# The class's declaration order, for the properties this module can insert and
# their neighbours (merged from every shipped blueprint). The loader accepts any
# order; keeping it makes a rebuilt blueprint look like a cooked one.
_ORDER = {name: i for i, name in enumerate((
    "CharacterIndex", "Bloodlines", "CharacterName", "ShortCharacterName", "Team",
    "LevelupIcon", "CharacterForce", "Weight", "HeightFeet", "HeightInches",
    "bIsLeftHanded", "bIsPivot", "LobbyIconOff", "LobbyIconOn", "JumpHeight",
    "MaxDistanceToStealBall", "TotalStamina", "SprintStaminaCostPerSec",
    "DribbleStaminaCost", "PushStaminaCost", "ElbowDefenseStaminaCost",
    "AnkleBreakerStaminaCost", "BankShotTendency", "BodyType", "HeadMeshAP",
    "SkinMaterialInstanceAP", "DefaultOutfitChestMesh", "DefaultOutfitThighsMesh",
    "DefaultOutfitChestMaterial", "DefaultOutfitThighsMaterial",
    "DefaultOutfitShoesMaterial", "DefaultOutfitSocksMaterial", "PassCommentAP",
    "MinutesPerGame", "FieldGoalPercent", "ThreePointPercent", "FreeThrowPercent",
    "PointsPerGame", "ReboundsPerGame", "Assits", "Blocks", "Facts", "DidYouKnow",
    "ClosetsAllowed", "CardWidgetImageUnselected", "CardWidgetImageSelected",
    "RangeCharacterRealStats", "SPD", "PT2", "PT3", "DNK", "STM", "STL", "BLK", "RBD",
    "LegendaryAlleyOopVariations", "LegendaryShootVariations", "LegendaryBlockingVariations",
    "LegendaryDunkVariations", "LegendaryFingerRollVariations",
    "LegendaryAutoAlleyOopVariations", "LegendaryReboundVariations",
    "LegendaryPassVariations", "LegendaryDribbleVariations", "CharacterSoundLibrary",
    "Rarity", "ItemIcon", "ItemID", "bAvailableInEnvelopes", "SoftCurrencyCost",
    "HardCurrencyCost"))}


def clean_value(spec: Field, value):
    """Clamp and convert one value to what the blueprint stores."""
    if spec.kind == "enum":
        text = str(value).strip().rsplit("::", 1)[-1]
        for choice in spec.choices:
            if choice.lower() == text.replace(" ", "").lower():
                return choice
        raise PG2RosterError(f"{spec.label}: {value!r} is not one of {', '.join(spec.choices)}")
    if spec.kind == "bool":
        if isinstance(value, str):
            text = value.strip().lower()
            if text not in ("true", "false", "yes", "no", "1", "0", "1.0", "0.0"):
                raise PG2RosterError(f"{spec.label}: {value!r} is not yes or no")
            return text in ("true", "yes", "1", "1.0")
        return bool(value)
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise PG2RosterError(f"{spec.label}: {value!r} is not a number") from None
    if number != number:
        raise PG2RosterError(f"{spec.label}: not a number")
    number = max(spec.minimum, min(spec.maximum, number))
    return int(round(number)) if spec.kind == "int" else roster.as_float32(number)


def same_value(spec: Field, a, b) -> bool:
    if a is None or b is None:
        return a is b
    if spec.kind == "float":
        # Seven digits: what a CSV cell keeps of a float32.
        return f"{float(a):.6g}" == f"{float(b):.6g}"
    return a == b


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

@dataclass
class ParsedBlueprint:
    package: pg2.Package420
    blob: bytes                                  # the class-default object
    properties: list[roster.Property]
    parent: str                                  # content path, "" for a native parent

    def find(self, name: str, index: int = 0) -> roster.Property | None:
        for p in self.properties:
            if p.name == name and p.array_index == index:
                return p
        return None

    def value(self, name: str, index: int = 0):
        """Decoded value, or None when this blueprint does not store it."""
        p = self.find(name, index)
        return None if p is None else self._decode(p)

    def _name_at(self, at: int) -> str:
        i, n = struct.unpack_from("<ii", self.blob, at)
        text = self.package.names[i]
        return text if n == 0 else f"{text}_{n - 1}"

    def _decode(self, p: roster.Property):
        b, at = self.blob, p.value_at
        if p.type == "IntProperty":
            return struct.unpack_from("<i", b, at)[0]
        if p.type == "FloatProperty":
            return struct.unpack_from("<f", b, at)[0]
        if p.type == "BoolProperty":
            return bool(p.extra)
        if p.type == "StrProperty":
            return upackage.decode_fstring(b, at)[0]
        if p.type in ("EnumProperty", "NameProperty", "SoftObjectProperty"):
            return self._name_at(at)
        if p.type == "ObjectProperty":
            return self.package.resolve(struct.unpack_from("<i", b, at)[0])
        if p.type == "StructProperty" and p.extra == "Vector2D":
            return struct.unpack_from("<2f", b, at)
        if p.type == "ArrayProperty" and p.extra in ("EnumProperty", "SoftObjectProperty"):
            count = struct.unpack_from("<i", b, at)[0]
            step = (p.size - 4) // count if count else 0
            return [self._name_at(at + 4 + step * i) for i in range(count)]
        return None

    def get(self, key: str):
        """A `Field`'s value as the editor shows it, or None when not stored."""
        spec = ALL_FIELDS[key]
        value = self.value(spec.property_name, spec.index)
        if value is None:
            return None
        if spec.part >= 0:
            return value[spec.part]
        if spec.kind == "enum":
            return value.rsplit("::", 1)[-1]
        return value

    def text(self, name: str) -> tuple[str, str] | None:
        """("table", key) or ("text", source) of an FText property."""
        p = self.find(name)
        if p is None or p.type != "TextProperty":
            return None
        history = struct.unpack_from("<b", self.blob, p.value_at + 4)[0]
        if history == 11:                         # string table: FName table, FString key
            return "table", upackage.decode_fstring(self.blob, p.value_at + 13)[0]
        return "text", pg2._text_source(self.blob, p.value_at, p.size)

    @property
    def team(self) -> str:
        return (self.value("Team") or "").removesuffix("_C")


def parse_player(uasset: bytes, uexp: bytes) -> ParsedBlueprint:
    """Parse a parameters or team blueprint."""
    try:
        package = pg2.read_package_420(uasset, uexp)
    except (pg2.PG2Error, struct.error, IndexError) as exc:
        raise PG2RosterError(f"not a readable PG2 package: {exc}") from exc
    index = next((i for i, e in enumerate(package.exports)
                  if e.object_name.startswith("Default__")), -1)
    if index < 0:
        raise PG2RosterError("the package has no class-default object")
    blob = package.export_blob(index)
    properties = roster.walk_properties(blob, package.names, 0)
    if properties is None:
        raise PG2RosterError("the property list could not be read")
    parent = ""
    for e in package.exports:
        if package.class_of(e) == "BlueprintGeneratedClass":
            path = package.import_package(e.super_index)
            if path.startswith("/Game/"):
                parent = path[len("/Game/"):]
    return ParsedBlueprint(package, blob, properties, parent)


def read_biographies(uasset: bytes, uexp: bytes) -> dict[str, str]:
    """`Loc_Biographies`: trivia key -> English text."""
    package = pg2.read_package_420(uasset, uexp)
    blob = package.export_blob(0)
    p = 12                                        # "None", then the no-guid int
    _, used = upackage.decode_fstring(blob, p)
    p += used
    count = struct.unpack_from("<i", blob, p)[0]
    p += 4
    out = {}
    for _ in range(count):
        key, used = upackage.decode_fstring(blob, p)
        p += used
        out[key], used = upackage.decode_fstring(blob, p)
        p += used
    return out


# --------------------------------------------------------------------------
# editing
# --------------------------------------------------------------------------

class PlayerEditor:
    """Stages property changes on one blueprint and rebuilds the pair."""

    def __init__(self, uasset: bytes, uexp: bytes):
        self.parsed = parse_player(uasset, uexp)
        try:
            self.pkg = pg2pkg.Package.from_parts(uasset, uexp)
        except pg2pkg.PackageError as exc:
            raise PG2RosterError(f"not a readable PG2 package: {exc}") from exc
        self.cdo = self.pkg.default_object()
        blob, props = self.parsed.blob, self.parsed.properties
        # [name, array index, tag bytes, value bytes]
        self.items = [[p.name, p.array_index, blob[p.tag_at:p.value_at],
                       blob[p.value_at:p.value_at + p.size]] for p in props]
        self.end = blob[props[-1].value_at + props[-1].size:] if props else blob

    def _find(self, name: str, index: int = 0):
        return next((i for i in self.items if i[0] == name and i[1] == index), None)

    def _put(self, name: str, kind: str, value: bytes, extra: bytes = b"",
             index: int = 0) -> None:
        tag = (self.pkg.fname_bytes(name) + self.pkg.fname_bytes(kind)
               + struct.pack("<ii", len(value), index) + extra + b"\x00")
        found = self._find(name, index)
        if found is not None:
            if found[2][8:16] != tag[8:16]:
                raise PG2RosterError(f"{name} is stored with an unexpected type")
            found[2:] = [tag, value]
            return
        rank = (_ORDER.get(name, len(_ORDER)), index)
        at = next((i for i, item in enumerate(self.items)
                   if (_ORDER.get(item[0], -1), item[1]) > rank), len(self.items))
        self.items.insert(at, [name, index, tag, value])

    def set_field(self, key: str, value, current: tuple | None = None) -> None:
        """Set one `Field`. `current` is the (low, high) a new range starts from."""
        spec = ALL_FIELDS.get(key)
        if spec is None:
            raise PG2RosterError(f"unknown field {key}")
        value = clean_value(spec, value)
        name = spec.property_name
        if spec.part >= 0:
            found = self._find(name, spec.index)
            pair = list(struct.unpack("<2f", found[3]) if found else current or
                        REAL_STATS[spec.index][2:4])
            pair[spec.part] = value
            self._put(name, "StructProperty", struct.pack("<2f", *pair),
                      self.pkg.fname_bytes("Vector2D") + bytes(16), spec.index)
        elif spec.kind == "int":
            self._put(name, "IntProperty", struct.pack("<i", value))
        elif spec.kind == "float":
            self._put(name, "FloatProperty", struct.pack("<f", value))
        elif spec.kind == "bool":
            self._put(name, "BoolProperty", b"", bytes([value]))
        else:
            self._put(name, "EnumProperty", self.pkg.fname_bytes(f"{spec.enum}::{value}"),
                      self.pkg.fname_bytes(spec.enum))

    def set_int(self, name: str, value: int) -> None:
        self._put(name, "IntProperty", struct.pack("<i", int(value)))

    def set_string(self, name: str, text: str) -> None:
        self._put(name, "StrProperty", upackage.encode_fstring(text))

    def set_soft_path(self, name: str, path: str) -> None:
        """Repoint a stored soft object path such as `HeadMeshAP`."""
        if self._find(name) is None:
            raise PG2RosterError(f"{name} is not stored in this blueprint")
        self._put(name, "SoftObjectProperty", self.pkg.fname_bytes(path) + struct.pack("<i", 0))

    def set_text(self, name: str, text: str, key: str) -> None:
        """Give an FText property literal text under a key of its own, so the
        game's translation tables cannot swap the shipped text back in."""
        self._put(name, "TextProperty", roster.encode_text(0, 0, "", key, text))

    def set_team(self, team: str) -> None:
        """Point `Team` at another team blueprint."""
        pkg = self.pkg
        path, cls, cdo = f"/Game/{TEAMS_DIR}{team}", f"{team}_C", f"Default__{team}_C"
        found = self._find("Team")
        if found is None:
            # The player inherits the Hawks: import the team as other players do.
            package = pkg.add_import("/Script/CoreUObject", "Package", 0, path)
            index = pkg.add_import("/Script/Engine", "BlueprintGeneratedClass", package, cls)
            pkg.add_import(path, cls, package, cdo)
            pkg.add_dependency(self.cdo, index)
            self._put("Team", "ObjectProperty", struct.pack("<i", index))
            return
        index = struct.unpack("<i", found[3])[0]
        if index >= 0:
            raise PG2RosterError("the Team reference does not point at an import")
        # Renaming the imports in place keeps the loader's dependencies right.
        old, entry = pkg.object_name(index), pkg.imports[-index - 1]
        for other in pkg.imports:                 # Default__<team>_C, if present
            if pkg.text(other.object_name) == f"Default__{old}":
                other.class_package, other.class_name = pkg.fname(path), pkg.fname(cls)
                other.object_name = pkg.fname(cdo)
        pkg.imports[-entry.outer_index - 1].object_name = pkg.fname(path)
        entry.object_name = pkg.fname(cls)

    def to_files(self) -> Files:
        data = b"".join(t + v for _, _, t, v in self.items) + self.end
        if data != self.pkg.payload(self.cdo):
            self.pkg.set_raw_payload(self.cdo, data)    # holds no file offsets
        return self.pkg.to_parts()


def _text_key(uid: str, what: str) -> str:
    return f"NBPG_{uid}_{what}".upper()


def edit_player(uasset: bytes, uexp: bytes, edits: dict | None = None,
                identity: dict | None = None) -> Files:
    """Apply field edits and identity changes; returns the new pair.

    Every key given is written, inserted when the blueprint inherits it.
    With nothing to change the input comes back untouched.
    """
    edits, identity = edits or {}, {k: v for k, v in (identity or {}).items() if v is not None}
    unknown = set(identity) - set(IDENTITY_KEYS)
    if unknown:
        raise PG2RosterError(f"unknown identity field {sorted(unknown)[0]}")
    if not edits and not identity:
        return uasset, uexp
    editor = PlayerEditor(uasset, uexp)
    for key, value in edits.items():
        editor.set_field(key, value)
    if "first_name" in identity or "last_name" in identity:
        first, last = roster.split_name(editor.parsed.value("CharacterName") or "")
        full = " ".join(p for p in (str(identity.get("first_name", first)).strip(),
                                    str(identity.get("last_name", last)).strip()) if p)
        if not full:
            raise PG2RosterError("a player needs a name")
        editor.set_string("CharacterName", full)
    if "short_name" in identity:
        editor.set_string("ShortCharacterName", str(identity["short_name"]))
    if "team" in identity:
        editor.set_team(str(identity["team"]))
    uid = editor.parsed.value("ItemID") or "PLAYER"
    for key, prop in _TEXTS.items():
        if key in identity:
            editor.set_text(prop, str(identity[key]), _text_key(uid, prop))
    return editor.to_files()


def rename_team(uasset: bytes, uexp: bytes, name: str | None = None,
                short_name: str | None = None) -> Files:
    """A team blueprint with new display names."""
    editor = PlayerEditor(uasset, uexp)
    uid = "TEAM_" + (editor.parsed.value("ID") or "X")
    if name:
        editor.set_text("Name", name, _text_key(uid, "Name"))
    if short_name:
        editor.set_text("ShortName", short_name, _text_key(uid, "ShortName"))
    return editor.to_files()


# --------------------------------------------------------------------------
# listing and resolving
# --------------------------------------------------------------------------

@dataclass
class ResolvedField:
    spec: Field
    value: object
    source: str          # asset that supplies the value, or ENGINE_DEFAULT
    stored: bool         # this blueprint stores it itself

    @property
    def inherited(self) -> bool:
        return not self.stored


@dataclass
class PlayerEntry:
    asset: str
    file_name: str       # "104_LeBron_James"
    index: int           # CharacterIndex
    uid: str             # ItemID "01CH0104", how the save names him
    name: str
    short_name: str
    team: str
    body_type: str
    rarity: str          # Common / Epic / Legendary
    parent: str
    bloodlines: tuple    # which content grants him
    in_roster: bool      # listed by the game; five leftovers are not
    in_packs: bool = True  # card packs can hold him

    @property
    def is_variant(self) -> bool:
        return self.parent != DEFAULT_PLAYER

    @property
    def sort_key(self) -> str:
        return self.name.lower()


@dataclass
class TeamEntry:
    team: str            # blueprint name, "ChicagoBulls"
    asset: str
    name: str
    short_name: str
    conference: str
    order: int           # position in the game's own team list, -1 if absent


def archive_reader(archive: pg2.PG2Archive) -> Reader:
    return lambda asset: (archive.read_file(asset + ".uasset"),
                          archive.read_file(asset + ".uexp"))


def _chain(read: Reader, asset: str, cache: dict) -> list[tuple[str, ParsedBlueprint]]:
    out, current = [], asset
    while current and current not in (a for a, _ in out) and len(out) < 8:
        if current not in cache:
            cache[current] = parse_player(*read(current))
        out.append((current, cache[current]))
        current = cache[current].parent
    return out


def resolve(read: Reader, asset: str, cache: dict | None = None) -> dict[str, ResolvedField]:
    """Every field with inheritance resolved up the class chain."""
    chain = _chain(read, asset, {} if cache is None else cache)
    out = {}
    for spec in FIELDS:
        entry = ResolvedField(spec, spec.default, ENGINE_DEFAULT, False)
        for path, bp in chain:
            value = bp.get(spec.key)
            if value is not None:
                entry = ResolvedField(spec, value, path, path == asset)
                break
        out[spec.key] = entry
    return out


def resolve_identity(read: Reader, asset: str, biographies: dict[str, str],
                     cache: dict | None = None) -> dict[str, str]:
    chain = [bp for _, bp in _chain(read, asset, {} if cache is None else cache)]

    def first(name):
        return next((v for v in (bp.value(name) for bp in chain) if v), "")

    given, family = roster.split_name(first("CharacterName"))
    out = {"first_name": given, "last_name": family,
           "short_name": first("ShortCharacterName"),
           "team": next((bp.team for bp in chain if bp.team), "")}
    for key, prop in _TEXTS.items():
        found = next((t for t in (bp.text(prop) for bp in chain) if t), ("text", ""))
        out[key] = biographies.get(found[1], "") if found[0] == "table" else found[1]
    return out


def real_stats(fields: dict[str, ResolvedField]) -> dict[str, float]:
    """The in-play numbers a player's base ratings give.

    Linear between the range's ends at 25 and 99. The two ends and the clamp
    are the game's data; the straight line and which rating drives which stat
    are inferred. Level and challenge bonuses come on top.
    """
    out = {}
    for name, label, _, _, _, stat in REAL_STATS:
        if label:
            low, high = fields[f"{name}.low"].value, fields[f"{name}.high"].value
            rating = max(STAT_FLOOR, min(STAT_CEILING, fields[stat].value))
            out[name] = low + (high - low) * (rating - STAT_FLOOR) / (STAT_CEILING - STAT_FLOOR)
    return out


def overall(fields: dict[str, ResolvedField]) -> int:
    return round(sum(fields[k].value for k in RATING_KEYS) / len(RATING_KEYS))


# --------------------------------------------------------------------------
# the roster list, and adding a player
# --------------------------------------------------------------------------

_ENTRY_STRUCT_HEAD = 4 + 8 + 8 + 8 + 8 + 16 + 1       # count, then the inner tag


def read_roster_list(uasset: bytes, uexp: bytes) -> list[str]:
    """Content paths listed in a `Characters` array, in order."""
    bp = parse_player(uasset, uexp)
    p = bp.find("Characters")
    if p is None or p.extra != "StructProperty":
        raise PG2RosterError("no Characters array")
    count = struct.unpack_from("<i", bp.blob, p.value_at)[0]
    at, out = p.value_at + _ENTRY_STRUCT_HEAD, []
    for _ in range(count):
        element = roster.walk_properties(bp.blob, bp.package.names, at)
        if not element or element[0].name != "CharacterParamsClass":
            raise PG2RosterError("a roster entry could not be read")
        out.append(bp._decode(element[0]).split(".", 1)[0].removeprefix("/Game/"))
        at = element[-1].value_at + element[-1].size + 8
    if at != p.value_at + p.size:
        raise PG2RosterError("the roster array does not end where it should")
    return out


def add_to_roster_list(uasset: bytes, uexp: bytes, assets: Iterable[str]) -> Files:
    """`DefaultContentInstallable` with players appended. Entries are soft
    paths, so unlike PG1 no imports are needed."""
    listed = set(read_roster_list(uasset, uexp))
    new = [a for a in dict.fromkeys(assets) if a not in listed]
    if not new:
        return uasset, uexp
    editor = PlayerEditor(uasset, uexp)
    item, pkg = editor._find("Characters"), editor.pkg
    body = bytearray(item[3])
    for asset in new:
        path = f"/Game/{asset}.{asset.rsplit('/', 1)[-1]}_C"
        body += (pkg.fname_bytes("CharacterParamsClass") + pkg.fname_bytes("SoftObjectProperty")
                 + struct.pack("<ii", 12, 0) + b"\x00" + pkg.fname_bytes(path)
                 + struct.pack("<i", 0) + pkg.fname_bytes("None"))
    struct.pack_into("<i", body, 0, struct.unpack_from("<i", body, 0)[0] + len(new))
    struct.pack_into("<i", body, 4 + 16, len(body) - _ENTRY_STRUCT_HEAD)
    tag = bytearray(item[2])
    struct.pack_into("<i", tag, 16, len(body))
    item[2:] = [bytes(tag), bytes(body)]
    return editor.to_files()


def file_name_for(index: int, first: str, last: str) -> str:
    stem = "_".join(p for p in (re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_")
                                for t in (first, last)) if p) or "Player"
    # Unreal stores a trailing "_7" apart from the name; avoid it.
    return f"{index:03d}_{stem}" + ("_P" if re.search(r"(^|_)\d+$", stem) else "")


def clone_player(uasset: bytes, uexp: bytes, donor: str, index: int, first: str,
                 last: str, short_name: str = "", team: str = "",
                 paths: dict[str, str] | None = None) -> tuple[str, Files]:
    """A new player copied from `donor`. Returns (asset, files).

    He keeps the donor's ratings, looks, price and bloodlines, so he is
    obtained exactly as the donor is. `paths` repoints soft paths
    (`HeadMeshAP`, `CardWidgetImageSelected`, ...).
    """
    old = donor.rsplit("/", 1)[-1]
    new = file_name_for(index, first, last)
    if not 1 <= index <= 999:
        raise PG2RosterError("character slots run from 1 to 999")
    if not (first.strip() or last.strip()):
        raise PG2RosterError("a player needs a name")
    editor = PlayerEditor(uasset, uexp)
    if editor.parsed.parent != DEFAULT_PLAYER:
        raise PG2RosterError(f"{old} is an alternate-team entry; use the main one")
    if old == new:
        raise PG2RosterError("the new player would overwrite its donor")
    try:
        editor.pkg.rename_package(f"/Game/{donor}", f"/Game/{PARAMETERS_DIR}{new}")
    except pg2pkg.PackageError as exc:
        raise PG2RosterError(str(exc)) from exc
    editor.set_int("CharacterIndex", index)
    editor.set_string("ItemID", f"01CH{index:04d}")
    editor.set_string("CharacterName", f"{first.strip()} {last.strip()}".strip())
    editor.set_string("ShortCharacterName", short_name or
                      (f"{first.strip()[0]}. {last.strip()}" if first.strip() and last.strip()
                       else (first or last).strip()))
    if team:
        editor.set_team(team)
    for name, path in (paths or {}).items():
        editor.set_soft_path(name, path)
    return PARAMETERS_DIR + new, editor.to_files()


# --------------------------------------------------------------------------
# the whole roster, with staged edits
# --------------------------------------------------------------------------

class PG2Roster:
    """The shipped roster plus staged edits. `build()` gives the files to pack.

    Edits are kept as plain values (`state()` is JSON-ready) and always applied
    to the shipped files, so they never stack. An edit equal to the shipped
    value is dropped.
    """

    def __init__(self, archive: pg2.PG2Archive, state: dict | None = None):
        self.archive = archive
        self._original: Reader = archive_reader(archive)
        self._shipped_cache: dict = {}
        self._cache: dict = {}
        self._files: dict[str, Files] = {}
        self._players: list[PlayerEntry] | None = None
        self._teams: list[TeamEntry] | None = None
        self._bios: dict[str, str] | None = None
        self.edits: dict[str, dict] = {}         # asset -> {"edits", "identity"}
        self.team_names: dict[str, dict] = {}    # team -> {"name", "short_name"}
        self.added: dict[str, dict] = {}         # asset -> clone_player arguments
        if state:
            self.edits = {a: {"edits": dict(r.get("edits", {})),
                              "identity": dict(r.get("identity", {}))}
                          for a, r in state.get("players", {}).items()}
            self.team_names = {t: dict(r) for t, r in state.get("teams", {}).items()}
            self.added = {a: dict(r) for a, r in state.get("added", {}).items()}

    def state(self) -> dict:
        return json.loads(json.dumps(
            {"players": self.edits, "teams": self.team_names, "added": self.added}))

    # ---- reading

    def _base(self, asset: str) -> Files:
        """The file edits start from: shipped, or the clone for an added player."""
        if asset in self.added:
            args = dict(self.added[asset])
            return clone_player(*self._original(args["donor"]), **args)[1]
        return self._original(asset)

    def read(self, asset: str) -> Files:
        """A blueprint with its staged edits applied."""
        if asset not in self._files:
            row = self.edits.get(asset)
            files = self._base(asset)
            if row:
                files = edit_player(*files, row["edits"], self._full_identity(asset, row))
            self._files[asset] = files
        return self._files[asset]

    def _full_identity(self, asset: str, row: dict) -> dict:
        """Half a name edit needs the other half, which may be inherited."""
        identity = dict(row["identity"])
        if "first_name" in identity or "last_name" in identity:
            shipped = self.identity(asset, original=True)
            for key in ("first_name", "last_name"):
                identity.setdefault(key, shipped[key])
        return identity

    def _changed(self, asset: str) -> None:
        self._files.pop(asset, None)
        self._cache.pop(asset, None)
        self._players = None

    @property
    def biographies(self) -> dict[str, str]:
        if self._bios is None:
            self._bios = read_biographies(*self._original(BIOGRAPHIES))
        return self._bios

    def assets(self) -> list[str]:
        """Every player blueprint, shipped and added."""
        found = {f[:-len(".uasset")] for f in self.archive.files
                 if f.startswith(PARAMETERS_DIR) and f.endswith(".uasset")
                 and not f[len(PARAMETERS_DIR):].startswith("_")}
        return sorted(found | set(self.added))

    def players(self) -> list[PlayerEntry]:
        if self._players is None:
            listed = set(read_roster_list(*self._original(ROSTER_LIST))) | set(self.added)
            out = []
            for asset in self.assets():
                chain = [bp for _, bp in _chain(self.read, asset, self._cache)]

                def first(name, chain=chain):
                    return next((v for v in (b.value(name) for b in chain)
                                 if v is not None), None)

                out.append(PlayerEntry(
                    asset, asset.rsplit("/", 1)[-1], first("CharacterIndex") or 0,
                    first("ItemID") or "", first("CharacterName") or "",
                    first("ShortCharacterName") or "",
                    next((b.team for b in chain if b.team), ""),
                    (first("BodyType") or "SmallSlim").rsplit("::", 1)[-1],
                    (first("Rarity") or "Common").rsplit("::", 1)[-1], chain[0].parent,
                    tuple(b.rsplit("::", 1)[-1] for b in first("Bloodlines") or ()),
                    asset in listed, first("bAvailableInEnvelopes") is not False))
            self._players = sorted(out, key=lambda e: (e.sort_key, e.index))
        return self._players

    def fields(self, asset: str, original: bool = False) -> dict[str, ResolvedField]:
        if original:
            return resolve(self._base, asset, self._shipped_cache)
        return resolve(self.read, asset, self._cache)

    def identity(self, asset: str, original: bool = False) -> dict[str, str]:
        if original:
            return resolve_identity(self._base, asset, self.biographies, self._shipped_cache)
        return resolve_identity(self.read, asset, self.biographies, self._cache)

    # ---- teams

    def teams(self) -> list[TeamEntry]:
        """Teams a player can be put on, in the game's own order."""
        if self._teams is None:
            listing = parse_player(*self._original(CORE_LIST)).value("Teams")
            order = [t.rsplit(".", 1)[-1].removesuffix("_C") for t in listing]
            self._teams = []
            for team in order:
                if team == "YourTeam":            # the user's own line-up, not a club
                    continue
                bp = parse_player(*self._original(TEAMS_DIR + team))
                names = [(bp.text(n) or ("", ""))[1] for n in ("Name", "ShortName")]
                self._teams.append(TeamEntry(
                    team, TEAMS_DIR + team, names[0], names[1],
                    (bp.value("Conference") or "").rsplit("::", 1)[-1], order.index(team)))
        out = []
        for t in self._teams:
            row = self.team_names.get(t.team, {})
            out.append(TeamEntry(t.team, t.asset, row.get("name", t.name),
                                 row.get("short_name", t.short_name), t.conference, t.order))
        return out

    def find_team(self, text: str) -> str | None:
        """A team by blueprint name or shown name."""
        key = pg2.normalise_name(text)
        for t in self.teams():
            if key and key in (pg2.normalise_name(t.team), pg2.normalise_name(t.name)):
                return t.team
        return None

    def rename_team(self, team: str, name: str = "", short_name: str = "") -> None:
        """Blank or shipped names restore the shipped ones."""
        self.teams()
        shipped = next((t for t in self._teams if t.team == team), None)
        if shipped is None:
            raise PG2RosterError(f"unknown team {team}")
        row = {k: v.strip() for k, v, old in (("name", name, shipped.name),
                                              ("short_name", short_name, shipped.short_name))
               if v.strip() and v.strip() != old}
        self.team_names.pop(team, None)
        if row:
            self.team_names[team] = row

    def move_players_to_team(self, assets: Iterable[str], team: str) -> int:
        return sum(self.edit(a, identity={"team": team}) for a in list(assets))

    # ---- edits

    def edit(self, asset: str, edits: dict | None = None, identity: dict | None = None,
             merge: bool = True) -> bool:
        """Stage changes; True if the player's staged edits changed.

        `merge` False replaces the edits he already has.
        """
        if asset not in self.added and not self.archive.has(asset):
            raise PG2RosterError(f"{asset} is not a player")
        before = self.edits.get(asset, {"edits": {}, "identity": {}})
        new_edits = dict(before["edits"]) if merge else {}
        new_identity = dict(before["identity"]) if merge else {}
        shipped = self.fields(asset, original=True)
        for key, value in (edits or {}).items():
            if key not in ALL_FIELDS:
                raise PG2RosterError(f"unknown field {key}")
            spec = ALL_FIELDS[key]
            old = shipped[key].value
            new_edits.pop(key, None)
            # Compared before clamping too, so a shipped oddity is left alone.
            if not same_value(spec, value, old):
                value = clean_value(spec, value)
                if not same_value(spec, value, old):
                    new_edits[key] = value
        shipped_identity = self.identity(asset, original=True) if identity else {}
        for key, value in (identity or {}).items():
            if key not in IDENTITY_KEYS:
                raise PG2RosterError(f"unknown identity field {key}")
            if value is None:
                continue
            value = str(value)
            if key == "team":
                found = self.find_team(value)
                if found is None:
                    raise PG2RosterError(f"unknown team {value}")
                value = found
            new_identity.pop(key, None)
            if value != shipped_identity[key]:
                new_identity[key] = value
        row = {"edits": new_edits, "identity": new_identity}
        if row == before:
            return False
        if new_edits or new_identity:
            self.edits[asset] = row
        else:
            self.edits.pop(asset, None)
        self._changed(asset)
        return True

    def restore(self, asset: str) -> bool:
        """Drop a player's edits. An added player stays."""
        found = self.edits.pop(asset, None) is not None
        self._changed(asset)
        return found

    def copy_player(self, source: str, target: str, keys: Iterable[str] | None = None,
                    include_identity: bool = False) -> bool:
        if source == target:
            raise PG2RosterError("source and target are the same player")
        fields = self.fields(source)
        return self.edit(target, {k: fields[k].value for k in (keys or ALL_FIELDS)},
                         self.identity(source) if include_identity else None)

    def apply_to_all(self, values: dict, assets: Iterable[str] | None = None) -> int:
        return sum(self.edit(a, values) for a in list(assets or self.assets()))

    def randomize_ratings(self, assets: Iterable[str], seed: int, spread: int = 8) -> int:
        """Move every rating by up to `spread`, the same way for the same seed.

        Stays within 25-75 so level-ups still count, unless he ships outside it.
        """
        rng = random.Random(seed)
        changed = 0
        for asset in sorted(assets):
            shipped = self.fields(asset, original=True)
            values = {}
            for key in RATING_KEYS:
                v = shipped[key].value
                values[key] = max(min(STAT_FLOOR, v),
                                  min(max(75, v), v + rng.randint(-spread, spread)))
            changed += self.edit(asset, values)
        return changed

    # ---- added players

    def next_free_slot(self) -> int:
        used = {p.index for p in self.players()}
        return next(i for i in range(max(used) + 1, 1000) if i not in used)

    def add_player(self, donor: str, first: str, last: str, short_name: str = "",
                   team: str = "", index: int | None = None,
                   paths: dict[str, str] | None = None) -> str:
        """Stage a new player and return his asset."""
        if index is None:
            index = self.next_free_slot()
        if index in {p.index for p in self.players()}:
            raise PG2RosterError(f"slot {index} is taken")
        if team:
            found = self.find_team(team)
            if found is None:
                raise PG2RosterError(f"unknown team {team}")
            team = found
        args = dict(donor=donor, index=index, first=first, last=last,
                    short_name=short_name, team=team, paths=dict(paths or {}))
        asset, _ = clone_player(*self._original(donor), **args)
        self.added[asset] = args
        self._shipped_cache.pop(asset, None)
        self._changed(asset)
        return asset

    def remove_added(self, asset: str) -> None:
        """Unstage an added player. If the game has already saved him, removing
        him may leave the save naming a character that no longer exists."""
        if self.added.pop(asset, None) is None:
            raise PG2RosterError("only added players can be removed")
        self.edits.pop(asset, None)
        self._shipped_cache.pop(asset, None)
        self._changed(asset)

    # ---- output

    def build(self) -> dict[str, bytes]:
        """Changed files, by path relative to `NBAPlaygrounds2/Content/`."""
        out: dict[str, bytes] = {}

        def put(asset, files):
            out[asset + ".uasset"], out[asset + ".uexp"] = files

        for asset in sorted(set(self.edits) | set(self.added)):
            put(asset, self.read(asset))
        for team, row in sorted(self.team_names.items()):
            put(TEAMS_DIR + team, rename_team(*self._original(TEAMS_DIR + team), **row))
        if self.added:
            put(ROSTER_LIST, add_to_roster_list(*self._original(ROSTER_LIST),
                                                sorted(self.added)))
        return out

    # ---- files

    def export(self, path: str | Path, assets: Iterable[str] | None = None) -> int:
        """Write players to .json or .csv. Returns how many."""
        path = Path(path)
        rows = []
        for asset in assets if assets is not None else [p.asset for p in self.players()]:
            fields = self.fields(asset)
            rows.append({
                "file": asset.rsplit("/", 1)[-1], **self.identity(asset),
                "stats": {k: float(f"{f.value:.7g}") if f.spec.kind == "float" else f.value
                          for k, f in fields.items()},
                "inherited": sorted(k for k, f in fields.items() if f.inherited)})
        if path.suffix.lower() == ".csv":
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                w = csv.DictWriter(fh, ["file", *IDENTITY_KEYS, *ALL_FIELDS])
                w.writeheader()
                for r in rows:
                    w.writerow({"file": r["file"], **{k: r[k] for k in IDENTITY_KEYS},
                                **r["stats"]})
        else:
            path.write_text(json.dumps({"format": FORMAT, "version": FORMAT_VERSION,
                                        "players": rows}, indent=2, ensure_ascii=False),
                            encoding="utf-8")
        return len(rows)

    def import_file(self, path: str | Path, merge: bool | None = None) -> dict:
        """Apply a .json or .csv file.

        Rows are matched on `file`, or on `player` / first and last name for a
        hand-written sheet, which then only adds to the edits already staged.
        Returns {"applied", "unchanged", "unmatched", "errors"}.
        """
        path = Path(path)
        try:
            if path.suffix.lower() == ".csv":
                with open(path, newline="", encoding="utf-8-sig") as fh:
                    raw = list(csv.DictReader(fh))
                rows = [{**r, "stats": {k: r[k] for k in ALL_FIELDS
                                        if (r.get(k) or "").strip()}} for r in raw]
            else:
                blob = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(blob, dict):
                    if blob.get("format") != FORMAT:
                        raise PG2RosterError(f"{path.name} is not a PG2 roster file")
                    blob = blob["players"]
                rows = [dict(r) for r in blob]
        except PG2RosterError:
            raise
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise PG2RosterError(f"could not read {path.name}: {exc}") from exc
        if not rows:
            raise PG2RosterError(f"{path.name} contains no players")
        players = self.players()
        by_file = {p.file_name: p.asset for p in players}
        sheet = not any(r.get("file") for r in rows)
        merge = sheet if merge is None else merge
        result: dict = {"applied": 0, "unchanged": 0, "unmatched": [], "errors": []}
        for row in rows:
            asset = by_file.get(str(row.get("file") or "").strip())
            if sheet:
                asset = self._match(row, players)
            if not asset:
                result["unmatched"].append(str(row.get("file") or row.get("player")
                                               or row.get("last_name") or "?"))
                continue
            skip = set(row.get("inherited") or ())
            stats = {k: v for k, v in (row.get("stats") or {}).items()
                     if k in ALL_FIELDS and k not in skip and v not in (None, "")}
            identity = {k: row[k] for k in IDENTITY_KEYS if row.get(k) not in (None, "")}
            if sheet:                             # the name finds him; not a rename
                identity.pop("first_name", None)
                identity.pop("last_name", None)
            try:
                changed = self.edit(asset, stats, identity, merge=merge)
                result["applied" if changed else "unchanged"] += 1
            except PG2RosterError as exc:
                result["errors"].append((asset, str(exc)))
        return result

    def _match(self, row: dict, players: list[PlayerEntry]) -> str | None:
        name = row.get("player") or f"{row.get('first_name') or ''} {row.get('last_name') or ''}"
        key = re.sub(r"[^a-z0-9]", "", str(name).lower())
        hits = [p for p in players if key and re.sub(r"[^a-z0-9]", "", p.name.lower()) == key]
        if row.get("current_team"):
            team = self.find_team(str(row["current_team"]))
            hits = [p for p in hits if p.team == team]
        if len(hits) > 1:
            hits = [p for p in hits if not p.is_variant] or hits
        return hits[0].asset if len(hits) == 1 else None


def list_players(archive: pg2.PG2Archive) -> list[PlayerEntry]:
    return PG2Roster(archive).players()


def list_teams(archive: pg2.PG2Archive) -> list[TeamEntry]:
    return PG2Roster(archive).teams()
