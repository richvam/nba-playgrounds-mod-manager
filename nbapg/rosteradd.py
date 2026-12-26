"""Adding players to the roster, rather than editing the ones that ship.

Every other roster edit in this app rewrites a player who is already in the
game. This module adds one, which needs two files instead of one.

**The player.** A parameters blueprint is self-describing: the meshes, the skin
material and the three card textures are all soft object paths stored as plain
strings in the class-default object, and the identity is a handful of ordinary
properties next to them. So a new player is a copy of a donor with three names
rewritten - the package path and the two export names - and those properties
set to taste. Nothing is compiled and no bytecode is touched.

**The roster list.** `NBDefaultContent` holds a `Characters` array of
`NBCharacterEntry` structs, each one a single `CharacterParamsClass` reference
into the import table. A player exists in the game if and only if it is in that
array, so adding one means appending a 37-byte element and a matching pair of
imports - the package and its `_C` class. `upackage` repairs every offset.

Both files then ship in the override pak. The new player's package is a file
the shipped paks never had, which UE4 is happy to mount and load by path.

Slots
-----
Players are keyed by the three-digit prefix on their file name, which is also
`CharacterIndex` and, as `C<index>`, the `UID` the save file stores. The shipped
game uses 351 of the slots below 388. Four more have character art in the paks
but no blueprint and no roster entry - players cut late, listed in `CUT_PLAYERS`.
Their head meshes were stripped, so they still need a donor's geometry, but
their skin materials and in some cases their cards survived intact.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

from . import appearance, roster, upackage

DEFAULT_CONTENT_ASSET = "NBAPlaygrounds/Content/NBDefaultContent.uasset"

CHARACTERS_ARRAY = "Characters"
CHARACTER_ENTRY_STRUCT = "NBCharacterEntry"
CHARACTER_PARAMS_CLASS = "CharacterParamsClass"

PARAMETERS_PACKAGE_PREFIX = "/Game/Characters/Blueprints/Parameters/"
BLUEPRINT_CLASS = "BlueprintGeneratedClass"
CORE_PACKAGE = "/Script/CoreUObject"
ENGINE_PACKAGE = "/Script/Engine"

# The array's inner tag: name, type, size, array index, struct name, struct
# guid, and the has-guid byte.
_INNER_TAG_SIZE = 8 + 8 + 4 + 4 + 8 + 16 + 1

# Slots the shipped game leaves unused. `CharacterIndex` is an int32 and
# nothing indexes an array by it, so higher numbers are free as well.
MAX_SHIPPED_SLOT = 387
SLOT_LIMIT = 999            # the file-name prefix is three digits


class RosterAddError(ValueError):
    pass


# --------------------------------------------------------------------------
# the roster list
# --------------------------------------------------------------------------

@dataclass
class RosterList:
    """The `Characters` array of `NBDefaultContent`, decoded."""

    package: upackage.Package
    cdo_index: int
    blob: bytes
    names: list[str]
    properties: list[roster.Property]
    array: roster.Property
    entries: list[str] = field(default_factory=list)   # package paths, in order
    spans: list[tuple[int, int]] = field(default_factory=list)   # each entry's bytes

    @property
    def count(self) -> int:
        return len(self.entries)

    def has(self, package_path: str) -> bool:
        return package_path in self.entries


def _element_bytes(package: upackage.Package, class_index: int) -> bytes:
    """One `NBCharacterEntry`: a single object reference, then the terminator."""
    name_index, name_number = package.fname(CHARACTER_PARAMS_CLASS)
    type_index, type_number = package.fname("ObjectProperty")
    none_index, none_number = package.fname("None")
    return (struct.pack("<ii", name_index, name_number)
            + struct.pack("<ii", type_index, type_number)
            + struct.pack("<ii", 4, 0)          # size, array index
            + b"\x00"                           # no property guid
            + struct.pack("<i", class_index)
            + struct.pack("<ii", none_index, none_number))


def read_roster_list(data: bytes) -> RosterList:
    """Decode `NBDefaultContent`'s roster array into package paths."""
    package = upackage.read_package(data)
    names = package.name_list()

    cdo_index = -1
    for i, export in enumerate(package.exports):
        if package.name_text(export.object_name[0]).startswith("Default__"):
            cdo_index = i
            break
    if cdo_index < 0:
        raise RosterAddError("NBDefaultContent has no class-default object")

    blob = package.export_blobs[cdo_index]
    properties = roster.walk_properties(blob, names, 0)
    if properties is None:
        raise RosterAddError("NBDefaultContent's property list could not be read")

    array = next((p for p in properties
                  if p.name == CHARACTERS_ARRAY and p.type == "ArrayProperty"), None)
    if array is None:
        raise RosterAddError("NBDefaultContent has no Characters array")
    if array.extra != "StructProperty":
        raise RosterAddError(f"Characters is an array of {array.extra}, not structs")

    count = struct.unpack_from("<i", blob, array.value_at)[0]
    if not 0 <= count <= 4096:
        raise RosterAddError(f"implausible roster length {count}")

    entries: list[str] = []
    spans: list[tuple[int, int]] = []
    end = array.value_at + array.size
    offset = array.value_at + 4 + _INNER_TAG_SIZE
    for _ in range(count):
        element = roster.walk_properties(blob, names, offset)
        if not element:
            raise RosterAddError("a roster entry could not be read")
        reference = element[0]
        if reference.name != CHARACTER_PARAMS_CLASS:
            raise RosterAddError(f"unexpected roster field {reference.name}")
        index = struct.unpack_from("<i", blob, reference.value_at)[0]
        class_import = package.import_at(index)
        outer = package.import_at(class_import.outer_index) if class_import else None
        if outer is None:
            raise RosterAddError("a roster entry does not point at an imported class")
        entries.append(package.name_text(outer.object_name[0]))
        last = element[-1]
        start, offset = offset, last.value_at + last.size + 8   # + the terminating "None"
        spans.append((start, offset))

    if offset != end:
        raise RosterAddError(
            f"roster entries end at {offset} but the array ends at {end}")
    return RosterList(package, cdo_index, blob, names, properties, array, entries, spans)


