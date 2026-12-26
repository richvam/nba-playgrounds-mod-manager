"""Player parameter blueprints - the game's roster data.

Every player has a cooked BlueprintGeneratedClass under
`Characters/Blueprints/Parameters/<NNN>_<Name>.uasset`. Its class-default object
carries a tagged property list holding the player's name, team, bio, ratings,
the eight numbers printed on the in-game card, and the trivia shown on it.

The game keeps two separate tiers of ratings:

* **Card stats** (`DNK`, `PT3`, `PT2`, `STL`, `BLK`, `SPD`, `STM`, `RBD`) are the
  0-10 values drawn on the player card. They are display only.
* **Gameplay stats** (`DunkStat`, `TwoPointShotStat`, ...) are the 0-100 values
  that actually drive play.

Editing one does not change the other, so the editor exposes both.

Tagged property layout (UE 4.14):

    FName Name | FName Type | int32 Size | int32 ArrayIndex
    [type-specific tag data]
    uint8 HasPropertyGuid | [16-byte guid if set]
    <Size bytes of value>

Numbers are fixed-width, but names and trivia are inline strings and the team is
an object reference, so edits can resize the export. Everything therefore goes
through `upackage`, which rebuilds the package and repairs every offset.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from . import upackage

BULKDATA_PAYLOAD_AT_END_OF_FILE = 0x1

PROPERTY_TYPES = {
    "IntProperty", "FloatProperty", "BoolProperty", "ByteProperty", "NameProperty",
    "StrProperty", "TextProperty", "ObjectProperty", "StructProperty", "ArrayProperty",
    "EnumProperty", "AssetObjectProperty", "MapProperty", "SetProperty",
    "UInt32Property", "UInt16Property", "Int64Property", "Int16Property",
    "Int8Property", "DoubleProperty", "SoftObjectProperty", "LazyObjectProperty",
    "InterfaceProperty", "DelegateProperty", "ClassProperty",
}

EDITABLE_TYPES = {"IntProperty", "FloatProperty"}

PARAMETERS_DIR = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
TEAMS_DIR = "NBAPlaygrounds/Content/Teams/Blueprints/"
TEAM_PACKAGE_PREFIX = "/Game/Teams/Blueprints/"


@dataclass
class FieldSpec:
    key: str            # property name in the asset
    label: str          # what the UI shows
    kind: str           # "int" or "float"
    minimum: float
    maximum: float
    note: str = ""


# Ordered to match the in-game card: DNK, 3PT, 2PT, STL / BLK, SPD, STM, RBD
CARD_STATS = [
    FieldSpec("DNK", "DNK  Dunk", "int", 0, 10),
    FieldSpec("PT3", "3PT  Three point", "int", 0, 10),
    FieldSpec("PT2", "2PT  Two point", "int", 0, 10),
    FieldSpec("STL", "STL  Steal", "int", 0, 10),
    FieldSpec("BLK", "BLK  Block", "int", 0, 10),
    FieldSpec("SPD", "SPD  Speed", "int", 0, 10),
    FieldSpec("STM", "STM  Stamina", "int", 0, 10),
    FieldSpec("RBD", "RBD  Rebound", "int", 0, 10),
]

GAMEPLAY_STATS = [
    FieldSpec("DunkStat", "Dunk", "int", 0, 100),
    # One shipped player is set to 858, so the ceiling is deliberately loose -
    # clamping to 100 would silently rewrite the game's own data.
    FieldSpec("AlleyOopStat", "Alley-oop", "int", 0, 1000),
    FieldSpec("TwoPointShotStat", "Two point shot", "int", 0, 100),
    FieldSpec("OtherSideShotStat", "Three point shot", "int", 0, 100),
    FieldSpec("ThreePointContest", "Three point contest", "int", 0, 100),
    FieldSpec("StealStat", "Steal", "int", 0, 100),
    FieldSpec("BackStealStat", "Back steal", "int", 0, 100),
    FieldSpec("ReboundStat", "Rebound", "int", 0, 100),
    FieldSpec("BlockStat", "Block", "int", 0, 100),
    FieldSpec("DunkBlockStat", "Dunk block", "int", 0, 100),
    FieldSpec("FingerRollBlockStat", "Finger roll block", "int", 0, 100),
]

MOVEMENT_STATS = [
    FieldSpec("NormalSpeed", "Run speed", "float", 0, 5000),
    FieldSpec("NormalWithBallSpeed", "Run speed (ball)", "float", 0, 5000),
    FieldSpec("SprintSpeed", "Sprint speed", "float", 0, 5000),
    FieldSpec("SprintWithBallSpeed", "Sprint speed (ball)", "float", 0, 5000),
    FieldSpec("DunkStaminaCost", "Dunk stamina cost", "float", 0, 10000),
    FieldSpec("AlleyOopStaminaCost", "Alley-oop stamina cost", "float", 0, 10000),
    FieldSpec("RecoverStaminaPerSec", "Stamina recovery/sec", "float", 0, 10000),
]

BIO_FIELDS = [
    FieldSpec("HeightFeet", "Height - feet", "int", 0, 8),
    FieldSpec("HeightInches", "Height - inches", "int", 0, 11),
    FieldSpec("Weight", "Weight (lbs)", "int", 0, 500),
    FieldSpec("DisplayHeightFeet", "Metric height - m", "int", 0, 3,
              "Shown when the game is set to metric units"),
    FieldSpec("DisplayHeightInches", "Metric height - cm", "int", 0, 99),
    FieldSpec("DisplayWeight", "Metric weight (kg)", "int", 0, 300),
]

SEASON_STATS = [
    FieldSpec("MinutesPerGame", "Minutes per game", "float", 0, 48),
    FieldSpec("PointsPerGame", "Points per game", "float", 0, 100),
    FieldSpec("RebundsPerGame", "Rebounds per game", "float", 0, 50),
    FieldSpec("Assits", "Assists per game", "float", 0, 50),
    FieldSpec("Blocks", "Blocks per game", "float", 0, 50),
    FieldSpec("FieldGoalPercent", "Field goal %", "float", 0, 100),
    FieldSpec("ThreePointPercent", "Three point %", "float", 0, 100),
    FieldSpec("FreeThrowPercent", "Free throw %", "float", 0, 100),
]

FIELD_GROUPS: list[tuple[str, list[FieldSpec], str]] = [
    ("Card stats", CARD_STATS, "The 0-10 numbers printed on the player card."),
    ("Gameplay ratings", GAMEPLAY_STATS, "The 0-100 values that drive actual play."),
    ("Movement", MOVEMENT_STATS, "Unreal units per second, and stamina costs."),
    ("Height and weight", BIO_FIELDS, "Imperial is shown on the card; metric mirrors it."),
    ("Real-life season stats", SEASON_STATS, "Shown on the card's stats page."),
]

ALL_FIELDS: dict[str, FieldSpec] = {
    spec.key: spec for _, specs, _ in FIELD_GROUPS for spec in specs
}

# Free-text identity fields. `FirstName` / `LastName` are halves of the stored
# `CharacterName`; the rest map straight onto properties.
UID = "UID"
FIRST_NAME = "FirstName"
LAST_NAME = "LastName"
SHORT_NAME = "ShortCharacterName"
FULL_NAME = "CharacterName"
TEAM = "Team"

TEXT_PROPERTIES = ("Facts", "DidYouKnow")

# Soft object paths stored as plain FStrings. Between them they decide what a
# player looks like on court and on their card, which is what makes a cloned
# player able to stand on its own rather than mirror the one it came from.
BODY_MESH = "BodyMeshAP"
HEAD_MESH = "HeadMeshAP"
OUTFIT_MESH = "OutfitMeshAP"
SKIN_MATERIAL = "SkinMaterialInstanceAP"
LOBBY_ICON = "LobbyIcon"
ROUND_ICON = "RoundIcon"
LEVELUP_ICON = "LevelupIcon"

MODEL_PROPERTIES = (BODY_MESH, HEAD_MESH, OUTFIT_MESH, SKIN_MATERIAL)
ICON_PROPERTIES = (LOBBY_ICON, ROUND_ICON, LEVELUP_ICON)
ASSET_PATH_PROPERTIES = MODEL_PROPERTIES + ICON_PROPERTIES

CHARACTER_INDEX = "CharacterIndex"
RARITY = "Rarity"
ARCHETYPE = "PlayerArchetype"

IDENTITY_FIELDS = (
    (FIRST_NAME, "First name"),
    (LAST_NAME, "Last name"),
    (SHORT_NAME, "Short name"),
    (TEAM, "Team"),
    ("Facts", "Facts"),
    ("DidYouKnow", "Did you know"),
)
IDENTITY_LABELS = dict(IDENTITY_FIELDS)


@dataclass
class Property:
    name: str
    type: str
    size: int
    array_index: int
    tag_at: int          # offsets are relative to the CDO blob
    value_at: int
    extra: object = None

    @property
    def editable(self) -> bool:
        return self.type in EDITABLE_TYPES and self.size == 4


# --------------------------------------------------------------------------
# tagged properties
# --------------------------------------------------------------------------

def _fname(data: bytes, off: int, names: list[str]) -> tuple[str | None, int]:
    if off + 8 > len(data):
        return None, 0
    index, number = struct.unpack_from("<ii", data, off)
    if 0 <= index < len(names):
        return names[index], number
    return None, 0


def walk_properties(data: bytes, names: list[str], start: int) -> list[Property] | None:
    """Walk a tagged property list. Returns None unless it ends with `None`."""
    out: list[Property] = []
    p = start
    while p + 8 <= len(data):
        name, _ = _fname(data, p, names)
        if name is None:
            return None
        if name == "None":
            return out
        if p + 24 > len(data):
            return None
        type_name, _ = _fname(data, p + 8, names)
        if type_name not in PROPERTY_TYPES:
            return None
        size, array_index = struct.unpack_from("<ii", data, p + 16)
        if not (0 <= size <= 1 << 22 and 0 <= array_index < 1024):
            return None

        q = p + 24
        extra = None
        if type_name == "StructProperty":
            extra = _fname(data, q, names)[0]
            q += 8 + 16                             # struct name + struct guid
        elif type_name in ("ByteProperty", "EnumProperty", "ArrayProperty",
                           "SetProperty", "MapProperty"):
            extra = _fname(data, q, names)[0]
            q += 8
            if type_name == "MapProperty":
                q += 8                              # value type
        elif type_name == "BoolProperty":
            extra = data[q]
            q += 1
        if q >= len(data):
            return None
        has_guid = data[q]
        q += 1
        if has_guid:
            q += 16
        if q + size > len(data):
            return None

        out.append(Property(name, type_name, size, array_index, p, q, extra))
        p = q + size
    return None


def read_value(data: bytes, prop: Property, names: list[str] | None = None):
    if prop.type == "IntProperty":
        return struct.unpack_from("<i", data, prop.value_at)[0]
    if prop.type == "FloatProperty":
        return struct.unpack_from("<f", data, prop.value_at)[0]
    if prop.type == "BoolProperty":
        return bool(prop.extra)
    if prop.type in ("StrProperty", "AssetObjectProperty"):
        return upackage.decode_fstring(data, prop.value_at)[0]
    if prop.type == "ByteProperty":
        # An enum-backed byte stores the literal as an FName, not a raw index.
        if prop.size == 8:
            return _fname(data, prop.value_at, names or [])[0]
        return data[prop.value_at]
    return None


def decode_text(data: bytes, prop: Property) -> tuple[int, int, str, str, str] | None:
    """Decode an FText value: (flags, history type, namespace, key, source)."""
    if prop.type != "TextProperty" or prop.size < 5:
        return None
    flags = struct.unpack_from("<i", data, prop.value_at)[0]
    history = struct.unpack_from("<b", data, prop.value_at + 4)[0]
    if history != 0:                                # only the Base history carries text
        return flags, history, "", "", ""
    p = prop.value_at + 5
    namespace, used = upackage.decode_fstring(data, p); p += used
    key, used = upackage.decode_fstring(data, p); p += used
    source, used = upackage.decode_fstring(data, p); p += used
    return flags, history, namespace, key, source


def encode_text(flags: int, history: int, namespace: str, key: str, source: str) -> bytes:
    body = struct.pack("<i", flags) + struct.pack("<b", history)
    if history != 0:
        return body
    return (body + upackage.encode_fstring(namespace)
            + upackage.encode_fstring(key) + upackage.encode_fstring(source))


# --------------------------------------------------------------------------
# the player asset
# --------------------------------------------------------------------------

@dataclass
class PlayerAsset:
    asset: str
    package: upackage.Package
    cdo_index: int
    blob: bytes
    names: list[str]
    properties: list[Property]
    by_name: dict[str, Property] = field(default_factory=dict)
    parent: str = ""
    trailer: bytes = b""

    @property
    def file_size(self) -> int:
        return self.package.values["bulk_data_start_offset"] + len(self.package.trailer)

    def get(self, key: str, data: bytes | None = None):
        """Value of a property. `data` is accepted for call-site compatibility."""
        prop = self.by_name.get(key)
        return None if prop is None else read_value(self.blob, prop, self.names)

    def text_of(self, key: str) -> str:
        prop = self.by_name.get(key)
        if prop is None:
            return ""
        decoded = decode_text(self.blob, prop)
        return decoded[4] if decoded else ""

    def team(self) -> str:
        """Team blueprint name, e.g. 'OrlandoMagic'."""
        prop = self.by_name.get(TEAM)
        if prop is not None and prop.type == "ObjectProperty" and prop.size >= 4:
            index = struct.unpack_from("<i", self.blob, prop.value_at)[0]
            entry = self.package.import_at(index)
            if entry is not None:
                return self.package.name_text(entry.object_name[0]).removesuffix("_C")
        for name in self.names:
            if name.startswith(TEAM_PACKAGE_PREFIX):
                return name.rsplit("/", 1)[-1]
        return ""

    def values(self, data: bytes | None = None) -> dict[str, object]:
        return {p.name: read_value(self.blob, p, self.names) for p in self.properties
                if p.type in ("IntProperty", "FloatProperty", "StrProperty")}


def _package_to_asset(package_path: str) -> str:
    return "NBAPlaygrounds/Content/" + package_path.removeprefix("/Game/") + ".uasset"


def find_parent(names: list[str], own_asset: str) -> str:
    """The parameters blueprint this one derives from.

    Alternate-team entries such as `306_Walt_Frazier_CLEVELAND` derive from the
    base player (`245_Walt_Frazier`), not from `_Default`, so anything they do
    not override comes from that player's own ratings.
    """
    own = own_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    for name in names:
        if not name.startswith("/Game/Characters/Blueprints/Parameters/"):
            continue
        if name.rsplit("/", 1)[-1] == own:
            continue
        return _package_to_asset(name)
    return ""


def parse_player(data: bytes, asset: str = "") -> PlayerAsset | None:
    """Parse a player parameter blueprint, or None if it is not one."""
    try:
        package = upackage.read_package(data)
    except (upackage.PackageError, ValueError, struct.error):
        return None

    names = package.name_list()
    cdo_index = -1
    for i, export in enumerate(package.exports):
        if package.name_text(export.object_name[0]).startswith("Default__"):
            cdo_index = i
            break
    if cdo_index < 0:
        return None

    blob = package.export_blobs[cdo_index]
    properties = walk_properties(blob, names, 0)
    if properties is None or len(properties) < 3:
        return None
    end = properties[-1].value_at + properties[-1].size if properties else 0
    by_name = {p.name: p for p in properties if p.array_index == 0}
    return PlayerAsset(asset, package, cdo_index, blob, names, properties, by_name,
                       find_parent(names, asset), blob[end:])


# --------------------------------------------------------------------------
# editing
# --------------------------------------------------------------------------

class RosterEditError(ValueError):
    pass


class PlayerEditor:
    """Stages edits to a player asset and rebuilds the package."""

    def __init__(self, data: bytes, asset: str = ""):
        player = parse_player(data, asset)
        if player is None:
            raise RosterEditError(f"{asset or 'asset'} is not a player parameters blueprint")
        self.player = player
        self.asset = asset
        self.original = data
        self._edits: dict[int, bytes] = {}       # property list index -> new value
        self._touched_imports = False

    # ------------------------------------------------------------- reading

    @property
    def by_name(self) -> dict[str, Property]:
        return self.player.by_name

    def has(self, key: str) -> bool:
        return key in self.player.by_name

    def is_editable(self, key: str) -> bool:
        prop = self.player.by_name.get(key)
        return prop is not None and prop.editable

    def _index_of(self, key: str) -> int:
        for i, prop in enumerate(self.player.properties):
            if prop.name == key and prop.array_index == 0:
                return i
        raise RosterEditError(f"{key} is not stored in this player's asset")

    # ------------------------------------------------------------- numbers

    def set_number(self, key: str, value: float) -> None:
        prop = self.player.by_name.get(key)
        if prop is None:
            raise RosterEditError(
                f"{key} is not stored in this player's asset and cannot be changed")
        if not prop.editable:
            raise RosterEditError(f"{key} is a {prop.type} and cannot be edited")
        if prop.type == "IntProperty":
            payload = struct.pack("<i", int(round(float(value))))
        else:
            payload = struct.pack("<f", float(value))
        self._edits[self._index_of(key)] = payload

    # ------------------------------------------------------------- strings

    def set_string(self, key: str, text: str) -> None:
        prop = self.player.by_name.get(key)
        if prop is None:
            raise RosterEditError(f"{key} is not stored in this player's asset")
        if prop.type != "StrProperty":
            raise RosterEditError(f"{key} is a {prop.type}, not a string")
        self._edits[self._index_of(key)] = upackage.encode_fstring(text)

    def set_asset_path(self, key: str, path: str) -> None:
        """Repoint a soft object path such as `HeadMeshAP` or `LobbyIcon`."""
        prop = self.player.by_name.get(key)
        if prop is None:
            raise RosterEditError(f"{key} is not stored in this player's asset")
        if prop.type != "AssetObjectProperty":
            raise RosterEditError(f"{key} is a {prop.type}, not an asset path")
        self._edits[self._index_of(key)] = upackage.encode_fstring(path)

    def set_struct_asset_path(self, struct_key: str, field_key: str,
                              path: str) -> None:
        """Repoint a soft object path nested inside a struct.

        The jersey and shoe materials live one level down, in
        `HomeOutfitMaterials` and `AwayOutfitMaterials`. A struct's payload is
        itself a tagged property list, so it is rebuilt the same way the export
        is: every field re-emitted with its own tag, and the one being changed
        given a new length.
        """
        prop = self.player.by_name.get(struct_key)
        if prop is None or prop.type != "StructProperty":
            raise RosterEditError(f"{struct_key} is not a struct in this player's asset")

        # Home and away each hold two paths, so the second edit has to build on
        # the first rather than on the shipped bytes - otherwise setting the
        # shoes would quietly undo the jersey.
        staged = self._edits.get(self._index_of(struct_key))
        if staged is None:
            blob, start, end = self.player.blob, prop.value_at, prop.value_at + prop.size
        else:
            blob, start, end = staged, 0, len(staged)
        fields = walk_properties(blob, self.player.names, start)
        if not fields:
            raise RosterEditError(f"{struct_key} could not be read")
        target = next((f for f in fields if f.name == field_key), None)
        if target is None:
            raise RosterEditError(f"{struct_key} has no {field_key}")
        if target.type != "AssetObjectProperty":
            raise RosterEditError(f"{field_key} is a {target.type}, not an asset path")

        parts: list[bytes] = []
        for sub in fields:
            payload = (upackage.encode_fstring(path) if sub is target
                       else blob[sub.value_at:sub.value_at + sub.size])
            tag = bytearray(blob[sub.tag_at:sub.value_at])
            struct.pack_into("<i", tag, 16, len(payload))
            parts.append(bytes(tag))
            parts.append(payload)
        last = fields[-1]
        parts.append(blob[last.value_at + last.size:end])
        self._edits[self._index_of(struct_key)] = b"".join(parts)

    def struct_asset_path(self, struct_key: str, field_key: str) -> str:
        """Read one of those nested soft object paths back."""
        prop = self.player.by_name.get(struct_key)
        if prop is None or prop.type != "StructProperty":
            return ""
        staged = self._edits.get(self._index_of(struct_key))
        blob, start = ((self.player.blob, prop.value_at) if staged is None
                       else (staged, 0))
        for sub in walk_properties(blob, self.player.names, start) or []:
            if sub.name == field_key and sub.type == "AssetObjectProperty":
                return upackage.decode_fstring(blob, sub.value_at)[0]
        return ""

    def set_enum(self, key: str, literal: str) -> None:
        """Set an enum-backed byte, e.g. `Rarity` to `EPlayerRarity::PR_Epic`.

        The literal is stored as an FName, so an unfamiliar one grows the
        package's name table rather than being rejected.
        """
        prop = self.player.by_name.get(key)
        if prop is None:
            raise RosterEditError(f"{key} is not stored in this player's asset")
        if prop.type != "ByteProperty" or prop.size != 8:
            raise RosterEditError(f"{key} is not an enum-backed byte")
        index, number = self.player.package.fname(literal)
        self._edits[self._index_of(key)] = struct.pack("<ii", index, number)
        self._touched_imports = True     # the name table grew

    def touch(self) -> None:
        """Force a rebuild even when no property value changed.

        Renaming a package edits the name table rather than any property, and
        without this the editor would hand back the untouched original.
        """
        self._touched_imports = True

    def set_text(self, key: str, source: str) -> None:
        """Replace the source string of an FText property such as `Facts`."""
        prop = self.player.by_name.get(key)
        if prop is None:
            raise RosterEditError(f"{key} is not stored in this player's asset")
        decoded = decode_text(self.player.blob, prop)
        if decoded is None:
            raise RosterEditError(f"{key} is not a text property")
        flags, history, namespace, text_key, _ = decoded
        if history != 0:
            raise RosterEditError(f"{key} has no editable source text")
        self._edits[self._index_of(key)] = encode_text(
            flags, history, namespace, text_key, source)

    def set_name(self, first: str, last: str) -> None:
        full = " ".join(part for part in (first.strip(), last.strip()) if part)
        if not full:
            raise RosterEditError("a player needs a name")
        self.set_string(FULL_NAME, full)

    # ---------------------------------------------------------------- team

    def clear_list(self, key: str) -> None:
        """Empty an array property."""
        prop = self.player.by_name.get(key)
        if prop is None or prop.type != "ArrayProperty":
            raise RosterEditError(f"{key} is not a list in this player's asset")
        self._edits[self._index_of(key)] = struct.pack("<i", 0)

    def set_team(self, team: str) -> None:
        """Point the player's Team reference at a different team blueprint."""
        prop = self.player.by_name.get(TEAM)
        if prop is None or prop.type != "ObjectProperty":
            raise RosterEditError("this player has no editable Team reference")
        index = struct.unpack_from("<i", self.player.blob, prop.value_at)[0]
        class_import = self.player.package.import_at(index)
        if class_import is None:
            raise RosterEditError("the Team reference does not point at an import")
        package_import = self.player.package.import_at(class_import.outer_index)
        if package_import is None:
            raise RosterEditError("the Team import has no package outer")

        # Rewrite the existing pair rather than appending, so no orphaned import
        # is left behind pointing at the old team.
        class_import.object_name = self.player.package.fname(f"{team}_C")
        package_import.object_name = self.player.package.fname(
            f"{TEAM_PACKAGE_PREFIX}{team}")
        self._touched_imports = True

    # --------------------------------------------------------------- write

    @property
    def dirty(self) -> bool:
        return bool(self._edits) or self._touched_imports

    def to_bytes(self) -> bytes:
        if not self.dirty:
            return self.original
        blob = self.player.blob
        parts: list[bytes] = []
        for i, prop in enumerate(self.player.properties):
            tag = bytearray(blob[prop.tag_at:prop.value_at])
            value = self._edits.get(i, blob[prop.value_at:prop.value_at + prop.size])
            struct.pack_into("<i", tag, 16, len(value))     # the tag's Size field
            parts.append(bytes(tag))
            parts.append(value)
        parts.append(self.player.trailer)                   # the terminating "None"

        package = self.player.package
        package.set_export_blob(self.player.cdo_index, b"".join(parts))
        return package.to_bytes()


