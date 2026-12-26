"""Signature animation sets: copying `*Variations` arrays between players.

Every move a player can make is picked from an array of structs on the CDO
(`Default__<player>_C`) of his Parameters blueprint - `DunkVariations`,
`ShootVariations` and so on. `_Default` defines the stock set; a player with a
signature move overrides the WHOLE array (Pippen's 77 dunks are the stock ones
plus `BT01_Dunk_Pippen`). Each element is a tagged struct (`NBDunkVariation`,
`NBShootVariation`, ...) whose `Montage` ObjectProperty points at an
AnimMontage under `/Game/Characters/Blueprints/Body_Type_01/Montages/`. The
montage brings its own animation and notifies, so the montage imports are the
only objects an array needs.

Copying an array is therefore byte work: take the property's tag and value from
the source CDO, translate every FName to the target's name table and every
import to an equivalent import in the target (montage plus its package outer),
and put the bytes in the target CDO. FNames and package indices are fixed
width, so the copied bytes keep their exact length; nothing else in the
package changes apart from the name table, import map and offsets, which
`upackage` rebuilds. These packages carry no depends map and no preload
dependencies (`depends_offset` 0, `preload_count` -1), so no other table names
the new imports.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from . import roster, upackage

# Action label -> property, in the order the roster tab lists them.
ACTIONS: dict[str, str] = {
    "Dunk": "DunkVariations",
    "Shoot": "ShootVariations",
    "Dribble": "DribbleVariations",
    "Pass": "PassVariations",
    "FingerRoll": "FingerRollVariations",
    "Blocking": "BlockingVariations",
    "AlleyOop": "AlleyOopVariations",
    "Rebound": "ReboundVariations",
}

# Structs serialised natively (no tags, no names inside).
NATIVE_STRUCTS = {
    "Vector", "Vector2D", "Vector4", "Rotator", "Quat", "LinearColor", "Color",
    "Guid", "IntPoint", "IntVector", "Box", "Box2D", "DateTime", "Timespan",
}
_OBJECT_TYPES = {"ObjectProperty", "ClassProperty", "InterfaceProperty"}
_RAW_TYPES = {
    "IntProperty", "FloatProperty", "UInt32Property", "UInt16Property",
    "Int64Property", "Int16Property", "Int8Property", "DoubleProperty",
    "StrProperty", "TextProperty", "AssetObjectProperty", "SoftObjectProperty",
    "BoolProperty",
}


class AnimationError(ValueError):
    pass


def property_for(action: str) -> str:
    if action in ACTIONS:
        return ACTIONS[action]
    if action in ACTIONS.values():
        return action
    raise AnimationError(f"unknown animation action {action!r}")


# --------------------------------------------------------------------------
# finding FName and object slots inside a property
# --------------------------------------------------------------------------

@dataclass
class Slots:
    names: list[int]       # offsets of 8-byte FNames
    objects: list[int]     # offsets of 4-byte FPackageIndex values


def _name_at(blob: bytes, off: int, names: list[str]) -> str:
    index = struct.unpack_from("<i", blob, off)[0]
    if not 0 <= index < len(names):
        raise AnimationError(f"bad FName index {index} at {off}")
    return names[index]


def _walk_tagged(blob: bytes, names: list[str], p: int, end: int, out: Slots,
                 single: bool = False) -> int:
    """Record the slots of a tagged property list; returns the offset after it."""
    while True:
        if p + 8 > end:
            raise AnimationError("tagged list runs past its container")
        out.names.append(p)
        name = _name_at(blob, p, names)
        if name == "None":
            return p + 8
        out.names.append(p + 8)
        ptype = _name_at(blob, p + 8, names)
        size = struct.unpack_from("<i", blob, p + 16)[0]
        q = p + 24
        extra = ""
        if ptype == "StructProperty":
            out.names.append(q)
            extra = _name_at(blob, q, names)
            q += 24
        elif ptype in ("ByteProperty", "EnumProperty", "ArrayProperty", "SetProperty"):
            out.names.append(q)
            extra = _name_at(blob, q, names)
            q += 8
        elif ptype == "MapProperty":
            out.names.extend((q, q + 8))
            q += 16
        elif ptype == "BoolProperty":
            q += 1
        if blob[q]:
            q += 16
        q += 1
        _walk_value(blob, names, ptype, extra, q, size, out)
        p = q + size
        if p > end:
            raise AnimationError(f"{name} runs past its container")
        if single:
            return p


def _walk_value(blob: bytes, names: list[str], ptype: str, extra: str, q: int,
                size: int, out: Slots) -> None:
    if ptype in _OBJECT_TYPES:
        out.objects.append(q)
    elif ptype == "NameProperty":
        out.names.append(q)
    elif ptype in ("ByteProperty", "EnumProperty"):
        if size == 8:
            out.names.append(q)
        elif ptype == "EnumProperty" or size != 1:
            raise AnimationError(f"unexpected {ptype} of {size} bytes")
    elif ptype == "StructProperty":
        if extra in NATIVE_STRUCTS:
            return
        end = _walk_tagged(blob, names, q, q + size, out)
        if end != q + size:
            raise AnimationError(f"struct {extra} does not fill its {size} bytes")
    elif ptype == "ArrayProperty":
        _walk_array(blob, names, extra, q, size, out)
    elif ptype in _RAW_TYPES:
        return
    else:
        raise AnimationError(f"cannot copy a {ptype}")


def _walk_array(blob: bytes, names: list[str], inner: str, q: int, size: int,
                out: Slots) -> None:
    count = struct.unpack_from("<i", blob, q)[0]
    end = q + size
    r = q + 4
    if count == 0:
        return
    if inner == "StructProperty":
        # Inner tag: name, type, size, index, struct name, guid, has-guid.
        out.names.extend((r, r + 8, r + 24))
        struct_name = _name_at(blob, r + 24, names)
        r += 24 + 8 + 16
        if blob[r]:
            r += 16
        r += 1
        if struct_name in NATIVE_STRUCTS:
            return
        for _ in range(count):
            r = _walk_tagged(blob, names, r, end, out)
    elif inner in _OBJECT_TYPES:
        out.objects.extend(r + 4 * i for i in range(count))
        r += 4 * count
    elif inner in ("NameProperty", "ByteProperty", "EnumProperty"):
        width = (size - 4) // count
        if inner == "NameProperty" or width == 8:
            out.names.extend(r + 8 * i for i in range(count))
        elif width != 1:
            raise AnimationError(f"unexpected {inner} array element width {width}")
        return
    elif inner in _RAW_TYPES:
        return
    else:
        raise AnimationError(f"cannot copy an array of {inner}")
    if r != end:
        raise AnimationError("array elements do not fill the property")


def property_slots(blob: bytes, names: list[str], prop: roster.Property) -> Slots:
    """Slots of one top-level property, as offsets relative to its tag."""
    out = Slots([], [])
    end = _walk_tagged(blob, names, prop.tag_at, prop.value_at + prop.size, out,
                       single=True)
    if end != prop.value_at + prop.size:
        raise AnimationError(f"{prop.name} does not end where its tag says")
    base = prop.tag_at
    return Slots([o - base for o in out.names], [o - base for o in out.objects])


# --------------------------------------------------------------------------
# imports
# --------------------------------------------------------------------------

def import_path(package: upackage.Package, index: int) -> str:
    """'/Script/Engine.AnimMontage /Game/.../BT01_Dunk_01.BT01_Dunk_01'-style text."""
    if index == 0:
        return ""
    if index > 0:
        return f"export:{package.name_text(package.exports[index - 1].object_name[0])}"
    parts = []
    entry = package.import_at(index)
    cls = package.name_text(entry.class_name[0])
    while index < 0:
        entry = package.import_at(index)
        parts.append(_fname_text(package, entry.object_name))
        index = entry.outer_index
    return f"{cls} {'.'.join(reversed(parts))}"


def _fname_text(package: upackage.Package, fname: tuple[int, int]) -> str:
    text = package.name_text(fname[0])
    return f"{text}_{fname[1] - 1}" if fname[1] else text


def _copy_import(src: upackage.Package, dst: upackage.Package, index: int,
                 cache: dict[int, int]) -> int:
    if index == 0:
        return 0
    if index > 0:
        raise AnimationError("the animation set refers to an object inside its own "
                             "package, which cannot be copied")
    if index in cache:
        return cache[index]
    entry = src.import_at(index)
    if entry is None:
        raise AnimationError(f"import {index} is out of range")
    outer = _copy_import(src, dst, entry.outer_index, cache)
    new = upackage.ObjectImport(
        (dst.add_name(src.name_text(entry.class_package[0])), entry.class_package[1]),
        (dst.add_name(src.name_text(entry.class_name[0])), entry.class_name[1]),
        outer,
        (dst.add_name(src.name_text(entry.object_name[0])), entry.object_name[1]))
    for i, existing in enumerate(dst.imports):
        if existing == new:
            cache[index] = -(i + 1)
            return cache[index]
    dst.imports.append(new)
    cache[index] = -len(dst.imports)
    return cache[index]


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------

def overridden_actions(data: bytes) -> list[str]:
    """Actions whose array this player's own blueprint stores."""
    player = roster.parse_player(data)
    if player is None:
        return []
    return [a for a, p in ACTIONS.items() if p in player.by_name]


