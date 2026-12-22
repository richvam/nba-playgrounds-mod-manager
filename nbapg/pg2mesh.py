"""NBA Playgrounds 2 models: read, list, texture and replace.

Meshes come back as the same `mesh.MeshAsset` the PG1 code produces, so
`render3d`, `meshexport` and `meshimport` work on them unchanged. `asset` holds
a PG2 content path without extension.

What UE 4.20 changed against the 4.14 layout described in `mesh`:

- **Vertex data is split** into separate position, tangent, UV and (skeletal)
  skin weight buffers, for both mesh classes.
- **Packed normals are signed bytes**, `b / 127`, where 4.14 used
  `b / 127.5 - 1`. The spare byte of the tangent is 127, that of the normal is
  the bitangent sign, +127 or -127.
- **StaticMesh LODs** end with one (empty) area-weighted sampler per section
  plus one for the LOD. After the LODs come strip flags and a distance field
  marker per LOD, the bounds, `bLODsShareStaticLighting`, eight screen sizes of
  (bCooked, float), an occluder flag with two bulk arrays behind it when set,
  the SpeedTree flag, and the material table.
- **SkeletalMesh** has `bCooked` before its LODs, and after the skin weights a
  colour buffer (only if `bHasVertexColors`), an adjacency buffer and a cloth
  buffer (only if a section is cloth).

52 meshes (33 static, 19 skeletal) are leftovers of an earlier, 4.19 cook: they
exist only in the base paks, while the patch paks replaced everything else.
They keep 4.14's unsigned normals, told apart by the tangent's spare byte (128
rather than 127), and the static ones a tail with plain float screen sizes and
no occluder flag. Nothing in an unversioned package announces that tail, so the
one matching the normals is read, and has to land exactly on the export's end.
"""

from __future__ import annotations

import io
import os
import struct
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
from PIL import Image

from . import (material, mesh, meshbuild, meshexport, meshimport, meshindex, pg2,
               pg2media, render3d)

STATIC_MESH = mesh.STATIC_MESH
SKELETAL_MESH = mesh.SKELETAL_MESH
MeshAsset = mesh.MeshAsset
MeshEntry = meshindex.MeshEntry
MeshError = mesh.MeshError
BuildError = meshbuild.BuildError

CACHE_VERSION = 1
MAX_PARENT_HOPS = 8
_CLOTH_BYTES = mesh.CLOTH_VERT_DATA_BYTES


# --------------------------------------------------------------------------
# vertex buffers
# --------------------------------------------------------------------------

def _is_unsigned(raw: bytes, high_precision: bool) -> bool:
    """Whether a tangent buffer has the pre-4.20 encoding.

    The tangent's spare component says so: 127 when signed, 128 when not.
    """
    spare = np.frombuffer(raw, "<i2" if high_precision else "i1")[3::8]
    return bool(len(spare)) and float((spare < 0).mean()) > 0.5


def _frames(raw: bytes, count: int, high_precision: bool) -> tuple[np.ndarray, np.ndarray]:
    """(tangents, normals) from the packed TangentX / TangentZ pairs."""
    if _is_unsigned(raw, high_precision):
        kind, half = ("<u2", 32767.5) if high_precision else ("u1", 127.5)
        packed = np.frombuffer(raw, kind).reshape(count, 8).astype(np.float32) / half - 1.0
    else:
        kind, top = ("<i2", 32767.0) if high_precision else ("i1", 127.0)
        packed = np.frombuffer(raw, kind).reshape(count, 8).astype(np.float32) / top
    return mesh._normalise(packed[:, 0:3]), mesh._normalise(packed[:, 4:7])


def _positions(r: mesh._Reader) -> np.ndarray:
    r.i32()                                     # stride, mirrored by the array
    declared = r.count()
    raw, _, count = r.bulk_array(12)
    if count != declared:
        raise MeshError("position buffer disagrees with its own vertex count")
    return np.frombuffer(raw, "<f4").reshape(count, 3).copy()


