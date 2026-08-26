"""Rebuilding a cooked StaticMesh export around new geometry.

Importing a model is the reverse of `mesh.parse_mesh`: the render data is
written out again from scratch, and `upackage` repairs the offsets the change
in size moves. Unlike a texture import - which only overwrites mip payloads and
so keeps the file's exact length - a mesh import resizes the export, because a
replacement has its own vertex and triangle counts.

What is rebuilt, and what is kept:

- **Rebuilt.** Sections, the position buffer, the tangent/UV buffer, the colour
  buffer, and all five index buffers. The render bounds, and the `ExtendedBounds`
  property that culling actually reads.
- **Kept byte for byte.** Everything before the render data - the tagged
  properties, the body setup and nav collision references, the lighting guid,
  the sockets - and the material table at the very end. Replacing geometry does
  not touch which materials the mesh uses.

Three decisions worth knowing about, each recorded in the import's warnings
when it applies:

- **One LOD.** The replacement becomes LOD0 and any other levels are dropped.
  Generating LODs would mean simplifying the user's mesh behind their back, and
  a single-LOD static mesh is something the engine handles perfectly well.
- **UV channel count is preserved.** A mesh cooked with three UV sets is
  written back with three, the spare channels copying UV0, because
  `LightMapCoordinateIndex` points at one of them and must stay in range.
  Baked lightmap UVs cannot survive a geometry change in any case.
- **Adjacency is self-referential.** The adjacency buffer feeds hardware
  tessellation and needs neighbour information this pipeline does not compute,
  so each triangle is written as its own neighbour - the same thing the engine's
  own builder writes for an edge with nothing across it. It is well-formed, and
  it is only read at all by a tessellating material.

Collision is not rebuilt. The `BodySetup` export still describes the shape of
the mesh that was replaced, so a wildly different replacement will collide like
the old one.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

from . import mesh, meshimport, roster, upackage


class BuildError(ValueError):
    pass


MAX_VERTICES = 2_000_000
MAX_TRIANGLES = 2_000_000


@dataclass
class BuildReport:
    vertices: int = 0
    triangles: int = 0
    sections: int = 0
    uv_sets: int = 0
    warnings: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return (f"{self.triangles:,} triangles, {self.vertices:,} vertices, "
                f"{self.sections} section(s)")


# --------------------------------------------------------------------------
# packing helpers
# --------------------------------------------------------------------------

def pack_normals(vectors: np.ndarray, w: np.ndarray | int = 128) -> np.ndarray:
    """Pack unit vectors into FPackedNormal's four bytes.

    The engine decodes a byte as `b / 127.5 - 1`, so encoding is the inverse
    rounded to nearest - which sends zero to 128, exactly what the shipped data
    holds in the unused component.
    """
    scaled = np.asarray(vectors, dtype=np.float32) * 127.5 + 127.5
    out = np.zeros((len(scaled), 4), dtype=np.uint8)
    out[:, :3] = np.clip(np.floor(scaled + 0.5), 0, 255).astype(np.uint8)
    out[:, 3] = w
    return out


def compute_tangents(positions: np.ndarray, normals: np.ndarray, uvs: np.ndarray,
                     indices: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Per-vertex tangents and bitangent signs, the usual UV-gradient fit.

    Returns tangents orthogonal to the normals, and the sign that tells a
    shader which way to take the bitangent as `cross(normal, tangent) * sign`.
    """
    tris = indices.astype(np.int64)
    corners = positions[tris].astype(np.float64)
    corner_uvs = uvs[tris].astype(np.float64)

    edge1 = corners[:, 1] - corners[:, 0]
    edge2 = corners[:, 2] - corners[:, 0]
    duv1 = corner_uvs[:, 1] - corner_uvs[:, 0]
    duv2 = corner_uvs[:, 2] - corner_uvs[:, 0]

    determinant = duv1[:, 0] * duv2[:, 1] - duv2[:, 0] * duv1[:, 1]
    # A triangle with no UV area gives no direction to follow; leave it at
    # zero and let the fallback below pick something perpendicular.
    usable = np.abs(determinant) > 1e-12
    scale = np.divide(1.0, determinant, out=np.zeros_like(determinant), where=usable)
    face_tangent = (edge1 * duv2[:, 1, None] - edge2 * duv1[:, 1, None]) * scale[:, None]
    face_bitangent = (edge2 * duv1[:, 0, None] - edge1 * duv2[:, 0, None]) * scale[:, None]

    tangent = np.zeros_like(positions, dtype=np.float64)
    bitangent = np.zeros_like(positions, dtype=np.float64)
    for column in range(3):
        np.add.at(tangent, tris[:, column], face_tangent)
        np.add.at(bitangent, tris[:, column], face_bitangent)

    # Gram-Schmidt against the normal, so the tangent frame stays orthogonal.
    normals = normals.astype(np.float64)
    tangent -= normals * (normals * tangent).sum(axis=1, keepdims=True)
    lengths = np.linalg.norm(tangent, axis=1, keepdims=True)

    weak = lengths[:, 0] < 1e-8
    if weak.any():
        fallback = np.cross(normals[weak], np.array([0.0, 0.0, 1.0]))
        degenerate = np.linalg.norm(fallback, axis=1) < 1e-8
        if degenerate.any():
            fallback[degenerate] = np.cross(normals[weak][degenerate],
                                            np.array([0.0, 1.0, 0.0]))
        tangent[weak] = fallback
        lengths = np.linalg.norm(tangent, axis=1, keepdims=True)

    tangent /= np.maximum(lengths, 1e-12)
    sign = np.where((np.cross(normals, tangent) * bitangent).sum(axis=1) < 0,
                    -1.0, 1.0)
    return tangent.astype(np.float32), sign