def reorder_roster_list(data: bytes, sources: list[int]) -> bytes:
    """`NBDefaultContent` with roster place i holding what place `sources[i]` held."""
    listing = read_roster_list(data)
    if sorted(sources) != list(range(listing.count)):
        raise RosterAddError("a new roster order must hold every entry exactly once")
    if not sources or sources == sorted(sources):
        return data
    blob, spans = listing.blob, listing.spans
    body = b"".join(blob[slice(*spans[i])] for i in sources)
    listing.package.set_export_blob(
        listing.cdo_index, blob[:spans[0][0]] + body + blob[spans[-1][1]:])
    return listing.package.to_bytes()


def package_path_of(asset: str) -> str:
    """`.../Parameters/388_X.uasset` -> `/Game/Characters/Blueprints/Parameters/388_X`."""
    return PARAMETERS_PACKAGE_PREFIX + asset.rsplit("/", 1)[-1].removesuffix(".uasset")


def asset_path_of(file_name: str) -> str:
    return f"{roster.PARAMETERS_DIR}{file_name}.uasset"


def build_roster_list(original: bytes, package_paths: list[str]) -> bytes:
    """`NBDefaultContent` with `package_paths` appended to the roster.

    Always built from the shipped original, so adding and removing players
    compose instead of stacking edits on top of one another.
    """
    listing = read_roster_list(original)
    package = listing.package
    blob = listing.blob

    wanted = [p for p in package_paths if not listing.has(p)]
    if not wanted:
        return original

    body = blob[listing.array.value_at + 4 + _INNER_TAG_SIZE:
                listing.array.value_at + listing.array.size]
    for path in wanted:
        class_name = path.rsplit("/", 1)[-1] + "_C"
        package_import = package.add_import(
            CORE_PACKAGE, "Package", 0, path)
        class_import = package.add_import(
            ENGINE_PACKAGE, BLUEPRINT_CLASS, package_import, class_name)
        body += _element_bytes(package, class_import)

    # The inner tag carries its own copy of the struct-data length.
    tag = bytearray(blob[listing.array.value_at + 4:
                         listing.array.value_at + 4 + _INNER_TAG_SIZE])
    struct.pack_into("<i", tag, 16, len(body))
    value = struct.pack("<i", listing.count + len(wanted)) + bytes(tag) + body

    parts: list[bytes] = []
    for prop in listing.properties:
        payload = value if prop is listing.array else blob[prop.value_at:
                                                           prop.value_at + prop.size]
        head = bytearray(blob[prop.tag_at:prop.value_at])
        struct.pack_into("<i", head, 16, len(payload))
        parts.append(bytes(head))
        parts.append(payload)
    last = listing.properties[-1]
    parts.append(blob[last.value_at + last.size:])       # the terminating "None"

    package.set_export_blob(listing.cdo_index, b"".join(parts))
    return package.to_bytes()


