"""The campaign: 13 tournaments, four rounds each, all in one array.

`NBDefaultContent` holds `TournamentsInformation`, an array of 13 structs in
play order. Each carries its arena, the Crazy Event it unlocks, four sets of
unlock texts, and `RoundsInfo` - the 8th, quarter, semi and final, each with an
AI level, a rarity, a match length, a challenge, and two opponents named by
import. So the whole bracket is data in a package this app already rewrites
byte-for-byte, and editing it needs no new format work.

Two things about the layout are worth stating, because both are easy to get
wrong. An array of structs in 4.14 carries an *inner* `StructProperty` tag
between the element count and the first element, and that tag repeats the
length of the element data - so every enclosing array has to be re-emitted when
anything inside it changes size. And the arrays nest three deep here
(tournaments -> rounds -> opponents), which is why the writer below rebuilds
from the innermost outwards rather than patching bytes in place.

Like the roster list, a rewrite is always built from the *shipped* package, so
campaign edits, added players and slider edits to the same file compose instead
of stacking.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

from . import roster, rosteradd, upackage

TOURNAMENTS_ARRAY = "TournamentsInformation"
ROUNDS_ARRAY = "RoundsInfo"
OPPONENTS_ARRAY = "Opponents"
OPPONENT_CLASS = "CharacterParamsClass"

# The inner StructProperty tag every array of structs carries: name, type,
# size, array index, struct name, struct guid, has-guid byte.
INNER_TAG_SIZE = rosteradd._INNER_TAG_SIZE

# Round fields that are a single enum literal, and the enum each one belongs
# to. The exe reads these by value, so a literal is only ever accepted if the
# package's own name table already has it.
ROUND_ENUMS = {
    "Round": "ETournamentRoundsEnum",
    "RoundAILevel": "EAILevel",
    "RoundRarity": "EPlayerRarity",
    "MatchDuration": "EMatchTimeConfigs",
    "Ball": "EBallsEnum",
    "ChallengeType": "ETournamentChallengeTypesEnum",
}

# Tournament fields of the same shape.
TOURNAMENT_ENUMS = {
    "Tournament": "ETournamentsEnum",
    "CrazyEventToUnlock": "ECrazyEvents",
    "BallToUnlock": "EBallsEnum",
}

ARENA = "Arena"
ARENAS_ARRAY = "Arenas"
PACKS_ARRAY = "CardsPacksConfigTournament"
PACKS = "Packs"
# Pack reward fields and their ranges (ints, floats in percent, one bool).
PACK_INTS = {"NumPacks": (0, 10), "NumCommonsNotRepeated": (0, 10),
             "NumEpicsNotRepeated": (0, 10), "NumLegendariesNotRepeated": (0, 10)}
PACK_FLOATS = {"AtLeast1Common": (0, 100), "AtLeast1Epic": (0, 100),
               "AtLeast1Legendary": (0, 100), "ProbabilityCommon": (0, 100),
               "ProbabilityEpic": (0, 100), "ProbabilityLegendary": (0, 100)}
PACK_BOOLS = ("PacksAreGold",)
BOOL_AT = 24            # name, type, size, array index - then the bool byte

CHALLENGE_VALUE = "ChallengeValue"
CHALLENGE_DESCRIPTION = "ChallengeDescription"

# Every round in the shipped game has exactly two opponents, and the gameplay
# code assumes it. The count is deliberately not editable.
OPPONENTS_PER_ROUND = 2


class CampaignError(ValueError):
    pass


# --------------------------------------------------------------------------
# the decoded bracket
# --------------------------------------------------------------------------

@dataclass
class Round:
    """One round of one tournament."""

    index: int                                  # 0-3, in play order
    enums: dict[str, str] = field(default_factory=dict)
    challenge_value: int = 0
    description: str = ""
    opponents: list[str] = field(default_factory=list)   # class names, e.g. 037_Larry_Bird_C

    @property
    def name(self) -> str:
        return self.enums.get("Round", "").split("::")[-1].removeprefix("TournamentRound_")

    @property
    def ai_level(self) -> str:
        return self.enums.get("RoundAILevel", "")

    @property
    def minutes(self) -> int:
        return 5 if self.enums.get("MatchDuration", "").endswith("5Mins") else 3


@dataclass
class Tournament:
    uid: str = ""
    enums: dict[str, str] = field(default_factory=dict)
    arena: str = ""                             # the arena class import, or ""
    rounds: list[Round] = field(default_factory=list)
    packs: dict = field(default_factory=dict)   # pack reward for winning it

    @property
    def city(self) -> str:
        return self.enums.get("Tournament", "").split("::")[-1].removeprefix("Tournament_")


@dataclass
class Campaign:
    """`TournamentsInformation`, decoded, with what a rewrite needs to put it back."""

    package: upackage.Package
    cdo_index: int
    blob: bytes
    names: list[str]
    properties: list[roster.Property]
    array: roster.Property
    tournaments: list[Tournament] = field(default_factory=list)

    def by_uid(self, uid: str) -> Tournament:
        for tournament in self.tournaments:
            if tournament.uid == uid:
                return tournament
        raise CampaignError(f"no tournament {uid}")


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------

def _elements(blob: bytes, names: list[str], array: roster.Property,
              what: str) -> list[list[roster.Property]]:
    """The property list of each element of an array of structs."""
    count = struct.unpack_from("<i", blob, array.value_at)[0]
    if not 0 <= count <= 4096:
        raise CampaignError(f"implausible {what} length {count}")

    out: list[list[roster.Property]] = []
    offset = array.value_at + 4 + INNER_TAG_SIZE
    for _ in range(count):
        element = roster.walk_properties(blob, names, offset)
        if not element:
            raise CampaignError(f"a {what} entry could not be read")
        out.append(element)
        last = element[-1]
        offset = last.value_at + last.size + 8        # + the terminating "None"

    end = array.value_at + array.size
    if offset != end:
        raise CampaignError(f"{what} entries end at {offset}, the array at {end}")
    return out


def _prop(element: list[roster.Property], name: str) -> roster.Property:
    for prop in element:
        if prop.name == name:
            return prop
    raise CampaignError(f"no {name} in this entry")


def _find(element: list[roster.Property], name: str) -> roster.Property | None:
    return next((p for p in element if p.name == name), None)


def _class_name(package: upackage.Package, index: int) -> str:
    """The name of an imported class, or "" for a null reference."""
    entry = package.import_at(index)
    return package.name_text(entry.object_name[0]) if entry else ""


def read_campaign(data: bytes) -> Campaign:
    """Decode `NBDefaultContent`'s tournament array."""
    package = upackage.read_package(data)
    names = package.name_list()

    cdo_index = next((i for i, export in enumerate(package.exports)
                      if package.name_text(export.object_name[0]).startswith("Default__")), -1)
    if cdo_index < 0:
        raise CampaignError("NBDefaultContent has no class-default object")

    blob = package.export_blobs[cdo_index]
    properties = roster.walk_properties(blob, names, 0)
    if properties is None:
        raise CampaignError("NBDefaultContent's property list could not be read")

    array = _find(properties, TOURNAMENTS_ARRAY)
    if array is None or array.type != "ArrayProperty":
        raise CampaignError("NBDefaultContent has no TournamentsInformation array")
    if array.extra != "StructProperty":
        raise CampaignError(f"TournamentsInformation holds {array.extra}, not structs")

    tournaments: list[Tournament] = []
    for element in _elements(blob, names, array, "tournament"):
        uid = roster.read_value(blob, _prop(element, "UID"), names)
        enums = {name: roster.read_value(blob, _prop(element, name), names)
                 for name in TOURNAMENT_ENUMS if _find(element, name)}
        arena_prop = _find(element, "Arena")
        arena = _class_name(package, struct.unpack_from(
            "<i", blob, arena_prop.value_at)[0]) if arena_prop else ""

        rounds: list[Round] = []
        rounds_array = _prop(element, ROUNDS_ARRAY)
        for index, round_element in enumerate(
                _elements(blob, names, rounds_array, "round")):
            opponents_array = _prop(round_element, OPPONENTS_ARRAY)
            opponents = [
                _class_name(package, struct.unpack_from(
                    "<i", blob, _prop(pair, OPPONENT_CLASS).value_at)[0])
                for pair in _elements(blob, names, opponents_array, "opponent")]
            text = roster.decode_text(blob, _prop(round_element, CHALLENGE_DESCRIPTION))
            rounds.append(Round(
                index=index,
                enums={name: roster.read_value(blob, _prop(round_element, name), names)
                       for name in ROUND_ENUMS if _find(round_element, name)},
                challenge_value=roster.read_value(
                    blob, _prop(round_element, CHALLENGE_VALUE), names),
                description=text[4] if text else "",
                opponents=opponents))

        tournaments.append(Tournament(uid=uid, enums=enums, arena=arena, rounds=rounds))

    camp = Campaign(package, cdo_index, blob, names, properties, array, tournaments)
    packs = _find(properties, PACKS_ARRAY)
    if packs is not None:
        for element in _elements(blob, names, packs, "pack config"):
            which = roster.read_value(blob, _prop(element, "Tournament"), names)
            values = {p.name: roster.read_value(blob, p, names) for p in element
                      if p.name in PACK_INTS or p.name in PACK_FLOATS or p.name in PACK_BOOLS}
            for t in tournaments:
                if t.enums.get("Tournament") == which:
                    t.packs = values
    return camp