def _bulk_array(payload: bytes, element_size: int, count: int) -> bytes:
    return struct.pack("<ii", element_size, count) + payload


def _index_buffer(indices: np.ndarray, wide: bool) -> bytes:
    dtype = "<u4" if wide else "<u2"
    payload = np.ascontiguousarray(indices, dtype=dtype).tobytes()
    return struct.pack("<i", 1 if wide else 0) + _bulk_array(payload, 1, len(payload))


def _adjacency(indices: np.ndarray, wide: bool) -> np.ndarray:
    """PN-AEN adjacency where every triangle is its own neighbour.

    The layout is twelve indices per triangle: the three corners, then six for
    the dominant edges and three for the dominant positions. Pointing those
    back at the triangle's own corners is what the engine writes wherever an
    edge has no neighbour across it.
    """
    a, b, c = indices[:, 0], indices[:, 1], indices[:, 2]
    columns = [a, b, c, a, b, b, c, c, a, a, b, c]
    dtype = np.uint32 if wide else np.uint16
    return np.stack(columns, axis=1).astype(dtype).reshape(-1)


# --------------------------------------------------------------------------
# reading the original's layout
# --------------------------------------------------------------------------

@dataclass
class _Layout:
    """Where the parts of an existing StaticMesh export begin and end."""
    prefix: bytes           # everything up to the LOD array
    lod_count: int
    uv_sets: int
    full_precision_uvs: bool
    had_colors: bool
    share_static_lighting: int
    screen_sizes: bytes     # ScreenSize[8], verbatim
    speedtree_wind: bytes   # FSpeedTreeWind, verbatim, empty when there is none
    material_tail: bytes    # the material table, verbatim, to the end
    properties_end: int