def montages(data: bytes, action: str) -> list[str]:
    """Distinct object paths the player's array for `action` references."""
    player = roster.parse_player(data)
    prop_name = property_for(action)
    if player is None or prop_name not in player.by_name:
        return []
    prop = player.by_name[prop_name]
    slots = property_slots(player.blob, player.names, prop)
    seen: list[str] = []
    for off in slots.objects:
        index = struct.unpack_from("<i", player.blob, prop.tag_at + off)[0]
        path = import_path(player.package, index)
        if path and path not in seen:
            seen.append(path)
    return seen


def element_count(data: bytes, action: str) -> int:
    player = roster.parse_player(data)
    prop = player.by_name.get(property_for(action)) if player else None
    if prop is None:
        return 0
    return struct.unpack_from("<i", player.blob, prop.value_at)[0]


def package_paths(object_paths: list[str]) -> list[str]:
    """'/Game/...' package of each 'Class /Game/Pkg.Object' path."""
    out = []
    for path in object_paths:
        pkg = path.split(" ", 1)[-1].split(".", 1)[0]
        if pkg.startswith("/Game/") and pkg not in out:
            out.append(pkg)
    return out


def asset_of_package(package_path: str) -> str:
    return "NBAPlaygrounds/Content/" + package_path.removeprefix("/Game/") + ".uasset"