def _vertex_frames(r: mesh._Reader, count: int
                   ) -> tuple[np.ndarray, np.ndarray, list[np.ndarray], bool, bool, bool]:
    """FStaticMeshVertexBuffer: (tangents, normals, uv sets, wide uvs, wide
    tangents, unsigned tangents)."""
    r.strip_flags()
    sets, vertices = r.i32(), r.count()
    full, high = bool(r.i32()), bool(r.i32())
    if vertices != count or not 0 <= sets <= 8:
        raise MeshError("tangent buffer disagrees with the position buffer")
    raw, _, n = r.bulk_array(16 if high else 8)
    if n != count:
        raise MeshError("tangent buffer has the wrong length")
    tangents, normals = _frames(raw, count, high)
    unsigned = _is_unsigned(raw, high)
    raw, _, n = r.bulk_array(8 if full else 4)
    if n != count * sets:
        raise MeshError("UV buffer has the wrong length")
    uvs = np.frombuffer(raw, "<f4" if full else "<f2").reshape(count, sets, 2)
    return (tangents, normals,
            [uvs[:, i].astype(np.float32) for i in range(sets)], full, high, unsigned)


def _colors(r: mesh._Reader) -> np.ndarray | None:
    r.strip_flags()
    r.i32()                                     # stride
    if not r.count():
        return None
    raw, _, n = r.bulk_array(4)
    return np.frombuffer(raw, np.uint8).reshape(n, 4)[:, [2, 1, 0, 3]].copy()


# --------------------------------------------------------------------------
# static mesh
# --------------------------------------------------------------------------

class _StaticLayout:
    """Where a StaticMesh export's parts lie, and how they were cooked."""
    lods_at = 0              # offset of the LOD count
    bounds_at = 0            # offset of the render bounds, after the LODs
    lods: list
    full_precision_uvs = False
    high_precision_tangents = False
    unsigned_tangents = False
    section_flags: dict      # slot -> (bEnableCollision, bCastShadow)
    materials: list          # [(object reference, slot name)]


def _static_lod(r: mesh._Reader, layout: _StaticLayout) -> mesh.LOD:
    first = not layout.lods
    r.strip_flags()
    sections = []
    for _ in range(r.count(1 << 16)):
        slot, start, triangles, low, high, collide, shadow = (r.i32() for _ in range(7))
        sections.append(mesh.Section(slot, start, triangles, low, high))
        if first:
            layout.section_flags.setdefault(slot, (collide, shadow))
    r.f32()                                     # MaxDeviation
    positions = _positions(r)
    tangents, normals, uvs, full, high_tangents, unsigned = _vertex_frames(r, len(positions))
    if first:
        layout.full_precision_uvs = full
        layout.high_precision_tangents = high_tangents
        layout.unsigned_tangents = unsigned
    colors = _colors(r)
    wide = bool(r.i32())
    indices = mesh._triangles(r.bulk_array(1)[0], wide, len(positions))
    for _ in range(4):                          # reversed, depth, reversed depth, adjacency
        r.i32()
        r.bulk_array(1)
    for _ in range(len(sections) + 1):          # area-weighted samplers
        r.raw(4 * r.count())
        r.raw(4 * r.count())
        r.f32()
    return mesh.LOD(positions=positions, normals=normals, tangents=tangents, uvs=uvs,
                    indices=indices, sections=sections, colors=colors)


def _material_table(r: mesh._Reader, names: list[str]) -> list[tuple[int, str]]:
    out = []
    for _ in range(r.count(1 << 12)):
        ref, index, number = r.i32(), r.i32(), r.i32()
        if not 0 <= index < len(names):
            raise MeshError("a material slot has no name")
        out.append((ref, names[index] + (f"_{number - 1}" if number else "")))
        r.raw(24)                               # FMeshUVChannelInfo
    return out


def _read_static(blob: bytes, names: list[str], start: int
                 ) -> tuple[_StaticLayout, tuple, tuple]:
    r = mesh._Reader(blob, start)
    mesh._skip_object_guid(r)
    r.strip_flags()
    if not r.i32():
        raise MeshError("this StaticMesh was not cooked with render data")
    r.raw(4 + 4 + 16)                           # BodySetup, NavCollision, LightingGuid
    r.raw(4 * r.count(1 << 12))                 # sockets
    layout = _StaticLayout()
    layout.lods, layout.section_flags = [], {}
    layout.lods_at = r.p
    for _ in range(r.count(64)):
        layout.lods.append(_static_lod(r, layout))
    r.strip_flags()
    for _ in layout.lods:
        if r.i32():
            raise MeshError("this StaticMesh carries distance field data")
    layout.bounds_at = r.p
    origin, extent = r.vec3(), r.vec3()
    r.f32()
    r.i32()                                     # bLODsShareStaticLighting
    modern = not layout.unsigned_tangents
    r.raw(64 if modern else 32)                 # screen sizes
    if modern and r.i32():                      # occluder: vertices, indices
        r.bulk_array(12)
        r.bulk_array(2)
    if r.i32():
        r.raw(mesh.SPEEDTREE_WIND_BYTES)
    layout.materials = _material_table(r, names)
    if r.p != len(blob):
        raise MeshError("the data after the geometry does not parse")
    return layout, origin, extent