def _read_layout(blob: bytes, names: list[str]) -> _Layout:
    reader = mesh._Reader(blob, mesh._properties_end(blob, names))
    properties_end = reader.p
    mesh._skip_object_guid(reader)
    reader.strip_flags()
    if not reader.i32():
        raise BuildError("this StaticMesh was not cooked with render data")
    reader.i32()                                # BodySetup
    reader.i32()                                # NavCollision
    reader.raw(16)                              # LightingGuid
    for _ in range(reader.count(1 << 12)):
        reader.i32()                            # sockets
    prefix = blob[:reader.p]

    lod_count = reader.count(64)
    uv_sets, full_precision, had_colors = 1, False, False
    for index in range(lod_count):
        lod_uvs, lod_precise, lod_colors = _skim_lod(reader)
        if index == 0:
            uv_sets, full_precision, had_colors = lod_uvs, lod_precise, lod_colors
    reader.raw(4 * lod_count + 2)               # distance-field markers
    reader.raw(28)                              # bounds
    share = reader.i32()                        # bLODsShareStaticLighting
    screen_sizes = reader.raw(4 * 8)            # ScreenSize per LOD slot
    wind = b""
    if reader.i32():                            # bHasSpeedTreeWind
        wind = reader.raw(mesh.SPEEDTREE_WIND_BYTES)
    return _Layout(prefix=prefix, lod_count=lod_count, uv_sets=uv_sets,
                   full_precision_uvs=full_precision, had_colors=had_colors, share_static_lighting=share,
                   screen_sizes=screen_sizes, speedtree_wind=wind,
                   material_tail=blob[reader.p:], properties_end=properties_end)


def _skim_lod(reader) -> tuple[int, bool, bool]:
    """Step over one LOD, reporting how its vertex buffer was cooked."""
    reader.strip_flags()
    for _ in range(reader.count(1 << 16)):
        for _ in range(7):
            reader.i32()
    reader.f32()                                # MaxDeviation
    reader.i32()                                # position stride
    reader.count()
    reader.bulk_array(12)
    reader.strip_flags()
    uv_sets = reader.i32()
    reader.i32()                                # stride
    reader.count()
    full_precision = bool(reader.i32())         # bUseFullPrecisionUVs
    reader.i32()                                # bUseHighPrecisionTangentBasis
    reader.bulk_array()
    reader.strip_flags()
    reader.i32()                                # colour stride
    had_colors = bool(reader.count())
    if had_colors:
        reader.bulk_array(4)
    for _ in range(5):                          # index buffers
        reader.i32()
        reader.bulk_array(1)
    return uv_sets, full_precision, had_colors


# --------------------------------------------------------------------------
# writing
# --------------------------------------------------------------------------

def _slot_for(name: str, number: int, slot_names: list[str], slots: int) -> int:
    """Which material slot a file's group belongs to.

    A group is matched to a slot by name first, because that is what makes a
    model exported from this app, edited, and imported back keep its material
    assignments even if the groups came back in a different order. Failing
    that a group named after a slot number uses it, and failing that groups
    fall on slots in the order they appear.

    A name shared by two slots - which happens in this game, where several
    meshes have two slots both called `Material #38` - identifies nothing, so
    those fall through to position rather than piling onto the first match.
    """
    key = name.strip().lower()
    if key:
        keys = [s.strip().lower() for s in slot_names]
        if keys.count(key) == 1:
            return keys.index(key)
        if key.isdigit() and int(key) < slots:
            return int(key)
    return min(number, max(slots - 1, 0))


def _sections(imported: meshimport.ImportedMesh, slots: int, slot_names: list[str],
              report: BuildReport) -> tuple[list[tuple[int, int, int]], np.ndarray]:
    """Map the file's groups onto the asset's material slots.

    Groups that cannot be placed and run past the last slot fold into it:
    adding a slot would mean adding a material reference to the package, which
    replacing geometry has no business doing.
    """
    order: list[np.ndarray] = []
    sections: list[tuple[int, int, int]] = []
    folded = 0
    first = 0
    for number, group in enumerate(imported.groups):
        slot = _slot_for(group.name, number, slot_names, slots)
        if slot != number and number >= slots:
            folded += 1
        triangles = imported.indices[group.first_triangle:
                                     group.first_triangle + group.triangle_count]
        if not len(triangles):
            continue
        order.append(triangles)
        sections.append((slot, first * 3, len(triangles)))
        first += len(triangles)
    if not sections:
        raise BuildError("the replacement has no triangles to draw")
    if folded:
        report.warnings.append(
            f"{folded} material group(s) folded into slot {max(slots - 1, 0)}: "
            f"the asset has {slots} slot(s)")
    return sections, np.concatenate(order)