# --------------------------------------------------------------------------
# cloning a player
# --------------------------------------------------------------------------

_SAFE_NAME = re.compile(r"[^A-Za-z0-9]+")


def file_name_for(index: int, first: str, last: str) -> str:
    """The `388_First_Last` stem a new player's package is stored under."""
    parts = [_SAFE_NAME.sub("_", part).strip("_")
             for part in (first, last) if part.strip()]
    stem = "_".join(p for p in parts if p) or "Player"
    return f"{index:03d}_{stem}"


def used_slots(players: list[roster.PlayerEntry]) -> set[int]:
    """Every character index the roster already uses, from both name and data."""
    taken: set[int] = set()
    for player in players:
        if isinstance(player.index, int) and player.index >= 0:
            taken.add(player.index)
        prefix = player.file_name.split("_", 1)[0]
        if prefix.isdigit():
            taken.add(int(prefix))
    return taken


def next_free_slot(players: list[roster.PlayerEntry],
                   reserved: set[int] | None = None) -> int:
    """The lowest unused slot above the shipped range.

    Cut players keep their original numbers, so new players start after them
    rather than filling the four gaps and colliding with a later restore.
    """
    taken = used_slots(players) | set(reserved or ())
    for index in range(MAX_SHIPPED_SLOT + 1, SLOT_LIMIT + 1):
        if index not in taken:
            return index
    raise RosterAddError("no free character slots are left")


def _rename_package(package: upackage.Package, old_stem: str, new_stem: str) -> None:
    """Point a cloned package, and its two exports, at their new names.

    A parameters package names itself exactly three times: its own path, the
    generated class, and that class's default object. Rewriting the name-table
    entries in place renames every reference at once, including the ones in the
    asset-registry block that is otherwise carried across untouched.
    """
    renames = {
        PARAMETERS_PACKAGE_PREFIX + old_stem: PARAMETERS_PACKAGE_PREFIX + new_stem,
        f"{old_stem}_C": f"{new_stem}_C",
        f"Default__{old_stem}_C": f"Default__{new_stem}_C",
    }
    seen = set()
    for entry in package.names:
        replacement = renames.get(entry.text)
        if replacement is None:
            continue
        entry.text = replacement
        entry.raw = None            # drop the cached bytes so hashes are redone
        seen.add(replacement)
    missing = set(renames.values()) - seen
    if missing:
        raise RosterAddError(
            "the donor package does not name itself as expected: "
            + ", ".join(sorted(missing)))
    # The name table does not cover the summary's checksum of the file name,
    # so an added player would otherwise still claim to be its donor.
    package.set_package_source(new_stem)
    package._name_index.clear()


