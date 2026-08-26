"""Cooked UE 4.14 StaticMesh and SkeletalMesh geometry.

Both classes serialise their render data straight into the `.uasset` export
blob, after the usual tagged property list. The two chains share a lot of
shape, so this module reads them into one `MeshAsset` that the viewer and the
exporters can both work from.

Layout of a cooked export blob, whatever the class:

    [tagged properties][FName "None"][int32 bHasObjectGuid (+16 if set)]
    [class-specific binary]

That `bHasObjectGuid` int32 is the detail that trips people up: it sits
between the property terminator and the render data, is zero for every mesh in
this title, and skipping it shifts the whole parse by four bytes.

StaticMesh:

    FStripDataFlags(2) int32 bCooked  BodySetup  NavCollision
    FGuid LightingGuid  TArray<Socket>
    int32 NumLODs
      per LOD: FStripDataFlags(2) TArray<FStaticMeshSection (7 x int32)>
               float MaxDeviation
               FPositionVertexBuffer  FStaticMeshVertexBuffer
               FColorVertexBuffer     index buffers
    FBoxSphereBounds  int32 bLODsShareStaticLighting
    float ScreenSize[8]  int32 bHasSpeedTreeWind (+1460 if set)
    material table

SkeletalMesh:

    FStripDataFlags(2) FBoxSphereBounds(7 floats) TArray<FSkeletalMaterial>
    FReferenceSkeleton (bone info, ref pose, name->index map)
    int32 NumLODs
      per LOD: FStripDataFlags(2) TArray<FSkelMeshSection>
               FMultiSizeIndexContainer  TArray<uint16> ActiveBoneIndices
               int32 Size  int32 NumVertices  TArray<uint16> RequiredBones
               TArray<int32> MeshToImportVertexMap  int32 MaxImportVertex
               int32 NumTexCoords  FSkeletalMeshVertexBuffer

Three details worth recording, all found the hard way:

- A cooked `FSkelMeshSection` drops its `SoftVertices` array entirely - the GPU
  skin buffer holds them - and carries a one-byte deprecated cloth flag that
  ships as `0xCD`, uninitialised-memory fill that made it into the retail data.
  Reading it as anything but one opaque byte desynchronises every section
  after it.
- `bHasSpeedTreeWind` is the trap on the StaticMesh side. It reads as zero for
  all but the three trees in this title, which is exactly why a field list that
  loses it still parses 584 meshes: the bytes happen to add up. The three that
  set it carry a fixed 1460-byte `FSpeedTreeWind` before the material table,
  and anything that rewrites the export has to carry those bytes across.
- Vertex layouts are derived from the *stride the asset records*, never from
  the field list. A mesh cooked with padding after its UV sets parses fine that
  way and not otherwise.
- Skin bone indices are per-section, indices into that section's own bone map.
  They have to be resolved through it before the whole LOD shares one bone
  numbering.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

from . import roster, upackage

STATIC_MESH = "StaticMesh"
SKELETAL_MESH = "SkeletalMesh"
MESH_CLASSES = (STATIC_MESH, SKELETAL_MESH)

# FSpeedTreeWind is a fixed block of parameters with no arrays in it, so a
# StaticMesh that carries one always spends exactly this many bytes on it.
SPEEDTREE_WIND_BYTES = 1460

# FApexClothPhysToRenderVertData: three FVector4 barycentric sets, four int16
# simulation vertex indices, and two int32 of padding.
CLOTH_VERT_DATA_BYTES = 64


class MeshError(ValueError):
    """The export does not parse as a mesh we understand."""


# --------------------------------------------------------------------------
# data model
# --------------------------------------------------------------------------

@dataclass
class Section:
    """One draw call: a run of triangles sharing a material slot.

    A cloth-simulated surface ships twice: once as the section the simulation
    drives (`cloth` set) and once as an unsimulated twin that the engine turns
    off (`disabled` set). Drawing or exporting both puts two coincident copies
    of the same jersey in the scene, so the twin is skipped by default.
    """
    material_index: int
    first_index: int
    num_triangles: int
    min_vertex: int = 0
    max_vertex: int = 0
    disabled: bool = False      # the engine never draws this one
    cloth: bool = False         # this one is driven by APEX cloth simulation

    @property
    def first_triangle(self) -> int:
        return self.first_index // 3


@dataclass
class Bone:
    name: str
    parent: int
    translation: tuple[float, float, float]
    rotation: tuple[float, float, float, float]     # x, y, z, w
    scale: tuple[float, float, float]


@dataclass
class MaterialSlot:
    slot_name: str
    asset: str          # package path of the material, "" when unresolved
    name: str           # leaf name of that package


@dataclass
class LOD:
    """One level of detail. The arrays are parallel, one row per vertex."""
    positions: np.ndarray                   # (V, 3) float32, Unreal centimetres
    normals: np.ndarray                     # (V, 3) float32
    tangents: np.ndarray                    # (V, 3) float32
    uvs: list[np.ndarray]                   # each (V, 2) float32
    indices: np.ndarray                     # (T, 3) uint32
    sections: list[Section]
    colors: np.ndarray | None = None        # (V, 4) uint8, RGBA
    bone_indices: np.ndarray | None = None  # (V, I) uint16, skeletal only
    bone_weights: np.ndarray | None = None  # (V, I) float32, skeletal only

    @property
    def vertex_count(self) -> int:
        return int(self.positions.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.indices.shape[0])

    @property
    def uv_count(self) -> int:
        return len(self.uvs)

    @property
    def drawn_sections(self) -> list["Section"]:
        """The sections the engine draws, without the cloth twins.

        A cloth surface is stored twice, and the copy the simulation does not
        drive is flagged off. If every section is flagged off - which nothing
        in this title does, but a mesh we have not seen might - the whole list
        is handed back rather than nothing at all.
        """
        kept = [s for s in self.sections if not s.disabled]
        return kept or self.sections

    @property
    def drawn_indices(self) -> np.ndarray:
        """`indices` with the cloth twins' triangles left out."""
        kept = self.drawn_sections
        if len(kept) == len(self.sections):
            return self.indices
        runs = [self.indices[s.first_triangle:s.first_triangle + s.num_triangles]
                for s in kept]
        runs = [r for r in runs if r.size]
        if not runs:
            return self.indices
        return np.concatenate(runs)