def build_static_mesh(data: bytes, imported: meshimport.ImportedMesh
                      ) -> tuple[bytes, BuildReport]:
    """Rebuild a StaticMesh `.uasset` around imported geometry."""
    package = upackage.read_package(data)
    found = mesh.find_mesh_export(package)
    if found is None or found[1] != mesh.STATIC_MESH:
        raise BuildError("only StaticMesh assets can be replaced")
    export_index, _ = found
    blob = package.export_blobs[export_index]
    names = package.name_list()
    layout = _read_layout(blob, names)

    if imported.vertex_count > MAX_VERTICES or imported.triangle_count > MAX_TRIANGLES:
        raise BuildError(
            f"the replacement is too large: {imported.vertex_count:,} vertices, "
            f"{imported.triangle_count:,} triangles")

    report = BuildReport(vertices=imported.vertex_count,
                         triangles=imported.triangle_count,
                         uv_sets=layout.uv_sets)
    if layout.lod_count > 1:
        report.warnings.append(
            f"the original had {layout.lod_count} LODs; the replacement becomes "
            "a single LOD")

    slots, slot_names = _slots(package, layout)
    sections, indices = _sections(imported, slots, slot_names, report)
    report.sections = len(sections)

    positions = np.ascontiguousarray(imported.positions, dtype="<f4")
    normals = imported.normals.astype(np.float32)
    uvs = imported.uvs.astype(np.float32)
    tangents, sign = compute_tangents(positions, normals, uvs, indices)

    wide = imported.vertex_count > 0xFFFF
    body = bytearray()
    body += struct.pack("<i", 1)                        # one LOD
    body += _write_lod(imported, positions, normals, tangents, sign, uvs,
                       indices, sections, layout, wide, report)
    body += struct.pack("<i", 1) + b"\0\0"              # distance-field markers
    body += _bounds(positions)
    body += struct.pack("<i", layout.share_static_lighting)
    body += layout.screen_sizes
    body += struct.pack("<i", 1 if layout.speedtree_wind else 0)
    body += layout.speedtree_wind
    body += layout.material_tail

    new_blob = layout.prefix + bytes(body)
    new_blob = _patch_extended_bounds(new_blob, names, positions)
    package.set_export_blob(export_index, new_blob)
    return package.to_bytes(), report


def _slots(package: upackage.Package, layout: _Layout) -> tuple[int, list[str]]:
    """How many material slots the asset declares, and what they are called."""
    if len(layout.material_tail) < 4:
        return 1, []
    count = struct.unpack_from("<i", layout.material_tail, 0)[0]
    if not 0 < count <= 1 << 12:
        return 1, []
    names: list[str] = []
    for i in range(count):
        # Each entry is the object reference, the slot's FName, then the
        # UV channel data: 36 bytes in all.
        at = 4 + i * 36
        if at + 8 > len(layout.material_tail):
            break
        index = struct.unpack_from("<i", layout.material_tail, at + 4)[0]
        names.append(package.name_text(index))
    return count, names


