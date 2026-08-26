"""Following a mesh's material slot to the texture the viewer should show.

A mesh names its material; the material names its textures. Both hops are
tagged properties, so this is a small walk rather than a shader evaluation -
there is no attempt here to interpret a material graph, only to find the map
that stands in for base colour.

This title is consistent about it: every material instance exposes a `Diffuse`
texture parameter, with `Normal` and `MARS_Mask` alongside, and the textures
themselves are suffixed `_D`, `_N` and `_Mars`. Where a material instance
overrides nothing, the parameter is inherited, so the walk follows `Parent`
until it finds one or runs out of parents.
"""

from __future__ import annotations

import struct

from . import roster, upackage

# An array of structs writes one property tag for the whole array before the
# elements: two FNames, size, index, the struct's FName, its guid, and the
# has-property-guid byte.
STRUCT_ARRAY_TAG_SIZE = 8 + 8 + 4 + 4 + 8 + 16 + 1

# Parameter names that stand for base colour, best first.
BASE_COLOUR_PARAMETERS = ("diffuse", "basecolor", "base_color", "albedo",
                          "color", "colour")

# Suffixes that mark a texture as something other than base colour.
NON_COLOUR_SUFFIXES = ("_n", "_mars", "_mask", "_normal", "_rough", "_metal",
                       "_ao", "_spec", "_emissive", "_opacity")

MAX_PARENT_HOPS = 8


def package_to_asset(package_path: str) -> str:
    """`/Game/Foo/Bar` -> the pak path of `Bar.uasset`.

    Engine content lives in the same paks under its own mount point, and the
    game does reach into it - the sky sphere and the basic shapes both come
    from there - so `/Engine/` resolves too.
    """
    for mount, prefix in (("/Game/", "NBAPlaygrounds/Content/"),
                          ("/Engine/", "Engine/Content/")):
        if package_path.startswith(mount):
            return prefix + package_path.removeprefix(mount) + ".uasset"
    return ""


def _object_package(pkg: upackage.Package, package_index: int) -> str:
    """The package path an object reference points into."""
    entry = pkg.import_at(package_index)
    if entry is None:
        return ""
    outer = pkg.import_at(entry.outer_index)
    return pkg.name_text(outer.object_name[0]) if outer else ""


def _struct_array_elements(blob: bytes, names: list[str], prop) -> list[list]:
    """Walk the per-element property lists of an array-of-structs property."""
    count = struct.unpack_from("<i", blob, prop.value_at)[0]
    cursor = prop.value_at + 4 + STRUCT_ARRAY_TAG_SIZE
    end = prop.value_at + prop.size
    out = []
    for _ in range(max(count, 0)):
        if cursor >= end:
            break
        inner = roster.walk_properties(blob, names, cursor)
        if not inner:
            break
        out.append(inner)
        last = inner[-1]
        cursor = last.value_at + last.size + 8
    return out


def texture_parameters(data: bytes) -> list[tuple[str, str]]:
    """Every texture parameter of a material, as (parameter, texture asset)."""
    pkg = upackage.read_package(data)
    if not pkg.exports:
        return []
    blob = pkg.export_blobs[0]
    names = pkg.name_list()
    props = roster.walk_properties(blob, names, 0) or []

    out: list[tuple[str, str]] = []
    for prop in props:
        if prop.name != "TextureParameterValues" or prop.type != "ArrayProperty":
            continue
        for element in _struct_array_elements(blob, names, prop):
            parameter = ""
            texture = ""
            for member in element:
                if member.name == "ParameterName" and member.type == "NameProperty":
                    parameter = roster.read_value(blob, member, names) or ""
                elif member.name == "ParameterValue" and member.type == "ObjectProperty":
                    reference = struct.unpack_from("<i", blob, member.value_at)[0]
                    texture = package_to_asset(_object_package(pkg, reference))
            if texture:
                out.append((parameter, texture))
    return out


def parent_material(data: bytes) -> str:
    """The material this instance inherits from, as a pak path."""
    pkg = upackage.read_package(data)
    if not pkg.exports:
        return ""
    blob = pkg.export_blobs[0]
    names = pkg.name_list()
    for prop in roster.walk_properties(blob, names, 0) or []:
        if prop.name == "Parent" and prop.type == "ObjectProperty":
            reference = struct.unpack_from("<i", blob, prop.value_at)[0]
            return package_to_asset(_object_package(pkg, reference))
    return ""


def _score(parameter: str, texture: str) -> int:
    """How much a texture parameter looks like base colour. Higher is better."""
    name = parameter.lower()
    leaf = texture.rsplit("/", 1)[-1].removesuffix(".uasset").lower()
    for i, wanted in enumerate(BASE_COLOUR_PARAMETERS):
        if wanted in name:
            return 100 - i
    if leaf.endswith("_d"):
        return 50
    if any(leaf.endswith(suffix) for suffix in NON_COLOUR_SUFFIXES):
        return -10
    return 0


def base_colour_texture(read_asset, material_asset: str) -> str:
    """The base colour texture of a material, following parents as needed.

    `read_asset` takes a pak path and returns its bytes. Anything unreadable
    ends the walk quietly - a missing material is a reason to show the mesh
    untextured, not a reason to fail.
    """
    seen: set[str] = set()
    current = material_asset
    for _ in range(MAX_PARENT_HOPS):
        if not current or current in seen:
            break
        seen.add(current)
        try:
            data = read_asset(current)
        except Exception:
            break
        try:
            parameters = texture_parameters(data)
        except Exception:
            parameters = []
        best = ""
        best_score = 0
        for parameter, texture in parameters:
            score = _score(parameter, texture)
            if score > best_score:
                best, best_score = texture, score
        if best:
            return best
        try:
            current = parent_material(data)
        except Exception:
            break
    return ""