@dataclass
class MeshAsset:
    kind: str                               # STATIC_MESH or SKELETAL_MESH
    asset: str                              # package path inside the pak
    name: str                               # leaf name of the mesh export
    lods: list[LOD]
    materials: list[MaterialSlot] = field(default_factory=list)
    bones: list[Bone] = field(default_factory=list)
    bounds_origin: tuple[float, float, float] = (0.0, 0.0, 0.0)
    bounds_extent: tuple[float, float, float] = (0.0, 0.0, 0.0)

    @property
    def lod(self) -> LOD:
        return self.lods[0]

    @property
    def vertex_count(self) -> int:
        return self.lods[0].vertex_count if self.lods else 0

    @property
    def triangle_count(self) -> int:
        return self.lods[0].triangle_count if self.lods else 0


# --------------------------------------------------------------------------
# reader
# --------------------------------------------------------------------------

class _Reader:
    __slots__ = ("d", "p")

    def __init__(self, data: bytes, pos: int = 0):
        self.d = data
        self.p = pos

    def need(self, n: int) -> None:
        if n < 0 or self.p + n > len(self.d):
            raise MeshError(f"ran past the end of the export at {self.p}")

    def u8(self) -> int:
        self.need(1)
        v = self.d[self.p]
        self.p += 1
        return v

    def i16(self) -> int:
        self.need(2)
        v = struct.unpack_from("<h", self.d, self.p)[0]
        self.p += 2
        return v

    def u16(self) -> int:
        self.need(2)
        v = struct.unpack_from("<H", self.d, self.p)[0]
        self.p += 2
        return v

    def i32(self) -> int:
        self.need(4)
        v = struct.unpack_from("<i", self.d, self.p)[0]
        self.p += 4
        return v

    def u32(self) -> int:
        self.need(4)
        v = struct.unpack_from("<I", self.d, self.p)[0]
        self.p += 4
        return v

    def f32(self) -> float:
        self.need(4)
        v = struct.unpack_from("<f", self.d, self.p)[0]
        self.p += 4
        return v

    def vec3(self) -> tuple[float, float, float]:
        self.need(12)
        v = struct.unpack_from("<3f", self.d, self.p)
        self.p += 12
        return v

    def quat(self) -> tuple[float, float, float, float]:
        self.need(16)
        v = struct.unpack_from("<4f", self.d, self.p)
        self.p += 16
        return v

    def raw(self, n: int) -> bytes:
        self.need(n)
        v = self.d[self.p:self.p + n]
        self.p += n
        return v

    def strip_flags(self) -> tuple[int, int]:
        return self.u8(), self.u8()

    def fname(self, names: list[str]) -> str:
        index = self.i32()
        self.i32()                          # instance number, unused here
        if not 0 <= index < len(names):
            raise MeshError(f"name index {index} out of range")
        return names[index]

    def count(self, limit: int = 1 << 26) -> int:
        n = self.i32()
        if not 0 <= n <= limit:
            raise MeshError(f"implausible array count {n} at {self.p - 4}")
        return n

    def bulk_array(self, expect_element: int | None = None) -> tuple[bytes, int, int]:
        """A TArray written with BulkSerialize: element size, count, payload."""
        element = self.i32()
        n = self.count()
        if not 0 < element <= 4096:
            raise MeshError(f"implausible element size {element}")
        if expect_element is not None and element != expect_element:
            raise MeshError(f"element size {element} where {expect_element} was expected")
        return self.raw(element * n), element, n

    def u16_array(self) -> np.ndarray:
        n = self.count()
        return np.frombuffer(self.raw(n * 2), dtype="<u2").copy()

    def i32_array(self) -> np.ndarray:
        n = self.count()
        return np.frombuffer(self.raw(n * 4), dtype="<i4").copy()