def arena_classes(camp: "Campaign") -> list[str]:
    """The 13 arenas, in the `Arenas` registry's order."""
    prop = _find(camp.properties, ARENAS_ARRAY)
    if prop is None:
        return []
    count = struct.unpack_from("<i", camp.blob, prop.value_at)[0]
    return [_class_name(camp.package, struct.unpack_from("<i", camp.blob,
                                                         prop.value_at + 4 + 4 * i)[0])
            for i in range(count)]


def _arena_index(package: upackage.Package, class_name: str) -> int:
    for i, entry in enumerate(package.imports):
        if package.name_text(entry.object_name[0]) == class_name:
            return -(i + 1)
    raise CampaignError(f"{class_name} is not an arena the game has")


def _pack_edits(camp: "Campaign", edits: dict[str, dict]) -> dict[str, dict]:
    """Pack edits keyed by tournament enum literal, validated."""
    out = {}
    for uid, edit in edits.items():
        packs = (edit or {}).get(PACKS)
        if not packs:
            continue
        literal = camp.by_uid(uid).enums.get("Tournament")
        clean = {}
        for k, v in packs.items():
            if k in PACK_INTS:
                lo, hi = PACK_INTS[k]
                if not lo <= int(v) <= hi:
                    raise CampaignError(f"{k} must be {lo}-{hi}")
                clean[k] = int(v)
            elif k in PACK_FLOATS:
                lo, hi = PACK_FLOATS[k]
                if not lo <= float(v) <= hi:
                    raise CampaignError(f"{k} must be {lo}-{hi}")
                clean[k] = float(v)
            elif k in PACK_BOOLS:
                clean[k] = bool(v)
            else:
                raise CampaignError(f"not a pack reward setting: {k}")
        out[literal] = clean
    return out