@dataclass
class NewPlayer:
    """What the caller wants the added player to be."""

    index: int
    first_name: str
    last_name: str
    short_name: str = ""
    team: str = ""
    rarity: str = ""             # e.g. "EPlayerRarity::PR_Epic"
    archetype: str = ""          # e.g. "EPlayerArchetypeEnum::PA_Point_Guard"
    models: dict = field(default_factory=dict)   # property -> soft object path
    icons: dict = field(default_factory=dict)    # property -> soft object path

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name.strip(),
                                    self.last_name.strip()) if p)

    @property
    def uid(self) -> str:
        return f"C{self.index:03d}"

    @property
    def file_name(self) -> str:
        return file_name_for(self.index, self.first_name, self.last_name)

    @property
    def asset(self) -> str:
        return asset_path_of(self.file_name)


def clone_player(donor_data: bytes, donor_asset: str, new: NewPlayer) -> bytes:
    """Build a new player's parameters blueprint from a donor's.

    The donor supplies everything not named in `new`: ratings, movement, trivia
    and - unless overridden - the meshes and card art, so the result is a
    playable character from the first build rather than a half-populated one.
    """
    if not new.full_name:
        raise RosterAddError("a new player needs a name")
    if not 0 <= new.index <= SLOT_LIMIT:
        raise RosterAddError(f"character index {new.index} is out of range")

    donor_stem = donor_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    if donor_stem == new.file_name:
        raise RosterAddError("the new player would overwrite its donor")

    try:
        editor = roster.PlayerEditor(donor_data, donor_asset)
    except roster.RosterEditError as exc:
        raise RosterAddError(str(exc)) from exc

    # A variant such as 301_Shaquille_O_Neal_MIAMI inherits most of its data
    # from a base player that the new package would still point at. That works,
    # but it makes the clone's ratings invisible and uneditable, so refuse it.
    if editor.player.parent and not editor.player.parent.endswith("/_Default.uasset"):
        raise RosterAddError(
            f"{donor_stem} is an alternate-team entry that inherits from "
            f"{editor.player.parent.rsplit('/', 1)[-1].removesuffix('.uasset')}; "
            "clone that player instead")

    _rename_package(editor.player.package, donor_stem, new.file_name)
    editor.touch()

    try:
        editor.set_string(roster.UID, new.uid)
        editor.set_number(roster.CHARACTER_INDEX, new.index)
        editor.set_name(new.first_name, new.last_name)
        if new.short_name:
            editor.set_string(roster.SHORT_NAME, new.short_name)
        if new.team:
            editor.set_team(new.team)
        if new.rarity:
            editor.set_enum(roster.RARITY, new.rarity)
        if new.archetype:
            editor.set_enum(roster.ARCHETYPE, new.archetype)
        for key, path in {**new.models, **new.icons}.items():
            # The jersey and shoe materials are nested one level down, in the
            # two outfit structs, and are addressed as "Struct.Field".
            if "." in key:
                struct_key, field_key = key.split(".", 1)
                if (struct_key not in appearance.OUTFIT_STRUCTS
                        or field_key not in appearance.OUTFIT_FIELDS):
                    raise RosterAddError(f"{key} is not an outfit material")
                editor.set_struct_asset_path(struct_key, field_key, path)
            elif key in roster.ASSET_PATH_PROPERTIES:
                editor.set_asset_path(key, path)
            else:
                raise RosterAddError(f"{key} is not a model, icon or material path")
    except roster.RosterEditError as exc:
        raise RosterAddError(str(exc)) from exc

    return editor.to_bytes()


PLACEHOLDER_TEAM = "EmptyTeam"      # ships with the game; no player is on it


def placeholder(donor_data: bytes, donor_asset: str, asset: str) -> bytes:
    """What is left in the roster of a removed player the save still names.

    The game crashes at the title screen on a save naming a player it does not
    have, so his slot keeps a blueprint with the same UID: on no team, and in
    no card pack because it belongs to no bloodline.
    """
    stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    slot, _, name = stem.partition("_")
    first, _, last = name.partition("_")
    new = NewPlayer(int(slot), first, last.replace("_", " "), team=PLACEHOLDER_TEAM)
    if new.asset != asset:
        raise RosterAddError(f"{stem} is not the name of an added player's file")
    editor = roster.PlayerEditor(clone_player(donor_data, donor_asset, new), asset)
    editor.clear_list("Bloodlines")
    return editor.to_bytes()