def _skip_object_guid(r: _Reader) -> None:
    if r.i32():
        r.raw(16)


def _properties_end(blob: bytes, names: list[str]) -> int:
    """Offset just past the tagged property list's `None` terminator."""
    props = roster.walk_properties(blob, names, 0)
    if props is None:
        raise MeshError("the export's property list did not parse")
    if not props:
        return 8
    last = props[-1]
    return last.value_at + last.size + 8


# --------------------------------------------------------------------------
# shared vertex decoding
# --------------------------------------------------------------------------

def _normalise(v: np.ndarray) -> np.ndarray:
    length = np.linalg.norm(v, axis=1, keepdims=True)
    np.maximum(length, 1e-8, out=length)
    return (v / length).astype(np.float32)


def _unpack_normals(raw: bytes, stride: int, offset: int, count: int,
                    high_precision: bool) -> tuple[np.ndarray, np.ndarray]:
    """Decode the packed TangentX / TangentZ pair into unit vectors."""
    block = np.frombuffer(raw, dtype=np.uint8).reshape(count, stride)
    if high_precision:
        words = block[:, offset:offset + 16].copy().view("<u2").reshape(count, 8)
        tangent = (words[:, 0:3].astype(np.float32) / 32767.5) - 1.0
        normal = (words[:, 4:7].astype(np.float32) / 32767.5) - 1.0
    else:
        packed = block[:, offset:offset + 8].astype(np.float32)
        tangent = packed[:, 0:3] / 127.5 - 1.0
        normal = packed[:, 4:7] / 127.5 - 1.0
    return _normalise(tangent), _normalise(normal)


def _unpack_uvs(raw: bytes, stride: int, offset: int, count: int,
                num_uvs: int, full_precision: bool) -> list[np.ndarray]:
    block = np.frombuffer(raw, dtype=np.uint8).reshape(count, stride)
    width = 8 if full_precision else 4
    dtype = "<f4" if full_precision else "<f2"
    out = []
    for i in range(max(num_uvs, 0)):
        at = offset + i * width
        if at + width > stride:
            break
        chunk = block[:, at:at + width].copy().view(dtype).reshape(count, 2)
        out.append(chunk.astype(np.float32))
    return out