# --------------------------------------------------------------------------
# writing
# --------------------------------------------------------------------------
#
# A rewrite re-emits the array from the shipped bytes, substituting a payload
# wherever an edit asks for one. Every property tag carries its own size, so
# each level patches the sizes of the level below before emitting its own.


def _emit(blob: bytes, element: list[roster.Property],
          payloads: dict[str, bytes], bools: dict[str, bool] | None = None) -> bytes:
    """One struct element: its properties, patched, plus the "None" terminator.

    A BoolProperty keeps its value in the tag rather than the payload, so
    `bools` sets that byte instead.
    """
    parts: list[bytes] = []
    for prop in element:
        payload = payloads.get(prop.name,
                               blob[prop.value_at:prop.value_at + prop.size])
        head = bytearray(blob[prop.tag_at:prop.value_at])
        struct.pack_into("<i", head, 16, len(payload))
        if bools and prop.name in bools and prop.type == "BoolProperty":
            head[BOOL_AT] = 1 if bools[prop.name] else 0
        parts.append(bytes(head))
        parts.append(payload)
    last = element[-1]
    parts.append(blob[last.value_at + last.size:last.value_at + last.size + 8])
    return b"".join(parts)


def _emit_array(blob: bytes, array: roster.Property, elements: list[bytes]) -> bytes:
    """An array-of-structs payload: count, inner tag, elements."""
    body = b"".join(elements)
    tag = bytearray(blob[array.value_at + 4:array.value_at + 4 + INNER_TAG_SIZE])
    struct.pack_into("<i", tag, 16, len(body))
    return struct.pack("<i", len(elements)) + bytes(tag) + body