def _write_lod(imported, positions, normals, tangents, sign, uvs, indices,
               sections, layout: _Layout, wide: bool,
               report: BuildReport) -> bytes:
    out = bytearray()
    out += b"\x01\x00"                                  # strip flags, as cooked

    out += struct.pack("<i", len(sections))
    for slot, first_index, triangle_count in sections:
        block = indices[first_index // 3: first_index // 3 + triangle_count]
        out += struct.pack("<7i", slot, first_index, triangle_count,
                           int(block.min()), int(block.max()), 1, 1)
    out += struct.pack("<f", 0.0)                       # MaxDeviation

    count = len(positions)
    payload = positions.reshape(-1, 3).tobytes()
    out += struct.pack("<ii", 12, count) + _bulk_array(payload, 12, count)

    # UVs go back at whatever precision the asset was cooked with, so a mesh
    # that shipped with 32-bit UVs does not quietly lose half a texel on the
    # way through.
    uv_sets = max(layout.uv_sets, 1)
    uv_width = 8 if layout.full_precision_uvs else 4
    stride = 8 + uv_width * uv_sets
    vertex = np.zeros((count, stride), dtype=np.uint8)
    vertex[:, 0:4] = pack_normals(tangents)
    vertex[:, 4:8] = pack_normals(normals, np.where(sign < 0, 0, 255).astype(np.uint8))
    packed = uvs.astype("<f4" if layout.full_precision_uvs else "<f2")
    packed = packed.view(np.uint8).reshape(count, uv_width)
    for channel in range(uv_sets):
        at = 8 + channel * uv_width
        vertex[:, at: at + uv_width] = packed
    out += b"\x01\x00"
    out += struct.pack("<iii", uv_sets, stride, count)
    out += struct.pack("<ii", 1 if layout.full_precision_uvs else 0, 0)
    out += _bulk_array(vertex.tobytes(), stride, count)

    out += b"\x01\x00"
    if imported.colors is not None:
        colors = np.ascontiguousarray(imported.colors, dtype=np.uint8)
        bgra = colors[:, [2, 1, 0, 3]]
        out += struct.pack("<ii", 4, count) + _bulk_array(bgra.tobytes(), 4, count)
    else:
        out += struct.pack("<ii", 0, 0)
        if layout.had_colors:
            report.warnings.append(
                "the original had vertex colours and the replacement does not")

    flat = indices.reshape(-1)
    reversed_winding = indices[:, ::-1].reshape(-1)
    out += _index_buffer(flat, wide)
    out += _index_buffer(reversed_winding, wide)
    out += _index_buffer(flat, wide)                    # depth only
    out += _index_buffer(reversed_winding, wide)        # reversed depth only
    out += _index_buffer(_adjacency(indices, wide), wide)
    return bytes(out)


def _bounds(positions: np.ndarray) -> bytes:
    low = positions.min(axis=0).astype(np.float64)
    high = positions.max(axis=0).astype(np.float64)
    origin = (low + high) / 2
    extent = (high - low) / 2
    radius = float(np.linalg.norm(positions.astype(np.float64) - origin, axis=1).max())
    return struct.pack("<7f", *origin, *extent, radius)


def _patch_extended_bounds(blob: bytes, names: list[str],
                           positions: np.ndarray) -> bytes:
    """Update the culling bounds the property list carries, where it has them.

    A cooked property list omits any member left at its default, so a mesh
    centred on the origin has no `Origin` to patch. Those are left alone rather
    than inserted: adding a property would resize the struct and change what
    the class inherits, which is the same rule the roster editor follows.
    """
    props = roster.walk_properties(blob, names, 0)
    if props is None:
        return blob
    bounds = next((p for p in props if p.name == "ExtendedBounds"), None)
    if bounds is None:
        return blob
    inner = roster.walk_properties(blob, names, bounds.value_at)
    if not inner:
        return blob

    low = positions.min(axis=0).astype(np.float64)
    high = positions.max(axis=0).astype(np.float64)
    origin = (low + high) / 2
    values = {
        "Origin": struct.pack("<3f", *origin),
        "BoxExtent": struct.pack("<3f", *((high - low) / 2)),
        "SphereRadius": struct.pack(
            "<f", float(np.linalg.norm(positions.astype(np.float64) - origin,
                                       axis=1).max())),
    }
    out = bytearray(blob)
    for member in inner:
        replacement = values.get(member.name)
        if replacement is not None and member.size == len(replacement):
            out[member.value_at:member.value_at + member.size] = replacement
    return bytes(out)