def apply_edits(data: bytes, player: PlayerAsset, edits: dict[str, float]) -> bytes:
    """Patch numeric properties and return the rebuilt package."""
    editor = PlayerEditor(data, player.asset)
    for key, value in edits.items():
        editor.set_number(key, value)
    return editor.to_bytes()


# --------------------------------------------------------------------------
# resolution across the class chain
# --------------------------------------------------------------------------

@dataclass
class ResolvedField:
    spec: FieldSpec
    value: float | None
    source: str          # asset that supplies the value ("" if nothing does)
    stored: bool         # True when this asset stores it and it can be edited

    @property
    def inherited(self) -> bool:
        return self.value is not None and not self.stored


ENGINE_DEFAULT = "(engine default)"


def resolve_fields(read_asset, asset: str, cache: dict | None = None,
                   max_depth: int = 8) -> dict[str, ResolvedField]:
    """Merge a player's own values with everything inherited up the class chain.

    `read_asset(path) -> bytes` supplies package bytes; `cache` memoises parsed
    assets, which matters because every chain ends at the 325 KB `_Default`.

    A cooked CDO only stores properties that differ from its parent, and a field
    absent from the whole chain simply has the class's native C++ default of
    zero - which is why, say, Allen Iverson has no `HeightInches`: he is 6'0".

    Only fields physically stored in `asset` can be edited. Adding a missing one
    would mean growing the name table and the export, which is possible but
    changes how the class inherits, so those are reported read-only instead.
    """
    resolved: dict[str, ResolvedField] = {
        key: ResolvedField(spec, None, "", False) for key, spec in ALL_FIELDS.items()
    }

    current = asset
    depth = 0
    seen: set[str] = set()
    while current and current not in seen and depth < max_depth:
        seen.add(current)
        player = None
        if cache is not None and current in cache:
            data, player = cache[current]
        else:
            try:
                data = read_asset(current)
            except Exception:
                break
            player = parse_player(data, current)
            if cache is not None:
                cache[current] = (data, player)
        if player is None:
            break
        for key, entry in resolved.items():
            if entry.value is not None:
                continue
            prop = player.by_name.get(key)
            if prop is None:
                continue
            entry.value = read_value(player.blob, prop, player.names)
            entry.source = current
            entry.stored = (current == asset) and prop.editable
        current = player.parent
        depth += 1

    for entry in resolved.values():
        if entry.value is None:
            entry.value = 0 if entry.spec.kind == "int" else 0.0
            entry.source = ENGINE_DEFAULT
    return resolved