def _rebuild(player: roster.PlayerAsset, chunks: list[bytes]) -> bytes:
    package = player.package
    package.set_export_blob(player.cdo_index, b"".join(chunks) + player.trailer)
    return package.to_bytes()


def copy_sets(target: bytes, sources: dict[str, bytes], order: list[str] | None = None,
              asset: str = "") -> bytes:
    """Copy each action's array from its source blueprint into `target`.

    `sources` maps an action (or property name) to the blueprint to copy it
    from. A property the target already stores is replaced in place; one it
    lacks is inserted where `order` (the property order of `_Default`, which
    declares them all) puts it, falling back on the source's own order.
    """
    return copy_properties(target, {property_for(a): s for a, s in sources.items()},
                           order, asset)


def copy_properties(target: bytes, sources: dict[str, bytes], order: list[str] | None = None,
                    asset: str = "") -> bytes:
    """`copy_sets` for any top-level properties: {property name: source blueprint}."""
    player = roster.parse_player(target, asset)
    if player is None:
        raise AnimationError("the target is not a player parameters blueprint")
    dst = player.package
    names = player.names
    # Each top-level property as (name, bytes), the target's own bytes as-is.
    entries: list[tuple[str, bytes]] = [
        (p.name, player.blob[p.tag_at:p.value_at + p.size]) for p in player.properties]

    for prop_name, source in sources.items():
        src_player = roster.parse_player(source)
        if src_player is None:
            raise AnimationError("a source is not a player parameters blueprint")
        sprop = src_player.by_name.get(prop_name)
        if sprop is None:
            raise AnimationError(f"the source does not store {prop_name}")
        if any(p.name == prop_name and p.array_index for p in src_player.properties):
            raise AnimationError(f"{prop_name} is a static array, which is not supported")
        raw = bytearray(src_player.blob[sprop.tag_at:sprop.value_at + sprop.size])
        slots = property_slots(src_player.blob, src_player.names, sprop)
        for off in slots.names:
            index, number = struct.unpack_from("<ii", raw, off)
            struct.pack_into("<ii", raw, off, dst.add_name(src_player.names[index]), number)
        cache: dict[int, int] = {}
        for off in slots.objects:
            index = struct.unpack_from("<i", raw, off)[0]
            struct.pack_into("<i", raw, off,
                             _copy_import(src_player.package, dst, index, cache))
        chunk = bytes(raw)

        existing = [i for i, (n, _) in enumerate(entries) if n == prop_name]
        if existing:
            entries[existing[0]] = (prop_name, chunk)
            continue
        ranking = order or [p.name for p in src_player.properties]
        if prop_name not in ranking:
            ranking = [p.name for p in src_player.properties]
        rank = {n: i for i, n in enumerate(ranking)}
        mine = rank[prop_name]
        at = len(entries)
        for i, (n, _) in enumerate(entries):
            if n in rank and rank[n] > mine:
                at = i
                break
        entries.insert(at, (prop_name, chunk))

    return _rebuild(player, [chunk for _, chunk in entries])


