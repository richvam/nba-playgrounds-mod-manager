"""The list of courts each game offers, and adding one to it.

A court is an arena blueprint: a name, a number, a card picture and the path of
its main map. The default-content file holds an `Arenas` array of references to
those blueprints, and a court exists in the game if it is in that array. So a
new court is a renamed copy of a blueprint plus one more entry, the same way
players are added (`rosteradd`, `pg2roster`).

* PG1: `NBDefaultContent.Arenas`, blueprints in `Logic/Arenas/`
  (`ArenaName`, `UID`, `MapLevel`, `CardIcon`).
* PG2: `Data/DefaultContentInstallable.Arenas`, blueprints in
  `Arenas/Blueprints/` (`ArenaName`, `DatabaseId`, `MapPath`, `CardIcon`).

Arrays are always rebuilt from the bytes given, never from an earlier result.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass

from . import pg2pkg, roster, rosteradd, upackage

PG1_LIST = rosteradd.DEFAULT_CONTENT_ASSET
PG1_DIR = "/Game/Logic/Arenas/"
PG1_MAPS = "/Game/Maps/"          # MapLevel is written relative to this
PG2_LIST = "Data/DefaultContentInstallable"
PG2_DIR = "Arenas/Blueprints/"
ARENAS = "Arenas"
BLUEPRINT_CLASS = "BlueprintGeneratedClass"

Pair = tuple[bytes, bytes]


class CourtListError(ValueError):
    pass


@dataclass
class NewCourt:
    stem: str            # the blueprint's file name, "Arena_MyCourt_ABE"
    name: str            # ArenaName
    number: int          # DatabaseId, or 14 for UID "P014"; must be unused
    map_path: str = ""   # "/Game/Maps/X/X_Main"; empty keeps the donor's
    card: str = ""       # "/Game/UI/.../Card_X"; empty keeps the donor's

    def check(self) -> None:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*[A-Za-z]", self.stem):
            # Unreal stores a trailing "_7" apart from the name; avoid it.
            raise CourtListError("a court's file name needs letters, and must end in one")
        if not self.name.strip():
            raise CourtListError("a court needs a name")


def soft(path: str) -> str:
    return path if "." in path else f"{path}.{path.rsplit('/', 1)[-1]}"


# ------------------------------------------------------------------ PG1

def _pg1_default(package: upackage.Package) -> tuple[int, bytes, list[str], list]:
    names = package.name_list()
    for i, export in enumerate(package.exports):
        if package.name_text(export.object_name[0]).startswith("Default__"):
            blob = package.export_blobs[i]
            props = roster.walk_properties(blob, names, 0)
            if props is None:
                break
            return i, blob, names, props
    raise CourtListError("the package has no readable default object")


def _pg1_swap(blob: bytes, props: list, new: dict[str, bytes]) -> bytes:
    """`blob` with whole property values replaced and their sizes corrected."""
    out = []
    for p in props:
        value = new.get(p.name, blob[p.value_at:p.value_at + p.size])
        head = bytearray(blob[p.tag_at:p.value_at])
        struct.pack_into("<i", head, 16, len(value))
        out += [bytes(head), value]
    last = props[-1]
    return b"".join(out) + blob[last.value_at + last.size:]


def _object_name(package: upackage.Package, index: int) -> str:
    entry = package.import_at(index)
    outer = package.import_at(entry.outer_index) if entry else None
    if outer is None:
        raise CourtListError("a court entry does not point at an imported class")
    return package.name_text(outer.object_name[0])


def pg1_courts(data: bytes) -> list[str]:
    """Package paths of the listed arenas, in order."""
    package = upackage.read_package(data)
    _i, blob, _names, props = _pg1_default(package)
    array = next((p for p in props if p.name == ARENAS), None)
    if array is None:
        raise CourtListError("NBDefaultContent has no Arenas array")
    count = struct.unpack_from("<i", blob, array.value_at)[0]
    if array.size != 4 + 4 * count:
        raise CourtListError("the Arenas array has an unexpected layout")
    return [_object_name(package, i)
            for i in struct.unpack_from(f"<{count}i", blob, array.value_at + 4)]


def pg1_add(data: bytes, paths: list[str]) -> bytes:
    listed = pg1_courts(data)
    wanted = [p for p in dict.fromkeys(paths) if p not in listed]
    if not wanted:
        return data
    package = upackage.read_package(data)
    at, blob, _names, props = _pg1_default(package)
    array = next(p for p in props if p.name == ARENAS)
    body = blob[array.value_at + 4:array.value_at + array.size]
    for path in wanted:
        outer = package.add_import(rosteradd.CORE_PACKAGE, "Package", 0, path)
        body += struct.pack("<i", package.add_import(
            rosteradd.ENGINE_PACKAGE, BLUEPRINT_CLASS, outer,
            path.rsplit("/", 1)[-1] + "_C"))
    package.set_export_blob(at, _pg1_swap(blob, props, {
        ARENAS: struct.pack("<i", len(listed) + len(wanted)) + body}))
    return package.to_bytes()


def pg1_fields(data: bytes) -> dict[str, object]:
    package = upackage.read_package(data)
    _i, blob, names, props = _pg1_default(package)
    out: dict[str, object] = {}
    for p in props:
        raw = blob[p.value_at:p.value_at + p.size]
        if p.type in ("StrProperty", "AssetObjectProperty"):
            out[p.name] = upackage.decode_fstring(raw, 0)[0]
        elif p.type == "IntProperty":
            out[p.name] = struct.unpack("<i", raw)[0]
    return out


def pg1_clone(data: bytes, new: NewCourt) -> bytes:
    """The arena blueprint `data` as a new court."""
    new.check()
    package = upackage.read_package(data)
    at, blob, _names, props = _pg1_default(package)
    old = package.name_text(package.exports[at].object_name[0])
    old = old.removeprefix("Default__").removesuffix("_C")
    renames = {PG1_DIR + old: PG1_DIR + new.stem, f"{old}_C": f"{new.stem}_C",
               f"Default__{old}_C": f"Default__{new.stem}_C"}
    done = set()
    for entry in package.names:
        if entry.text in renames:
            done.add(entry.text)
            entry.text, entry.raw = renames[entry.text], None
    if done != set(renames):
        raise CourtListError("the arena blueprint does not name itself as expected")
    package.set_package_source(new.stem)
    package._name_index.clear()
    values = {"ArenaName": upackage.encode_fstring(new.name),
              "UID": upackage.encode_fstring(f"P{new.number:03d}")}
    if new.map_path:
        if not new.map_path.startswith(PG1_MAPS):
            raise CourtListError(f"PG1 only opens maps under {PG1_MAPS}")
        values["MapLevel"] = upackage.encode_fstring(new.map_path[len(PG1_MAPS):])
    if new.card:
        values["CardIcon"] = upackage.encode_fstring(soft(new.card))
    missing = set(values) - {p.name for p in props}
    if missing:
        raise CourtListError("the arena blueprint lacks " + ", ".join(sorted(missing)))
    package.set_export_blob(at, _pg1_swap(blob, props, values))
    return package.to_bytes()


# ------------------------------------------------------------------ PG2

def _pg2_props(pair: Pair):
    pkg = pg2pkg.Package.from_parts(*pair)
    return pkg, pkg.default_object()


def pg2_courts(pair: Pair) -> list[str]:
    """Content paths of the listed arenas, in order."""
    pkg, at = _pg2_props(pair)
    refs = pkg.properties(at).get(ARENAS)
    if refs is None:
        raise CourtListError("DefaultContentInstallable has no Arenas array")
    return [pkg.object_path(r.index).split(".", 1)[0].removeprefix("/Game/") for r in refs]


def pg2_add(pair: Pair, assets: list[str]) -> Pair:
    listed = pg2_courts(pair)
    wanted = [a for a in dict.fromkeys(assets) if a not in listed]
    if not wanted:
        return pair
    pkg, at = _pg2_props(pair)
    refs = list(pkg.properties(at).get(ARENAS))
    for asset in wanted:
        stem = asset.rsplit("/", 1)[-1]
        ref = pkg.import_object(f"/Game/{asset}.{stem}_C", BLUEPRINT_CLASS)
        pkg.add_dependency(at, ref)
        refs.append(pg2pkg.ObjectRef(ref))
    pkg.set_property(at, ARENAS, refs)
    return pkg.to_parts()


def pg2_fields(pair: Pair) -> dict[str, object]:
    pkg, at = _pg2_props(pair)
    out = {}
    for p in pkg.properties(at).items:
        value = p.value
        out[p.name] = value.path if isinstance(value, pg2pkg.SoftPath) else value
    return out


def pg2_clone(pair: Pair, donor: str, new: NewCourt, paths: dict[str, str] | None = None) -> tuple[str, Pair]:
    """The arena blueprint `donor` as a new court. Returns (asset, files).
    `paths` sets more of its asset properties, such as the hoop."""
    new.check()
    asset = PG2_DIR + new.stem
    pkg = pg2pkg.Package.from_parts(*pair)
    pkg.rename_package(f"/Game/{donor}", f"/Game/{asset}")
    props = pkg.properties(pkg.default_object())
    props.set("ArenaName", new.name)
    props.set("DatabaseId", new.number)
    # Its localised name is a string-table key; plain text shows as written.
    if "LocalizedArenaName" in props:
        props.set("LocalizedArenaName", pg2pkg.Text(
            source=new.name, namespace="", key=f"Court_{new.stem}", flags=0, history=0,
            raw=None))
    if new.map_path:
        props.set("MapPath", new.map_path)
    if new.card:
        props.set("CardIcon", soft(new.card))
    for name, path in (paths or {}).items():
        props.set(name, soft(path))
    props.commit()
    return asset, pkg.to_parts()