def as_float32(value: float) -> float:
    """Round a Python double to the float32 the asset will actually store."""
    return struct.unpack("<f", struct.pack("<f", float(value)))[0]


def same_value(kind: str, a, b) -> bool:
    """Compare two field values the way the file stores them.

    A float32 such as 66.8 displays as "66.8" but reads back as 66.80000305,
    so comparing as doubles would report an untouched field as edited.
    """
    if a is None or b is None:
        return a is b
    if kind == "int":
        return int(a) == int(b)
    return as_float32(a) == as_float32(b)


def clamp(spec: FieldSpec, value: float) -> float:
    value = max(spec.minimum, min(spec.maximum, float(value)))
    return int(round(value)) if spec.kind == "int" else value


def split_name(full: str) -> tuple[str, str]:
    """Split a stored CharacterName into first and last halves."""
    full = (full or "").strip()
    if " " not in full:
        return full, ""
    first, last = full.split(" ", 1)
    return first, last


# --------------------------------------------------------------------------
# roster listing
# --------------------------------------------------------------------------

@dataclass
class PlayerEntry:
    asset: str
    slot: str            # the leading number in the file name
    file_name: str
    name: str            # CharacterName from the asset
    short_name: str
    team: str
    archetype: str
    index: int           # CharacterIndex
    uid: str = ""        # `UID`, e.g. "C059" - how the save game names them
    parent: str = ""     # base player this entry derives from, if any
    stored_fields: int = 0
    editable_identity: tuple = ()

    @property
    def sort_key(self) -> str:
        return self.name.lower() or self.file_name.lower()

    @property
    def is_variant(self) -> bool:
        return bool(self.parent) and not self.parent.endswith("/_Default.uasset")

    @property
    def first_name(self) -> str:
        return split_name(self.name)[0]

    @property
    def last_name(self) -> str:
        return split_name(self.name)[1]