def _triangles(index_bytes: bytes, wide: bool, vertex_count: int) -> np.ndarray:
    dtype = "<u4" if wide else "<u2"
    flat = np.frombuffer(index_bytes, dtype=dtype).astype(np.uint32)
    usable = (flat.size // 3) * 3
    tris = flat[:usable].reshape(-1, 3)
    if tris.size and int(tris.max()) >= vertex_count:
        raise MeshError("an index points past the end of the vertex buffer")
    return tris


# --------------------------------------------------------------------------
# static mesh
# --------------------------------------------------------------------------

def _read_static_lod(r: _Reader) -> LOD:
    r.strip_flags()

    sections = []
    for _ in range(r.count(1 << 16)):
        material, first, tris, lo, hi = (r.i32(), r.i32(), r.i32(), r.i32(), r.i32())
        r.i32()                                 # bEnableCollision
        r.i32()                                 # bCastShadow
        sections.append(Section(material, first, tris, lo, hi))
    r.f32()                                     # MaxDeviation

    # FPositionVertexBuffer
    r.i32()                                     # stride, mirrored by the array
    declared = r.count()
    pos_raw, _, pos_count = r.bulk_array(12)
    if pos_count != declared:
        raise MeshError("position buffer disagrees with its own vertex count")
    positions = np.frombuffer(pos_raw, dtype="<f4").reshape(pos_count, 3).copy()

    # FStaticMeshVertexBuffer: tangents and UV sets in one interleaved struct.
    r.strip_flags()
    num_uvs = r.i32()
    stride = r.i32()
    r.count()                                   # vertex count, mirrored again
    full_precision_uvs = bool(r.i32())
    high_precision_tangents = bool(r.i32())
    vraw, vstride, vcount = r.bulk_array(stride if stride > 0 else None)
    if vcount != pos_count:
        raise MeshError("tangent buffer disagrees with the position buffer")
    tangents, normals = _unpack_normals(vraw, vstride, 0, vcount,
                                        high_precision_tangents)
    uvs = _unpack_uvs(vraw, vstride, 16 if high_precision_tangents else 8,
                      vcount, num_uvs, full_precision_uvs)

    # FColorVertexBuffer - carries no payload at all when the mesh is uncoloured.
    r.strip_flags()
    r.i32()                                     # stride
    colors = None
    if r.count():
        craw, _, ccount = r.bulk_array(4)
        bgra = np.frombuffer(craw, dtype=np.uint8).reshape(ccount, 4)
        colors = bgra[:, [2, 1, 0, 3]].copy()

    wide = bool(r.i32())
    index_bytes, _, _ = r.bulk_array(1)
    indices = _triangles(index_bytes, wide, pos_count)

    # Reversed, depth-only, reversed-depth-only and adjacency index buffers.
    # All four are derived from the geometry above, so they are stepped over
    # rather than kept - but they have to be stepped over exactly, because the
    # material table sits behind them.
    for _ in range(4):
        r.i32()                                 # b32Bit
        r.bulk_array(1)

    return LOD(positions=positions, normals=normals, tangents=tangents, uvs=uvs,
               indices=indices, sections=sections, colors=colors)


def _read_static_mesh(r: _Reader, names: list[str]
                      ) -> tuple[list[LOD], list[int], tuple, tuple]:
    r.strip_flags()
    if not r.i32():
        raise MeshError("this StaticMesh was not cooked with render data")
    r.i32()                                     # BodySetup
    r.i32()                                     # NavCollision
    r.raw(16)                                   # LightingGuid
    for _ in range(r.count(1 << 12)):
        r.i32()                                 # socket object references

    lods = [_read_static_lod(r) for _ in range(r.count(64))]

    # Inlined distance-field data: one four-byte marker per LOD, then two
    # bytes. Every mesh in this title ships without the volume data itself.
    r.raw(4 * len(lods) + 2)

    origin = r.vec3()
    extent = r.vec3()
    r.f32()                                     # sphere radius
    r.i32()                                     # bLODsShareStaticLighting
    r.raw(4 * 8)                                # ScreenSize per LOD slot
    if r.i32():                                 # bHasSpeedTreeWind
        r.raw(SPEEDTREE_WIND_BYTES)

    # The material table is the last thing in the export, and is the only
    # place a cooked StaticMesh records which material each slot uses: the
    # StaticMaterials property drops the reference during cooking.
    materials = []
    for _ in range(r.count(1 << 12)):
        ref = r.i32()
        materials.append((ref, r.fname(names)))
        r.i32()                                 # bInitialized
        r.i32()                                 # bOverrideDensities
        for _ in range(4):
            r.f32()                             # LocalUVDensities
    return lods, materials, origin, extent


# --------------------------------------------------------------------------
# skeletal mesh
# --------------------------------------------------------------------------

def _skin_layout(stride: int, num_uvs: int, full_precision_uvs: bool,
                 extra_influences: bool) -> tuple[int, int]:
    """Work out the skin vertex layout from the stride the asset recorded.

    A GPU skin vertex is tangents, then bone indices and weights, then the
    position, then the UV sets. Every part but the influence count is pinned by
    the flags, so the count that makes the parts add up to the recorded stride
    is the one the mesh was cooked with. Preferring the flagged combination
    keeps the answer stable when two layouts happen to total the same.
    """
    uv_width = 8 if full_precision_uvs else 4
    flagged = 8 if extra_influences else 4
    for tangent_width in (8, 16):
        for influences in (flagged, 4, 8):
            if tangent_width + influences * 2 + 12 + num_uvs * uv_width == stride:
                return tangent_width, influences
    raise MeshError(f"no skin vertex layout fits a stride of {stride} "
                    f"with {num_uvs} UV set(s)")


def _read_skeletal_lod(r: _Reader, num_bones: int) -> LOD:
    r.strip_flags()

    sections: list[Section] = []
    bone_maps: list[np.ndarray] = []
    section_vertices: list[int] = []
    for _ in range(r.count(1 << 16)):
        r.strip_flags()
        material = r.u16()
        first_index = r.u32()
        num_triangles = r.u32()
        r.u8()                                  # TriangleSorting
        disabled = bool(r.i32())
        r.i16()                                 # CorrespondClothSectionIndex
        r.u8()                                  # deprecated cloth flag, ships as 0xCD
        r.i32()                                 # bRecomputeTangent
        r.i32()                                 # bCastShadow
        base_vertex = r.u32()
        bone_map = r.u16_array()
        num_vertices = r.count()
        r.i32()                                 # MaxBoneInfluences
        cloth_vertices = r.count()
        r.raw(cloth_vertices * CLOTH_VERT_DATA_BYTES)   # ClothMappingData
        r.raw(r.count() * 12)                   # PhysicalMeshVertices
        r.raw(r.count() * 12)                   # PhysicalMeshNormals
        r.i16()                                 # CorrespondClothAssetIndex
        r.i16()                                 # ClothAssetSubmeshIndex
        sections.append(Section(material, first_index, num_triangles,
                                base_vertex,
                                base_vertex + max(num_vertices - 1, 0),
                                disabled=disabled, cloth=cloth_vertices > 0))
        bone_maps.append(bone_map)
        section_vertices.append(num_vertices)

    wide = r.u8() == 4
    index_bytes, _, _ = r.bulk_array(4 if wide else 2)

    r.u16_array()                               # ActiveBoneIndices
    r.i32()                                     # Size
    total_vertices = r.count()
    r.u16_array()                               # RequiredBones
    r.i32_array()                               # MeshToImportVertexMap
    r.i32()                                     # MaxImportVertex
    r.i32()                                     # NumTexCoords, restated below

    # FSkeletalMeshVertexBuffer (VertexBufferGPUSkin)
    r.strip_flags()
    num_uvs = r.i32()
    full_precision_uvs = bool(r.i32())
    extra_influences = bool(r.i32())
    r.vec3()                                    # MeshExtension, deprecated
    r.vec3()                                    # MeshOrigin, deprecated
    vraw, stride, count = r.bulk_array()
    if count != total_vertices:
        raise MeshError("skin buffer disagrees with the LOD vertex count")

    tangent_width, influences = _skin_layout(stride, num_uvs, full_precision_uvs,
                                             extra_influences)
    weights_at = tangent_width                  # after TangentX / TangentZ
    position_at = weights_at + influences * 2
    uv_at = position_at + 12

    block = np.frombuffer(vraw, dtype=np.uint8).reshape(count, stride)
    positions = block[:, position_at:position_at + 12].copy().view("<f4")
    positions = positions.reshape(count, 3)
    uvs = _unpack_uvs(vraw, stride, uv_at, count, num_uvs, full_precision_uvs)

    tangents, normals = _unpack_normals(vraw, stride, 0, count,
                                        tangent_width == 16)
    local_bones = block[:, weights_at:weights_at + influences].astype(np.uint16)
    weights = block[:, weights_at + influences:weights_at + influences * 2]
    weights = weights.astype(np.float32) / 255.0

    # Bone indices are section-local, into that section's bone map. Resolve
    # them so the whole LOD shares the skeleton's own numbering.
    bone_indices = np.zeros_like(local_bones)
    for section, bone_map, n in zip(sections, bone_maps, section_vertices):
        lo = section.min_vertex
        hi = min(lo + n, count)
        if hi <= lo or bone_map.size == 0:
            continue
        clipped = np.clip(local_bones[lo:hi], 0, bone_map.size - 1)
        bone_indices[lo:hi] = bone_map[clipped]
    np.clip(bone_indices, 0, max(num_bones - 1, 0), out=bone_indices)

    indices = _triangles(index_bytes, wide, count)
    return LOD(positions=positions.copy(), normals=normals, tangents=tangents,
               uvs=uvs, indices=indices, sections=sections,
               bone_indices=bone_indices, bone_weights=weights)


def _read_skeletal_mesh(r: _Reader, pkg: upackage.Package
                        ) -> tuple[list[LOD], list[Bone], list[int], tuple, tuple]:
    names = pkg.name_list()
    r.strip_flags()
    origin = r.vec3()
    extent = r.vec3()
    r.f32()                                     # sphere radius

    material_refs = []
    for _ in range(r.count(1 << 12)):
        ref = r.i32()
        material_refs.append((ref, r.fname(names)))
        r.i32()                                 # bInitialized
        r.i32()                                 # bOverrideDensities
        for _ in range(4):
            r.f32()                             # LocalUVDensities

    bone_info = []
    for _ in range(r.count(1 << 16)):
        bone_info.append((r.fname(names), r.i32()))
    if r.count(1 << 16) != len(bone_info):
        raise MeshError("reference pose does not match the bone list")
    bones = []
    for name, parent in bone_info:
        rotation = r.quat()
        translation = r.vec3()
        scale = r.vec3()
        bones.append(Bone(name, parent, translation, rotation, scale))
    for _ in range(r.count(1 << 16)):           # NameToIndexMap
        r.fname(names)
        r.i32()

    lods = [_read_skeletal_lod(r, len(bones)) for _ in range(r.count(64))]
    return lods, bones, material_refs, origin, extent


# --------------------------------------------------------------------------
# entry points
# --------------------------------------------------------------------------

def export_class(pkg: upackage.Package, export) -> str:
    if export.class_index >= 0:
        return ""
    imported = pkg.import_at(export.class_index)
    return pkg.name_text(imported.object_name[0]) if imported else ""


def find_mesh_export(pkg: upackage.Package) -> tuple[int, str] | None:
    """Index and class of the first mesh export, or None."""
    for i, export in enumerate(pkg.exports):
        kind = export_class(pkg, export)
        if kind in MESH_CLASSES:
            return i, kind
    return None


def import_path(pkg: upackage.Package, package_index: int) -> tuple[str, str]:
    """Resolve an object reference to (package path, leaf name)."""
    entry = pkg.import_at(package_index)
    if entry is None:
        return "", ""
    name = pkg.name_text(entry.object_name[0])
    outer = pkg.import_at(entry.outer_index)
    path = pkg.name_text(outer.object_name[0]) if outer else ""
    return path, name


def parse_mesh(data: bytes, asset: str = "") -> MeshAsset:
    """Parse a `.uasset` holding a cooked StaticMesh or SkeletalMesh."""
    pkg = upackage.read_package(data)
    found = find_mesh_export(pkg)
    if found is None:
        raise MeshError("no StaticMesh or SkeletalMesh export in this package")
    index, kind = found
    blob = pkg.export_blobs[index]
    names = pkg.name_list()

    r = _Reader(blob, _properties_end(blob, names))
    _skip_object_guid(r)

    bones: list[Bone] = []
    if kind == STATIC_MESH:
        lods, material_refs, origin, extent = _read_static_mesh(r, names)
    else:
        lods, bones, material_refs, origin, extent = _read_skeletal_mesh(r, pkg)

    materials = []
    for slot, (ref, slot_name) in enumerate(material_refs):
        path, leaf = import_path(pkg, ref)
        materials.append(MaterialSlot(slot_name or f"Slot {slot}", path, leaf))

    return MeshAsset(kind=kind, asset=asset,
                     name=pkg.name_text(pkg.exports[index].object_name[0]),
                     lods=lods, materials=materials, bones=bones,
                     bounds_origin=origin, bounds_extent=extent)