# --------------------------------------------------------------------------
# skeletal mesh
# --------------------------------------------------------------------------

def _skeletal_lod(r: mesh._Reader, bones: int, has_colors: bool) -> mesh.LOD:
    strip = r.strip_flags()
    sections, bone_maps = [], []
    for _ in range(r.count(1 << 16)):
        r.strip_flags()
        slot, start, triangles = r.u16(), r.u32(), r.u32()
        r.raw(8)                                # bRecomputeTangent, bCastShadow
        base = r.u32()
        cloth = r.count()
        r.raw(cloth * _CLOTH_BYTES)
        bone_maps.append(r.u16_array())
        vertices = r.count()
        r.raw(4 + 2 + 16 + 4)                   # influences, cloth asset, cloth data
        r.raw(4 * r.count())                    # duplicated vertices
        r.raw(8 * r.count())
        disabled = bool(r.i32())
        sections.append(mesh.Section(slot, start, triangles, base,
                                     base + max(vertices - 1, 0),
                                     disabled=disabled, cloth=cloth > 0))
    width = r.u8()
    if width not in (2, 4):
        raise MeshError("the index buffer has an unknown width")
    index_bytes, _, _ = r.bulk_array(width)
    r.u16_array()                               # ActiveBoneIndices
    r.u16_array()                               # RequiredBones
    positions = _positions(r)
    count = len(positions)
    tangents, normals, uvs, *_cooked = _vertex_frames(r, count)

    r.strip_flags()                             # skin weights
    r.i32()                                     # bExtraBoneInfluences
    r.count()
    raw, size, n = r.bulk_array()
    if n != count or size not in (8, 16):
        raise MeshError("skin weights disagree with the position buffer")
    influences = size // 2
    rows = np.frombuffer(raw, np.uint8).reshape(count, size)
    local, weights = rows[:, :influences], rows[:, influences:]
    # Strongest first: the exporters keep the first four influences.
    order = np.argsort(-weights.astype(np.int16), axis=1, kind="stable")
    local = np.take_along_axis(local, order, 1)
    weights = np.take_along_axis(weights, order, 1).astype(np.float32) / 255.0
    bone_indices = np.zeros(local.shape, np.uint16)
    for section, bone_map in zip(sections, bone_maps):
        lo, hi = section.min_vertex, section.max_vertex + 1
        if bone_map.size and hi <= count:
            bone_indices[lo:hi] = bone_map[np.minimum(local[lo:hi], bone_map.size - 1)]
    if bones and int(bone_indices.max(initial=0)) >= bones:
        raise MeshError("a vertex is bound to a bone the skeleton does not have")

    colors = _colors(r) if has_colors else None
    if not strip[1] & 1:                        # adjacency, unless stripped
        r.u8()
        r.bulk_array()
    if any(s.cloth for s in sections):
        r.strip_flags()
        r.bulk_array()
        r.raw(8 * r.count())                    # section -> cloth mapping ranges
    return mesh.LOD(positions=positions, normals=normals, tangents=tangents, uvs=uvs,
                    indices=mesh._triangles(index_bytes, width == 4, count),
                    sections=sections, colors=colors,
                    bone_indices=bone_indices, bone_weights=weights)