def remove_sets(target: bytes, actions: list[str], asset: str = "") -> bytes:
    """Drop the target's own arrays for `actions`, so it inherits them again.

    Names and imports the arrays used are left in place: unused entries are
    harmless and keep every other index stable.
    """
    player = roster.parse_player(target, asset)
    if player is None:
        raise AnimationError("the target is not a player parameters blueprint")
    drop = {property_for(a) for a in actions}
    chunks = [player.blob[p.tag_at:p.value_at + p.size] for p in player.properties
              if p.name not in drop]
    return _rebuild(player, chunks)


def compare_sets(a: bytes, b: bytes, action: str) -> str:
    """'' when both blueprints store the same array for `action`.

    Bytes must match except FName and import slots, which must resolve to the
    same text - the only difference copying is allowed to make.
    """
    pa, pb = roster.parse_player(a), roster.parse_player(b)
    name = property_for(action)
    if pa is None or pb is None:
        return "not a player blueprint"
    if name not in pa.by_name or name not in pb.by_name:
        return f"{name} missing"
    xa, xb = pa.by_name[name], pb.by_name[name]
    ra = pa.blob[xa.tag_at:xa.value_at + xa.size]
    rb = pb.blob[xb.tag_at:xb.value_at + xb.size]
    if len(ra) != len(rb):
        return f"length {len(ra)} != {len(rb)}"
    sa = property_slots(pa.blob, pa.names, xa)
    sb = property_slots(pb.blob, pb.names, xb)
    if sa != sb:
        return "slot layout differs"
    ma, mb = bytearray(ra), bytearray(rb)
    for off in sa.names:
        ia, na = struct.unpack_from("<ii", ra, off)
        ib, nb = struct.unpack_from("<ii", rb, off)
        if (pa.names[ia], na) != (pb.names[ib], nb):
            return f"name at {off}: {pa.names[ia]} != {pb.names[ib]}"
        ma[off:off + 8] = mb[off:off + 8] = bytes(8)
    for off in sa.objects:
        ia = struct.unpack_from("<i", ra, off)[0]
        ib = struct.unpack_from("<i", rb, off)[0]
        if import_path(pa.package, ia) != import_path(pb.package, ib):
            return f"object at {off}: {import_path(pa.package, ia)} != {import_path(pb.package, ib)}"
        ma[off:off + 4] = mb[off:off + 4] = bytes(4)
    if ma != mb:
        return "non-reference bytes differ"
    return ""


# --------------------------------------------------------------------------
# individual moves
# --------------------------------------------------------------------------
#
# Every element of a `*Variations` array is a self-contained move: its montage
# and the conditions the game picks it under (distance band, direction, basket
# side, shot type...), plus a `Weight` and a `Disabled` flag. So a set can be
# built move by move from any player's elements - copied whole, with names and
# imports translated exactly as `copy_sets` does for a whole array - and each
# move switched off or reweighted in place. Nothing about a move is invented:
# only its on/off flag and its weight can differ from the source.

# The struct-array inner tag: name, type, size, index, struct name, guid, has-guid.
_INNER_TAG = 8 + 8 + 4 + 4 + 8 + 16 + 1
_BOOL_AT = 24           # a bool's value byte, after name, type, size and index


@dataclass
class Move:
    action: str
    index: int              # position in the array it was read from
    montage: str            # short montage name, e.g. BT01_Dunk_Pippen
    description: str
    disabled: bool
    weight: int | None      # None when the element leaves it at the default
    key: str = ""           # identical moves in different players share a key
    situation: str = ""     # when it is picked: its enum fields and distance band

    @property
    def label(self) -> str:
        text = self.montage.removeprefix("BT01_")
        if self.description and self.description.lower() not in text.lower():
            text += f" - {self.description}"
        return text