def _enum_payload(package: upackage.Package, enum: str, literal: str) -> bytes:
    """An enum-backed ByteProperty value: the literal as an FName.

    The literal has to be one the package already names. The exe reads these
    enums by value, so inventing `EAILevel::AIL_T14` would compile to a name
    the game has never heard of and resolve to nothing.
    """
    if not literal.startswith(enum + "::"):
        raise CampaignError(f"{literal} is not a {enum} value")
    if package.find_name(literal) < 0:
        raise CampaignError(f"{literal} is not a value the game defines")
    return struct.pack("<ii", *package.fname(literal))


def _opponent_payload(package: upackage.Package, blob: bytes,
                      array: roster.Property, class_names: list[str]) -> bytes:
    """The two opponents of a round, as import references.

    A player who is not already imported gets an import pair added - the
    package and its `_C` class - exactly as adding one to the roster does, so
    players this app created can be put in the bracket too.
    """
    pairs = _elements(blob, package.name_list(), array, "opponent")
    if len(class_names) != len(pairs):
        raise CampaignError(
            f"a round has {len(pairs)} opponents, not {len(class_names)}")

    elements: list[bytes] = []
    for element, class_name in zip(pairs, class_names):
        reference = _prop(element, OPPONENT_CLASS)
        index = _import_for_class(package, class_name)
        payloads = {OPPONENT_CLASS: struct.pack("<i", index)}
        if reference.size != 4:
            raise CampaignError("an opponent reference is not an object index")
        elements.append(_emit(blob, element, payloads))
    return _emit_array(blob, array, elements)


def _import_for_class(package: upackage.Package, class_name: str) -> int:
    """The FPackageIndex of a player's `_C` class, adding the import if new."""
    if not class_name.endswith("_C"):
        raise CampaignError(f"{class_name} is not a blueprint class name")
    for i, entry in enumerate(package.imports):
        if package.name_text(entry.object_name[0]) == class_name:
            return -(i + 1)
    path = rosteradd.PARAMETERS_PACKAGE_PREFIX + class_name[:-2]
    package_import = package.add_import(
        rosteradd.CORE_PACKAGE, "Package", 0, path)
    return package.add_import(
        rosteradd.ENGINE_PACKAGE, rosteradd.BLUEPRINT_CLASS,
        package_import, class_name)


def _round_payloads(campaign: Campaign, round_element: list[roster.Property],
                    edit: dict) -> dict[str, bytes]:
    """The payloads one round's edits produce, by property name."""
    package, blob = campaign.package, campaign.blob
    payloads: dict[str, bytes] = {}

    for name, enum in ROUND_ENUMS.items():
        if name in edit:
            payloads[name] = _enum_payload(package, enum, str(edit[name]))

    if CHALLENGE_VALUE in edit:
        value = int(edit[CHALLENGE_VALUE])
        if not 0 <= value <= 999:
            raise CampaignError(f"a challenge target of {value} is out of range")
        payloads[CHALLENGE_VALUE] = struct.pack("<i", value)

    if CHALLENGE_DESCRIPTION in edit:
        prop = _prop(round_element, CHALLENGE_DESCRIPTION)
        text = roster.decode_text(blob, prop)
        if text is None:
            raise CampaignError("a challenge description could not be read")
        flags, history, namespace, key, _ = text
        payloads[CHALLENGE_DESCRIPTION] = roster.encode_text(
            flags, history, namespace, key, str(edit[CHALLENGE_DESCRIPTION]))

    if OPPONENTS_ARRAY in edit:
        payloads[OPPONENTS_ARRAY] = _opponent_payload(
            package, blob, _prop(round_element, OPPONENTS_ARRAY),
            list(edit[OPPONENTS_ARRAY]))

    unknown = set(edit) - set(ROUND_ENUMS) - {
        CHALLENGE_VALUE, CHALLENGE_DESCRIPTION, OPPONENTS_ARRAY}
    if unknown:
        raise CampaignError(f"not round settings: {', '.join(sorted(unknown))}")
    return payloads