def _read_skeletal(blob: bytes, names: list[str], start: int, has_colors: bool):
    r = mesh._Reader(blob, start)
    mesh._skip_object_guid(r)
    r.strip_flags()
    origin, extent = r.vec3(), r.vec3()
    r.f32()
    materials = _material_table(r, names)

    info = []
    for _ in range(r.count(1 << 16)):
        index, number, parent = r.i32(), r.i32(), r.i32()
        if not 0 <= index < len(names):
            raise MeshError("a bone has no name")
        info.append((names[index] + (f"_{number - 1}" if number else ""), parent))
    if r.count(1 << 16) != len(info):
        raise MeshError("reference pose does not match the bone list")
    bones = []
    for name, parent in info:
        rotation, translation, scale = r.quat(), r.vec3(), r.vec3()
        bones.append(mesh.Bone(name, parent, translation, rotation, scale))
    r.raw(12 * r.count(1 << 16))                # name -> index map

    if not r.i32():
        raise MeshError("this SkeletalMesh was not cooked with render data")
    lods = [_skeletal_lod(r, len(bones), has_colors) for _ in range(r.count(64))]
    if len(blob) - r.p != 4:                    # one empty array closes the export
        raise MeshError("the data after the geometry does not parse")
    return lods, bones, materials, origin, extent


# --------------------------------------------------------------------------
# entry points
# --------------------------------------------------------------------------

def _mesh_export(pkg: pg2.Package420) -> tuple[int, str]:
    for i, export in enumerate(pkg.exports):
        kind = pkg.class_of(export)
        if kind in mesh.MESH_CLASSES:
            return i, kind
    raise MeshError("no StaticMesh or SkeletalMesh in this package")


def _reference(pkg: pg2.Package420, ref: int, own_path: str) -> tuple[str, str]:
    """(package path, object name) behind an object reference."""
    if ref < 0 and -ref - 1 < len(pkg.imports):
        return pkg.import_package(ref), pkg.resolve(ref)
    if ref > 0:                                 # an object in this very package
        return "/Game/" + own_path, pkg.resolve(ref)
    return "", ""


def parse_package(pkg: pg2.Package420, path: str = "") -> MeshAsset:
    """The mesh in an already opened package."""
    index, kind = _mesh_export(pkg)
    blob = pkg.export_blob(index)
    try:
        tags, start = pg2media.walk_tags(pkg.names, blob)
        bones: list[mesh.Bone] = []
        if kind == STATIC_MESH:
            layout, origin, extent = _read_static(blob, pkg.names, start)
            lods, table = layout.lods, layout.materials
        else:
            has_colors = any(t.name == "bHasVertexColors" and blob[t.value_at - 2]
                             for t in tags)
            lods, bones, table, origin, extent = _read_skeletal(
                blob, pkg.names, start, has_colors)
    except (struct.error, IndexError, ValueError) as exc:
        if isinstance(exc, MeshError):
            raise
        raise MeshError(f"the mesh does not parse: {exc}") from exc
    materials = []
    for slot, (ref, slot_name) in enumerate(table):
        package, leaf = _reference(pkg, ref, path)
        materials.append(mesh.MaterialSlot(slot_name or f"Slot {slot}", package, leaf))
    return MeshAsset(kind=kind, asset=path, name=pkg.exports[index].object_name,
                     lods=lods, materials=materials, bones=bones,
                     bounds_origin=origin, bounds_extent=extent)


def parse_mesh(uasset: bytes, uexp: bytes, path: str = "") -> MeshAsset:
    """The mesh in a split package's bytes."""
    return parse_package(pg2.read_package_420(uasset, uexp), path)


def load_mesh(archive: pg2.PG2Archive, path: str) -> MeshAsset:
    """The shipped mesh at a content path."""
    return parse_package(archive.package(path), path)


# --------------------------------------------------------------------------
# index
# --------------------------------------------------------------------------

# Path fragment -> category; the first match wins.
_CATEGORIES = (
    ("characters/models/players/", "Player Models"),
    ("characters/models/bodies/", "Player Bodies"),
    ("crowd", "Crowd"),
    ("models/npc/", "Sideline Characters"),
    ("vanity_items", "Vanity Items"),
    ("vanityitems", "Vanity Items"),
    ("/outfits/", "Outfits"),
    ("/balls/", "Balls"),
    ("basket_", "Baskets"),
    ("_basket", "Baskets"),
    ("/basket", "Baskets"),
    ("character/", "Characters"),
    ("characters/", "Characters"),
    ("effects", "Effects"),
    ("test/", "Unused Test Assets"),
    ("maps/", "Courts"),
    ("playgrounds/", "Courts"),
    ("enviroment/", "Environments"),
)