# --------------------------------------------------------------------------
# players the game shipped art for but never listed
# --------------------------------------------------------------------------

@dataclass
class CutPlayer:
    """A character whose art is in the paks but who has no roster entry."""

    index: int
    first_name: str
    last_name: str
    short_name: str
    team: str
    note: str
    models: dict = field(default_factory=dict)
    icons: dict = field(default_factory=dict)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


def _model(folder: str, material: str) -> dict:
    """A cut player's own skin material, on a donor's head geometry.

    Their `_Head` meshes were stripped before release, so only the material is
    theirs; the caller leaves `HeadMeshAP` pointing at the donor's.
    """
    base = f"/Game/Characters/Models/Players/{folder}/{material}"
    return {roster.SKIN_MATERIAL: f"{base}.{material}"}


def _icons(cards: str, rounds: str, nameplate: str) -> dict:
    return {
        roster.LOBBY_ICON:
            f"/Game/UI/Textures/Character_Cards/{cards}.{cards}",
        roster.ROUND_ICON:
            f"/Game/UI/Textures/Rounds_Characters/{rounds}.{rounds}",
        roster.LEVELUP_ICON:
            f"/Game/UI/Textures/NameCharacters/{nameplate}.{nameplate}",
    }


CUT_PLAYERS: tuple[CutPlayer, ...] = (
    CutPlayer(
        35, "Kevin", "Garnett", "K. Garnett", "MinnesotaTimberwolves",
        "Skin material and the full set of card art shipped; head mesh stripped.",
        models=_model("035_KevinGarnett", "Kevin_Garnett_Mat"),
        icons=_icons("Cards_035_Kevin_Garnett", "Rounds_035_Kevin_Garnett",
                     "NameChar_035_Kevin_Garnett_Off"),
    ),
    CutPlayer(
        135, "Anthony", "Bennett", "A. Bennett", "ClevelandCavaliers",
        "Card art shipped; only the shoes survive of the model.",
        icons=_icons("Cards_135_Anthony_Bennet", "Rounds_135_Anthony_Bennet",
                     "NameChar_135_Anthony_Bennett_Off"),
    ),
    CutPlayer(
        47, "Reggie", "Miller", "R. Miller", "IndianaPacers",
        "Skin material shipped; no card art and no head mesh.",
        models=_model("047_Reggie_Miller", "047_Reggie_Miller_Mat"),
    ),
    CutPlayer(
        0, "Kobe", "Bryant", "K. Bryant", "LosAngelesLakers",
        "Textures and materials shipped; no card art and no head mesh.",
        models=_model("000_KobeBryant", "000_KobeBryant_Mat"),
    ),
)

CUT_PLAYERS_BY_INDEX = {p.index: p for p in CUT_PLAYERS}


def cut_player_request(cut: CutPlayer) -> NewPlayer:
    """Turn a cut player into a `NewPlayer`, keeping whatever art survived."""
    return NewPlayer(
        index=cut.index,
        first_name=cut.first_name,
        last_name=cut.last_name,
        short_name=cut.short_name,
        team=cut.team,
        models=dict(cut.models),
        icons=dict(cut.icons),
    )


def own_asset_of(data: bytes) -> str:
    """The asset path a player package believes it lives at.

    A parameters package names its own class, so an added player's file can be
    matched back to its asset path without any separate bookkeeping - which is
    what lets a stored mod be re-adopted after the mod list is lost.
    """
    player = roster.parse_player(data)
    if player is None:
        return ""
    class_name = player.package.name_text(
        player.package.exports[player.cdo_index].object_name[0])
    stem = class_name.removeprefix("Default__").removesuffix("_C")
    if not stem or PARAMETERS_PACKAGE_PREFIX + stem not in player.names:
        return ""
    return asset_path_of(stem)