def apply_campaign(original: bytes, edits: dict[str, dict] | None = None) -> bytes:
    """`NBDefaultContent` with campaign edits applied.

    `edits` is keyed by tournament UID (`T001`...`T013`). A tournament's entry
    may set `CrazyEventToUnlock`, and a `rounds` mapping keyed by round number
    (0-3) whose entries set any of the round enums, `ChallengeValue`,
    `ChallengeDescription`, or `Opponents` (a list of `_C` class names).

    Passing nothing rebuilds the array from the shipped bytes and must return
    the file unchanged - which is what the round-trip test asserts.
    """
    campaign = read_campaign(original)
    package, blob, names = campaign.package, campaign.blob, campaign.names
    edits = edits or {}

    known = {t.uid for t in campaign.tournaments}
    unknown = set(edits) - known
    if unknown:
        raise CampaignError(f"no such tournament: {', '.join(sorted(unknown))}")

    built: list[bytes] = []
    for element in _elements(blob, names, campaign.array, "tournament"):
        uid = roster.read_value(blob, _prop(element, "UID"), names)
        edit = dict(edits.get(uid) or {})
        round_edits = edit.pop("rounds", {}) or {}
        edit.pop(PACKS, None)                   # written to its own array below

        payloads: dict[str, bytes] = {}
        if ARENA in edit:
            arena = str(edit.pop(ARENA))
            if arena not in arena_classes(campaign):
                raise CampaignError(f"{arena} is not one of the game's arenas")
            payloads[ARENA] = struct.pack("<i", _arena_index(package, arena))
        for name, enum in TOURNAMENT_ENUMS.items():
            if name in edit:
                payloads[name] = _enum_payload(package, enum, str(edit.pop(name)))
        if edit:
            raise CampaignError(
                f"not tournament settings: {', '.join(sorted(edit))}")

        rounds_array = _prop(element, ROUNDS_ARRAY)
        round_elements = _elements(blob, names, rounds_array, "round")
        bad = [k for k in round_edits if not 0 <= int(k) < len(round_elements)]
        if bad:
            raise CampaignError(f"{uid} has no round {bad[0]}")

        rebuilt_rounds = [
            _emit(blob, round_element,
                  _round_payloads(campaign, round_element,
                                  round_edits.get(index, round_edits.get(str(index), {}))))
            for index, round_element in enumerate(round_elements)]
        payloads[ROUNDS_ARRAY] = _emit_array(blob, rounds_array, rebuilt_rounds)
        built.append(_emit(blob, element, payloads))

    value = _emit_array(blob, campaign.array, built)
    replaced = {id(campaign.array): value}

    pack_edits = _pack_edits(campaign, edits)
    packs_array = _find(campaign.properties, PACKS_ARRAY)
    if pack_edits and packs_array is not None:
        rebuilt = []
        for element in _elements(blob, names, packs_array, "pack config"):
            which = roster.read_value(blob, _prop(element, "Tournament"), names)
            change = pack_edits.get(which, {})
            payloads = {}
            for k, v in change.items():
                if k in PACK_INTS:
                    payloads[k] = struct.pack("<i", v)
                elif k in PACK_FLOATS:
                    payloads[k] = struct.pack("<f", v)
            bools = {k: v for k, v in change.items() if k in PACK_BOOLS}
            rebuilt.append(_emit(blob, element, payloads, bools))
        replaced[id(packs_array)] = _emit_array(blob, packs_array, rebuilt)

    parts: list[bytes] = []
    for prop in campaign.properties:
        payload = replaced.get(id(prop), blob[prop.value_at:prop.value_at + prop.size])
        head = bytearray(blob[prop.tag_at:prop.value_at])
        struct.pack_into("<i", head, 16, len(payload))
        parts.append(bytes(head))
        parts.append(payload)
    last = campaign.properties[-1]
    parts.append(blob[last.value_at + last.size:])       # the terminating "None"

    package.set_export_blob(campaign.cdo_index, b"".join(parts))
    return package.to_bytes()


# --------------------------------------------------------------------------
# what the editor may offer
# --------------------------------------------------------------------------
#
# Every list of choices comes from the package's own name table rather than
# from a list typed here, so the editor can only ever offer values the game
# actually defines - the same rule the writer enforces.

# Prefixes worth hiding in a dropdown: they repeat on every entry of a list.
_SHORT_PREFIXES = ("AIL_", "PR_", "MTC_", "TCT_", "CE_", "TournamentRound_",
                   "Tournament_")