def categorise(path: str) -> str:
    low = path.lower()
    if low.startswith("test/"):
        return "Unused Test Assets"
    return next((label for fragment, label in _CATEGORIES if fragment in low), "Other")


def describe(archive: pg2.PG2Archive, path: str) -> MeshEntry:
    parsed = load_mesh(archive, path)
    size = sum(archive.files[path + ext][1].uncompressed_size
               for ext in (".uasset", ".uexp", ".ubulk") if path + ext in archive.files)
    folder, _, name = path.rpartition("/")
    return MeshEntry(asset=path, name=name, folder=folder, category=categorise(path),
                     kind=parsed.kind, vertices=parsed.vertex_count,
                     triangles=parsed.triangle_count, lods=len(parsed.lods),
                     materials=len(parsed.materials), bones=len(parsed.bones), size=size)


def build_index(archive: pg2.PG2Archive, progress=None) -> list[MeshEntry]:
    """Every mesh in the game, sorted by name.

    `progress(done, total)` may return False to stop (raises KeyboardInterrupt).
    """
    paths = pg2media.paths_of_class(archive, mesh.MESH_CLASSES)
    entries = []
    for i, path in enumerate(paths):
        try:
            entry = describe(archive, path)
            if entry.triangles:
                entries.append(entry)
        except (MeshError, pg2.PG2Error):
            pass
        if progress is not None and (i % 100 == 0 or i == len(paths) - 1):
            if progress(i + 1, len(paths)) is False:
                raise KeyboardInterrupt("mesh scan cancelled")
    entries.sort(key=lambda e: e.name.lower())
    return entries


def get_index(archive: pg2.PG2Archive, cache: str | os.PathLike | None = None,
              progress=None) -> list[MeshEntry]:
    """`build_index`, reusing the JSON file `cache` until the paks change."""
    if cache:
        rows = pg2media.load_cache(Path(cache), CACHE_VERSION, archive)
        if rows is not None:
            try:
                return [MeshEntry(**row) for row in rows]
            except TypeError:
                pass
    entries = build_index(archive, progress)
    if cache:
        pg2media.save_cache(Path(cache), CACHE_VERSION, archive, [asdict(e) for e in entries])
    return entries


# --------------------------------------------------------------------------
# textures
# --------------------------------------------------------------------------

def content_path(archive: pg2.PG2Archive, package: str) -> str:
    """`/Game/X/Y` -> the content path the paks use, "" when it is not there.

    References do not always agree with the paks on capitalisation.
    """
    if not package.startswith("/Game/"):
        return ""                               # engine content is not in PG2Archive
    path = package.removeprefix("/Game/")
    if archive.has(path):
        return path
    lookup = getattr(archive, "_lowercase_paths", None)
    if lookup is None:
        lookup = {rel.removesuffix(".uasset").lower(): rel.removesuffix(".uasset")
                  for rel in archive.files if rel.endswith(".uasset")}
        archive._lowercase_paths = lookup
    return lookup.get(path.lower(), "")


def texture_parameters(pkg: pg2.Package420, path: str = "") -> list[tuple[str, str]]:
    """A material instance's texture parameters: (name, texture package path)."""
    if not pkg.exports:
        return []
    names, blob = pkg.names, pkg.export_blob(0)
    out = []
    for tag in pg2media.walk_tags(names, blob)[0]:
        if tag.name != "TextureParameterValues" or tag.type != "ArrayProperty":
            continue
        count = struct.unpack_from("<i", blob, tag.value_at)[0]
        at = tag.value_at + 4 + material.STRUCT_ARRAY_TAG_SIZE
        for _ in range(count):
            members, at = pg2media.walk_tags(names, blob, at)
            parameter, texture = "", ""
            for member in members:
                if member.name == "ParameterInfo":
                    for inner in pg2media.walk_tags(names, blob, member.value_at)[0]:
                        if inner.name == "Name":
                            parameter = names[struct.unpack_from("<i", blob, inner.value_at)[0]]
                elif member.name == "ParameterName":
                    parameter = names[struct.unpack_from("<i", blob, member.value_at)[0]]
                elif member.name == "ParameterValue":
                    ref = struct.unpack_from("<i", blob, member.value_at)[0]
                    texture = _reference(pkg, ref, path)[0]
            if texture:
                out.append((parameter, texture))
    return out