def describe_player(data: bytes, asset: str) -> PlayerEntry | None:
    player = parse_player(data, asset)
    if player is None:
        return None
    file_name = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    slot = file_name.split("_", 1)[0]
    archetype = player.get("PlayerArchetype") or ""
    if isinstance(archetype, str) and "::" in archetype:
        archetype = archetype.split("::", 1)[1].removeprefix("PA_").replace("_", " ")
    name = player.get(FULL_NAME)
    if not name:
        # Alternate-team entries usually omit the name; recover it from the
        # file name so the list still reads sensibly.
        name = file_name.split("_", 1)[-1].rsplit("_", 1)[0].replace("_", " ")
    identity = tuple(key for key in (FULL_NAME, SHORT_NAME, TEAM) + TEXT_PROPERTIES
                     if key in player.by_name)
    index = player.get("CharacterIndex")
    uid = player.get(UID) or ""
    if not uid and isinstance(index, int) and index >= 0:
        # A few alternate-team entries omit `UID`; the save names characters by
        # "C" plus the three-digit character index, so rebuild it.
        uid = f"C{index:03d}"
    return PlayerEntry(
        asset=asset,
        slot=slot,
        file_name=file_name,
        name=name,
        short_name=player.get(SHORT_NAME) or "",
        team=player.team(),
        archetype=str(archetype),
        index=index if index is not None else -1,
        uid=str(uid),
        parent=player.parent,
        stored_fields=sum(1 for k in ALL_FIELDS
                          if k in player.by_name and player.by_name[k].editable),
        editable_identity=identity,
    )


def is_player_asset(asset: str) -> bool:
    return (asset.startswith(PARAMETERS_DIR)
            and asset.endswith(".uasset")
            and not asset.rsplit("/", 1)[-1].startswith("_"))


def team_name_from_asset(asset: str) -> str:
    return asset.rsplit("/", 1)[-1].removesuffix(".uasset")