def _elements(player: roster.PlayerAsset, prop: roster.Property
              ) -> list[tuple[int, int, list[roster.Property]]]:
    """(start, end, fields) of each element, as offsets in the CDO blob."""
    blob = player.blob
    count = struct.unpack_from("<i", blob, prop.value_at)[0]
    if not 0 <= count <= 4096:
        raise AnimationError(f"implausible {prop.name} length {count}")
    out, p = [], prop.value_at + 4 + (_INNER_TAG if count else 0)
    for _ in range(count):
        fields = roster.walk_properties(blob, player.names, p)
        if fields is None:
            raise AnimationError(f"a {prop.name} element could not be read")
        end = (fields[-1].value_at + fields[-1].size if fields else p) + 8
        out.append((p, end, fields))
        p = end
    if p != prop.value_at + prop.size:
        raise AnimationError(f"{prop.name} elements do not fill the property")
    return out


def _array_of(data: bytes, action: str, asset: str = ""):
    player = roster.parse_player(data, asset)
    if player is None:
        raise AnimationError("not a player parameters blueprint")
    return player, player.by_name.get(property_for(action))


def _absolute_slots(player: roster.PlayerAsset, prop: roster.Property) -> Slots:
    rel = property_slots(player.blob, player.names, prop)
    return Slots([o + prop.tag_at for o in rel.names],
                 [o + prop.tag_at for o in rel.objects])


def _canonical(player: roster.PlayerAsset, start: int, end: int, slots: Slots,
               fields: list[roster.Property]) -> str:
    """An element's identity: its bytes with every reference resolved to text,
    and its on/off flag and weight blanked, since those are what an editor sets.
    (`_Default` carries several players' signature moves switched off.)"""
    raw = bytearray(player.blob[start:end])
    for f in fields:
        if f.name == "Disabled" and f.type == "BoolProperty":
            raw[f.tag_at + _BOOL_AT - start] = 0
        elif f.name == "Weight" and f.size == 4:
            raw[f.value_at - start:f.value_at - start + 4] = bytes(4)
    refs = []
    for off in slots.names:
        if start <= off < end:
            index, number = struct.unpack_from("<ii", player.blob, off)
            refs.append(f"{player.names[index]}#{number}")
            raw[off - start:off - start + 8] = bytes(8)
    for off in slots.objects:
        if start <= off < end:
            refs.append(import_path(player.package,
                                    struct.unpack_from("<i", player.blob, off)[0]))
            raw[off - start:off - start + 4] = bytes(4)
    return raw.hex() + "|" + "|".join(refs)


# Enum values that say nothing about when a move is picked.
_QUIET_LITERALS = {"Any", "Undefined", "IsNotValid", "AS_Any", "BP_Any", "SDT_Undefined",
                   "PointToBasket"}


def _situation(player: roster.PlayerAsset, fields: list[roster.Property]) -> str:
    """A short, readable summary of the conditions a move is picked under."""
    parts = []
    by = {f.name: f for f in fields}
    for f in fields:
        if f.type == "ByteProperty" and f.size == 8 and f.name != "CineType":
            literal = (roster.read_value(player.blob, f, player.names) or "").split("::")[-1]
            if literal and literal not in _QUIET_LITERALS:
                parts.append(literal.split("_", 1)[-1] if literal[:3].endswith("_") else literal)
    lo = by.get("DistanceMin")
    hi = by.get("DistanceMax")
    if lo and hi:
        a = roster.read_value(player.blob, lo, player.names)
        b = roster.read_value(player.blob, hi, player.names)
        if b:
            parts.append(f"{a / 100:g}-{b / 100:g} m")
    return ", ".join(parts)