def _parent(pkg: pg2.Package420) -> str:
    blob = pkg.export_blob(0)
    for tag in pg2media.walk_tags(pkg.names, blob)[0]:
        if tag.name == "Parent" and tag.type == "ObjectProperty":
            return _reference(pkg, struct.unpack_from("<i", blob, tag.value_at)[0], "")[0]
    return ""


def _score(parameter: str, texture: str) -> int:
    """`material._score`, with PG2's spellings and its "ColorMask" excluded."""
    name = parameter.lower().replace("difuse", "diffuse")
    if "diffuse" not in name and any(w in name for w in ("mask", "normal", "reflect", "cubemap")):
        return -10
    return material._score(name, texture)


def base_colour_texture(archive: pg2.PG2Archive, material_package: str) -> str:
    """Content path of the texture that best stands for a material's colour.

    Follows instance -> parent. A base material keeps no parameter list once
    cooked, so there the textures it imports are ranked by name instead.
    """
    seen = set()
    current = content_path(archive, material_package)
    while current and current not in seen and len(seen) < MAX_PARENT_HOPS:
        seen.add(current)
        try:
            pkg = archive.package(current)
            found = texture_parameters(pkg, current)
            parent = _parent(pkg)
        except (pg2.PG2Error, struct.error, IndexError):
            return ""
        if not parent and not found:
            found = [("", pkg.import_package(-i - 1)) for i, entry in enumerate(pkg.imports)
                     if entry.class_name == "Texture2D"]
            if len(found) == 1 and _score(*found[0]) == 0:
                return content_path(archive, found[0][1])
        ranked = sorted(((_score(p, t), t) for p, t in found), key=lambda item: -item[0])
        for score, texture in ranked:
            resolved = content_path(archive, texture) if score > 0 else ""
            if resolved:
                return resolved
        current = content_path(archive, parent)
    return ""


def slot_texture(archive: pg2.PG2Archive, parsed: MeshAsset, slot: int = 0,
                 max_size: int | None = 1024) -> Image.Image | None:
    """The picture for one material slot, or None to show it untextured."""
    if not 0 <= slot < len(parsed.materials):
        return None
    path = base_colour_texture(archive, parsed.materials[slot].asset)
    if not path:
        return None
    try:
        return pg2.decode_texture_420(archive.package(path), max_size)
    except Exception:                           # a texture format the app cannot decode
        return None


def build_scene(archive: pg2.PG2Archive, parsed: MeshAsset, lod: int = 0,
                textured: bool = True) -> render3d.Scene:
    """A `render3d.Scene` with every material slot wearing its own texture."""
    level = parsed.lods[lod]
    textures, slots = [], []
    for section in level.drawn_sections:
        slots.append(np.full(section.num_triangles, section.material_index, np.int64))
    if textured:
        used = {s.material_index for s in level.drawn_sections}
        for slot in range(max(used, default=-1) + 1):
            image = slot_texture(archive, parsed, slot) if slot in used else None
            textures.append(None if image is None
                            else np.asarray(image.convert("RGB"), np.uint8))
    indices = level.drawn_indices
    owners = np.concatenate(slots) if slots else np.zeros(0, np.int64)
    if len(owners) != len(indices):             # sections that do not tile the buffer
        owners = np.resize(owners, len(indices)) if len(owners) else np.zeros(len(indices), np.int64)
    return render3d.Scene(positions=level.positions, indices=indices,
                          normals=level.normals,
                          uvs=level.uvs[0] if level.uvs else None, colors=level.colors,
                          textures=textures or None,
                          triangle_textures=owners if textures else None)


def export_mesh(archive: pg2.PG2Archive, path: str, destination: str | os.PathLike,
                options: meshexport.ExportOptions | None = None,
                with_texture: bool = True) -> list[Path]:
    """Write a mesh as OBJ, GLB, PLY or STL, by `destination`'s extension."""
    parsed = load_mesh(archive, path)
    options = options or meshexport.ExportOptions()
    if with_texture and options.texture_png is None:
        image = slot_texture(archive, parsed, 0, None)
        if image is not None:
            buffer = io.BytesIO()
            image.convert("RGBA").save(buffer, format="PNG")
            options.texture_png = buffer.getvalue()
    return meshexport.export_mesh(parsed, destination, options)


