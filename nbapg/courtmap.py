"""Copying a court's maps under new names, in either game.

A court is one main map that streams in several more (`_Env`, `_Lighting`,
`_FX`, ...). A map names itself in its name table, and the main map names the
others in the `WorldAsset` of its LevelStreaming objects: a string in PG1, a
name in PG2. Everything else (baked light, meshes, sounds) is imported by path,
so a copy keeps using the original's until something is changed.
"""

from __future__ import annotations

import re
import struct

from . import pg2pkg, roster, upackage


class CourtMapError(ValueError):
    pass


def _self_names(old: str, new: str) -> dict[str, str]:
    a, b = old.rsplit("/", 1)[-1], new.rsplit("/", 1)[-1]
    return {old: new, a: b, f"{a}_C": f"{b}_C", f"Default__{a}_C": f"Default__{b}_C"}


def streamed_pg1(data: bytes) -> list[str]:
    """Package paths of the maps a PG1 main map streams in."""
    package = upackage.read_package(data)
    return [text.split(".", 1)[0] for _i, p, _b, text in _asset_paths(package)
            if p.name == "WorldAsset"]


def _asset_paths(package):
    """Every top-level asset path in the map: (export, property, blob, text)."""
    names = package.name_list()
    if "AssetObjectProperty" not in names:
        return
    for i, blob in enumerate(package.export_blobs):
        for p in roster.walk_properties(blob, names, 0) or []:
            if p.type == "AssetObjectProperty":
                yield i, p, blob, upackage.decode_fstring(blob, p.value_at)[0]


def rename_pg1(data: bytes, old: str, new: str, maps: dict[str, str]) -> bytes:
    """The map `old` as `new`. `maps` ({old path: new path}) covers the court's
    other maps: the streaming list names them, and so does the intro scene in
    the world settings ("<map>.<map>:PersistentLevel.Intro_Cinematic")."""
    package = upackage.read_package(data)
    maps = {**maps, old: new}
    # Last property first, so earlier offsets in the same export stay true.
    paths = sorted(_asset_paths(package), key=lambda row: (row[0], -row[1].tag_at))
    renames = _self_names(old, new)
    done = False
    for entry in package.names:
        if entry.text in renames:
            done |= entry.text == old
            entry.text, entry.raw = renames[entry.text], None
    if not done:
        raise CourtMapError(f"the map does not name itself {old}")
    package._name_index.clear()
    package.set_package_source(new.rsplit("/", 1)[-1])
    for i, p, _blob, text in paths:
        path, _, rest = text.partition(".")
        if path not in maps:
            continue
        _name, colon, sub = rest.partition(":")
        target = maps[path]
        value = upackage.encode_fstring(
            f"{target}.{target.rsplit('/', 1)[-1]}{colon}{sub}")
        blob = package.export_blobs[i]
        head = bytearray(blob[p.tag_at:p.value_at])
        struct.pack_into("<i", head, 16, len(value))
        package.set_export_blob(
            i, blob[:p.tag_at] + bytes(head) + value + blob[p.value_at + p.size:])
    return package.to_bytes()


def streamed_pg2(pair: tuple[bytes, bytes]) -> list[str]:
    pkg = pg2pkg.Package.from_parts(*pair)
    out = []
    for i in range(len(pkg.exports)):
        if pkg.class_of(i).startswith("LevelStreaming"):
            asset = pkg.properties(i).get("WorldAsset")
            if asset:
                out.append(str(getattr(asset, "path", asset)).split(".", 1)[0])
    return out


_NUMBER = re.compile(r"_(0|[1-9]\d*)$")


def _with_numbers(renames: dict[str, str]) -> dict[str, str]:
    """Also the spelling Unreal stores: a "_2" at the end is kept as a number."""
    out = dict(renames)
    for old, new in renames.items():
        a, b = _NUMBER.search(old), _NUMBER.search(new)
        if a and b and a.group() == b.group():
            out.setdefault(old[:a.start()], new[:b.start()])
    return out


def rename_pg2(pair: tuple[bytes, bytes], old: str, new: str,
               maps: dict[str, str]) -> tuple[bytes, bytes]:
    pkg = pg2pkg.Package.from_parts(*pair)
    renames = {k.lower(): v for k, v in _self_names(old, new).items()}
    for a, b in maps.items():
        renames[f"{a}.{a.rsplit('/', 1)[-1]}".lower()] = f"{b}.{b.rsplit('/', 1)[-1]}"
        renames[a.lower()] = b
    own = set(_with_numbers({old.lower(): new}))
    renames = _with_numbers(renames)
    done = False
    for entry in list(pkg.names):
        target = renames.get(entry.text.lower())
        if target is not None:
            done |= entry.text.lower() in own
            pkg.rename_name(entry.text, target)
    if not done:
        raise CourtMapError(f"the map does not name itself {old}")
    pkg.set_package_source(new.rsplit("/", 1)[-1])
    return pkg.to_parts()