def list_moves(data: bytes, action: str, asset: str = "") -> list[Move]:
    """The moves of the array `data` stores for `action` ([] if it stores none)."""
    player, prop = _array_of(data, action, asset)
    if prop is None:
        return []
    slots = _absolute_slots(player, prop)
    out = []
    for i, (start, end, fields) in enumerate(_elements(player, prop)):
        by = {f.name: f for f in fields}
        montage = ""
        if "Montage" in by:
            path = import_path(player.package,
                               struct.unpack_from("<i", player.blob, by["Montage"].value_at)[0])
            montage = path.rsplit(".", 1)[-1]
        desc = (roster.read_value(player.blob, by["Description"], player.names)
                if "Description" in by else "") or ""
        weight = (struct.unpack_from("<I", player.blob, by["Weight"].value_at)[0]
                  if "Weight" in by and by["Weight"].size == 4 else None)
        disabled = (bool(player.blob[by["Disabled"].tag_at + _BOOL_AT])
                    if "Disabled" in by else False)
        out.append(Move(action, i, montage, desc, disabled, weight,
                        _canonical(player, start, end, slots, fields),
                        _situation(player, fields)))
    return out


def _translate(src: roster.PlayerAsset, slots: Slots, start: int, end: int,
               dst: upackage.Package, cache: dict[int, int]) -> bytearray:
    raw = bytearray(src.blob[start:end])
    for off in slots.names:
        if start <= off < end:
            i, n = struct.unpack_from("<ii", src.blob, off)
            struct.pack_into("<ii", raw, off - start, dst.add_name(src.names[i]), n)
    for off in slots.objects:
        if start <= off < end:
            i = struct.unpack_from("<i", src.blob, off)[0]
            struct.pack_into("<i", raw, off - start, _copy_import(src.package, dst, i, cache))
    return raw


def build_set(target: bytes, action: str,
              picks: list[tuple[bytes, int, bool | None, int | None]],
              order: list[str] | None = None, asset: str = "") -> bytes:
    """`target` with its `action` array made of the picked moves, in order.

    Each pick is (source blueprint, element index, disabled, weight); None
    keeps the source's own flag or weight.
    """
    if not picks:
        raise AnimationError("a move set needs at least one move")
    prop_name = property_for(action)
    player = roster.parse_player(target, asset)
    if player is None:
        raise AnimationError("the target is not a player parameters blueprint")
    dst = player.package

    header: tuple[bytearray, bytearray] | None = None
    elements: list[bytes] = []
    parsed: dict[int, tuple] = {}
    for source, index, disabled, weight in picks:
        if id(source) not in parsed:
            sp, sprop = _array_of(source, action)
            if sprop is None:
                raise AnimationError(f"a source stores no {prop_name}")
            parsed[id(source)] = (sp, sprop, _absolute_slots(sp, sprop),
                                  _elements(sp, sprop), {})
        sp, sprop, slots, elems, cache = parsed[id(source)]
        if not 0 <= index < len(elems):
            raise AnimationError(f"there is no {action} move {index}")
        start, end, fields = elems[index]
        raw = _translate(sp, slots, start, end, dst, cache)
        by = {f.name: f for f in fields}
        if disabled is not None:
            if "Disabled" not in by:
                raise AnimationError(f"{action} move {index} has no on/off flag")
            raw[by["Disabled"].tag_at + _BOOL_AT - start] = 1 if disabled else 0
        if weight is not None:
            if "Weight" not in by or by["Weight"].size != 4:
                raise AnimationError(f"{action} move {index} has no weight")
            struct.pack_into("<I", raw, by["Weight"].value_at - start, max(0, int(weight)))
        elements.append(bytes(raw))
        if header is None:
            inner_at = sprop.value_at + 4
            header = (_translate(sp, slots, sprop.tag_at, sprop.value_at, dst, cache),
                      _translate(sp, slots, inner_at, inner_at + _INNER_TAG, dst, cache))

    outer, inner = header
    body = b"".join(elements)
    struct.pack_into("<i", inner, 16, len(body))
    value = struct.pack("<i", len(elements)) + bytes(inner) + body
    struct.pack_into("<i", outer, 16, len(value))
    chunk = bytes(outer) + value

    entries = [(p.name, player.blob[p.tag_at:p.value_at + p.size]) for p in player.properties]
    existing = [i for i, (n, _) in enumerate(entries) if n == prop_name]
    if existing:
        entries[existing[0]] = (prop_name, chunk)
    else:
        rank = {n: i for i, n in enumerate(order or [])}
        at = len(entries)
        if prop_name in rank:
            for i, (n, _) in enumerate(entries):
                if n in rank and rank[n] > rank[prop_name]:
                    at = i
                    break
        entries.insert(at, (prop_name, chunk))
    return _rebuild(player, [c for _, c in entries])