# --------------------------------------------------------------------------
# replacing a static mesh
# --------------------------------------------------------------------------

def _pack_frames(tangents, sign, normals, high_precision: bool, unsigned: bool) -> bytes:
    if unsigned:                                # as a pre-4.20 cook wrote them
        top, kind = (65535, "<u2") if high_precision else (255, "u1")
        rows = np.empty((len(normals), 8), dtype=kind)
        for at, vectors in ((0, tangents), (4, normals)):
            scaled = np.clip(vectors, -1, 1) * (top / 2) + top / 2
            rows[:, at:at + 3] = np.floor(scaled + 0.5)
        rows[:, 3] = (top + 1) // 2
        rows[:, 7] = np.where(sign < 0, 0, top)
        return rows.tobytes()
    top, kind = (32767, "<i2") if high_precision else (127, "i1")
    rows = np.empty((len(normals), 8), dtype=kind)
    rows[:, 0:3] = np.rint(np.clip(tangents, -1, 1) * top)
    rows[:, 3] = top
    rows[:, 4:7] = np.rint(np.clip(normals, -1, 1) * top)
    rows[:, 7] = np.where(sign < 0, -top, top)
    return rows.tobytes()


def _write_static_lod(imported: meshimport.ImportedMesh, layout: _StaticLayout,
                      sections, indices, report: meshbuild.BuildReport) -> bytes:
    original = layout.lods[0]
    positions = np.ascontiguousarray(imported.positions, "<f4")
    normals = mesh._normalise(imported.normals.astype(np.float32))
    uvs = imported.uvs.astype(np.float32)
    tangents, sign = meshbuild.compute_tangents(positions, normals, uvs, indices)
    count = len(positions)
    wide = count > 0xFFFF
    bulk = meshbuild._bulk_array

    out = bytearray(b"\x01\x00")
    out += struct.pack("<i", len(sections))
    for slot, first, triangles in sections:
        block = indices[first // 3:first // 3 + triangles]
        out += struct.pack("<7i", slot, first, triangles, int(block.min()),
                           int(block.max()), *layout.section_flags.get(slot, (1, 1)))
    out += struct.pack("<f", 0.0)                       # MaxDeviation
    out += struct.pack("<ii", 12, count) + bulk(positions.tobytes(), 12, count)

    sets = max(original.uv_count, 1)
    full, high = layout.full_precision_uvs, layout.high_precision_tangents
    out += b"\x01\x00" + struct.pack("<4i", sets, count, int(full), int(high))
    out += bulk(_pack_frames(tangents, sign, normals, high, layout.unsigned_tangents),
                16 if high else 8, count)
    packed = np.repeat(uvs.astype("<f4" if full else "<f2")[:, None], sets, axis=1)
    out += bulk(packed.tobytes(), 8 if full else 4, count * sets)

    out += b"\x01\x00"
    if imported.colors is not None:
        bgra = np.ascontiguousarray(imported.colors, np.uint8)[:, [2, 1, 0, 3]]
        out += struct.pack("<ii", 4, count) + bulk(bgra.tobytes(), 4, count)
    else:
        out += struct.pack("<ii", 0, 0)
        if original.colors is not None:
            report.warnings.append(
                "the original had vertex colours and the replacement does not")

    reversed_winding = indices[:, ::-1]
    for buffer in (indices, reversed_winding, indices, reversed_winding,
                   meshbuild._adjacency(indices, wide)):
        out += meshbuild._index_buffer(buffer.reshape(-1), wide)
    out += bytes(12 * (len(sections) + 1))              # empty samplers
    return bytes(out)


def _with_extended_bounds(prefix: bytes, names: list[str], bounds: bytes) -> bytes:
    """The property list with `ExtendedBounds`, which culling reads, updated.

    A cooked list leaves out members at their default, and those stay out.
    """
    values = {"Origin": bounds[:12], "BoxExtent": bounds[12:24], "SphereRadius": bounds[24:]}
    out = bytearray(prefix)
    for tag in pg2media.walk_tags(names, prefix)[0]:
        if tag.name == "ExtendedBounds":
            for member in pg2media.walk_tags(names, prefix, tag.value_at)[0]:
                if member.name in values and member.size == len(values[member.name]):
                    out[member.value_at:member.value_at + member.size] = values[member.name]
    return bytes(out)


def _with_slot_names(imported: meshimport.ImportedMesh, slot_names: list[str],
                     material_names: list[str]) -> meshimport.ImportedMesh:
    """The model with groups named after a material renamed to that one's slot.

    An exported OBJ names materials, and in PG2 those seldom match the slots.
    """
    slots = {name.lower() for name in slot_names}
    leaves = [name.lower() for name in material_names]
    groups = []
    for group in imported.groups:
        key = group.name.strip().lower()
        if key and key not in slots and leaves.count(key) == 1:
            group = replace(group, name=slot_names[leaves.index(key)])
        groups.append(group)
    return replace(imported, groups=groups)


def build_static_mesh(uasset: bytes, uexp: bytes, imported: meshimport.ImportedMesh
                      ) -> tuple[dict[str, bytes], meshbuild.BuildReport]:
    """Rebuild a StaticMesh package around a model from `meshimport.load`.

    Returns (`{".uasset": ..., ".uexp": ...}`, report). As for PG1: the model
    becomes the only LOD, its groups go to the asset's existing material slots,
    and the collision shape stays that of the original. A `.ubulk` beside the
    mesh stays valid as it is.
    """
    pkg = pg2.read_package_420(uasset, uexp)
    export_index, kind = _mesh_export(pkg)
    if kind != STATIC_MESH:
        raise BuildError("only StaticMesh assets can be replaced")
    if (imported.vertex_count > meshbuild.MAX_VERTICES
            or imported.triangle_count > meshbuild.MAX_TRIANGLES):
        raise BuildError(f"the replacement is too large: {imported.vertex_count:,} vertices, "
                         f"{imported.triangle_count:,} triangles")
    blob = pkg.export_blob(export_index)
    layout, _origin, _extent = _read_static(
        blob, pkg.names, pg2media.walk_tags(pkg.names, blob)[1])
    if not layout.lods:
        raise BuildError("this mesh has no geometry to replace")

    report = meshbuild.BuildReport(vertices=imported.vertex_count,
                                   triangles=imported.triangle_count,
                                   uv_sets=max(layout.lods[0].uv_count, 1))
    if len(layout.lods) > 1:
        report.warnings.append(f"the original had {len(layout.lods)} LODs; the "
                               "replacement becomes a single LOD")
    if layout.unsigned_tangents:
        report.warnings.append("this mesh was cooked before the game's last engine "
                               "update; the game may not load it at all")
    slot_names = [name for _ref, name in layout.materials]
    sections, indices = meshbuild._sections(
        _with_slot_names(imported, slot_names,
                         [_reference(pkg, ref, "")[1] for ref, _name in layout.materials]),
        max(len(slot_names), 1), slot_names, report)
    report.sections = len(sections)
    before = len({s.material_index for s in layout.lods[0].sections})
    after = len({slot for slot, _first, _count in sections})
    if after < before:
        report.warnings.append(f"the original drew with {before} materials and the "
                               f"replacement uses {after}")

    bounds = meshbuild._bounds(np.ascontiguousarray(imported.positions, "<f4"))
    new_blob = (_with_extended_bounds(blob[:layout.lods_at], pkg.names, bounds)
                + struct.pack("<i", 1)
                + _write_static_lod(imported, layout, sections, indices, report)
                + b"\x01\x00" + struct.pack("<i", 0)    # no distance field
                + bounds + blob[layout.bounds_at + 28:])
    new_uasset, new_uexp = pg2media.rebuild(uasset, uexp, export_index, new_blob)
    parse_mesh(new_uasset, new_uexp)           # never hand back something unreadable
    return {".uasset": new_uasset, ".uexp": new_uexp}, report


def replace_static_mesh(archive: pg2.PG2Archive, path: str, model: str | os.PathLike,
                        scale: float | None = None
                        ) -> tuple[dict[str, bytes], meshbuild.BuildReport]:
    """`build_static_mesh` from a shipped mesh and an OBJ/GLB/PLY/STL file."""
    uasset, uexp, _ubulk = pg2media.read_split(archive, path)
    return build_static_mesh(uasset, uexp, meshimport.load(model, scale))