def short(literal: str) -> str:
    """`EAILevel::AIL_T7_Semi` -> `T7_Semi`, for a dropdown."""
    name = literal.split("::")[-1]
    for prefix in _SHORT_PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def _ai_order(literal: str) -> tuple:
    """AI levels in bracket order: T1, T1_Semi, T1_Final, T2, ... not T1, T10."""
    name = short(literal)
    stage = {"": 0, "Semi": 1, "Final": 2}
    number, _, suffix = name.partition("_")
    return (int(number[1:]) if number[1:].isdigit() else 0, stage.get(suffix, 3), name)


def enum_values(campaign: Campaign, enum: str) -> list[str]:
    """Every literal of `enum` the package names, in an order that reads well."""
    values = [n for n in campaign.names if n.startswith(enum + "::")]
    if enum == "EAILevel":
        return sorted(values, key=_ai_order)
    if enum == "ETournamentRoundsEnum":
        order = ["8th", "4th", "Semi", "Final"]
        return sorted(values, key=lambda v: order.index(short(v))
                      if short(v) in order else len(order))
    if enum == "EPlayerRarity":
        order = ["Common", "Rare", "Epic", "Legendary"]
        return sorted(values, key=lambda v: order.index(short(v))
                      if short(v) in order else len(order))
    return sorted(values)


# --------------------------------------------------------------------------
# reordering
# --------------------------------------------------------------------------
#
# The array is never reordered: `ETournamentsEnum` is a 13-value C++ enum that
# the map screen and the save both index, and each entry carries its own value.
# Instead two tournaments trade what is played in them - the arena (which the
# map label and the court follow, seen in game) and every round setting but the
# round's own name. What a slot *gives* stays with the slot: the Crazy Event,
# ball and prize pack it unlocks, so the reward curve of the campaign is kept.

SWAPPED_ROUND_FIELDS = tuple(n for n in ROUND_ENUMS if n != "Round") + (
    CHALLENGE_VALUE, CHALLENGE_DESCRIPTION, OPPONENTS_ARRAY)


def _round_values(round_: Round, edit: dict) -> dict:
    shipped = {**round_.enums, CHALLENGE_VALUE: round_.challenge_value,
               CHALLENGE_DESCRIPTION: round_.description,
               OPPONENTS_ARRAY: list(round_.opponents)}
    return {n: edit.get(n, shipped.get(n)) for n in SWAPPED_ROUND_FIELDS
            if n in edit or n in shipped}


def swap_tournaments(camp: Campaign, edits: dict[str, dict], a: str, b: str) -> dict[str, dict]:
    """`edits` with tournaments `a` and `b` playing each other's arena and rounds.

    Returns a new edits dict holding only what differs from the shipped
    bracket, so swapping twice gives back exactly what you started with.
    """
    ta, tb = camp.by_uid(a), camp.by_uid(b)
    if a == b:
        return {k: _copy(v) for k, v in edits.items()}
    if len(ta.rounds) != len(tb.rounds):
        raise CampaignError(f"{a} and {b} have different numbers of rounds")
    out = {k: _copy(v) for k, v in edits.items()}

    def effective(t: Tournament) -> tuple[str, list[dict]]:
        edit = edits.get(t.uid) or {}
        rounds = edit.get("rounds") or {}
        return (edit.get(ARENA, t.arena),
                [_round_values(r, rounds.get(r.index) or rounds.get(str(r.index)) or {})
                 for r in t.rounds])

    va, vb = effective(ta), effective(tb)
    for target, (arena, rounds) in ((ta, vb), (tb, va)):
        edit = out.setdefault(target.uid, {})
        edit.pop("rounds", None)
        if arena and arena != target.arena:
            edit[ARENA] = arena
        else:
            edit.pop(ARENA, None)
        new_rounds = {}
        for r, values in zip(target.rounds, rounds):
            shipped = _round_values(r, {})
            diff = {n: v for n, v in values.items() if shipped.get(n) != v}
            if diff:
                new_rounds[r.index] = diff
        if new_rounds:
            edit["rounds"] = new_rounds
        if not edit:
            out.pop(target.uid)
    return out


def _copy(value):
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy(v) for v in value]
    return value


ROUND_LABELS = ("Round of 16", "Quarter-final", "Semi-final", "Final")


def round_label(index: int) -> str:
    return ROUND_LABELS[index] if 0 <= index < len(ROUND_LABELS) else f"Round {index + 1}"
