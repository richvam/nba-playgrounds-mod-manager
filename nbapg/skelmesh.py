"""Read and write the render data of a cooked UE 4.14 SkeletalMesh export.

`mesh` reads skeletal geometry for viewing; this module keeps every field so
the export can be written back. `read_skeletal(blob, names)` followed by
`write_skeletal(...)` reproduces the blob byte for byte (checked on every
shipped head), which is the precondition for writing new geometry into one.

Layout after the tagged properties and the `bHasObjectGuid` int32:

    FStripDataFlags(2)  FBoxSphereBounds(7 x f32)
    TArray<FSkeletalMaterial>      (i32 ref, FName slot, i32, i32, 4 x f32)
    FReferenceSkeleton             (kept as raw bytes)
    int32 NumLODs, per LOD FStaticLODModel:
        FStripDataFlags(2)
        TArray<FSkelMeshSection>   (see Section below)
        FMultiSizeIndexContainer   u8 DataTypeSize, bulk array
        TArray<u16> ActiveBoneIndices
        int32 Size                 (as cooked: equals NumVertices)
        int32 NumVertices
        TArray<u16> RequiredBones
        TArray<i32> MeshToImportVertexMap  int32 MaxImportVertex
        int32 NumTexCoords
        FSkeletalMeshVertexBuffer  strip(2) i32 NumTexCoords, i32 bFullPrecisionUVs,
                                   i32 bExtraBoneInfluences, vec3 MeshExtension,
                                   vec3 MeshOrigin, bulk array of GPU skin vertices
        [FColorVertexBuffer]       only when the mesh has vertex colours:
                                   strip(2) i32 Stride, i32 NumVertices, Stride*N bytes
        FMultiSizeIndexContainer   adjacency (12 indices per triangle)
    tail                           (kept as raw bytes)

GPU skin vertex (4 influences, packed tangents, half UVs):
    u8x4 TangentX, u8x4 TangentZ (w = binormal sign), u8x4 bone index into the
    section's BoneMap, u8x4 weight (sum 255), f32x3 position, f16x2 per UV set.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np

from . import mesh, upackage


class SkelError(ValueError):
    pass


@dataclass
class SkelSection:
    strip: bytes
    material_index: int
    base_index: int
    num_triangles: int
    triangle_sorting: int
    disabled: int
    cloth_section: int
    cloth_flag: int
    recompute_tangent: int
    cast_shadow: int
    base_vertex: int
    bone_map: np.ndarray            # u16
    num_vertices: int
    max_influences: int
    cloth_raw: bytes                # ClothMappingData .. ClothAssetSubmeshIndex

    def to_bytes(self) -> bytes:
        return b"".join((
            self.strip,
            struct.pack("<H", self.material_index),
            struct.pack("<I", self.base_index),
            struct.pack("<I", self.num_triangles),
            struct.pack("<B", self.triangle_sorting),
            struct.pack("<i", self.disabled),
            struct.pack("<h", self.cloth_section),
            struct.pack("<B", self.cloth_flag),
            struct.pack("<i", self.recompute_tangent),
            struct.pack("<i", self.cast_shadow),
            struct.pack("<I", self.base_vertex),
            struct.pack("<i", len(self.bone_map)), self.bone_map.astype("<u2").tobytes(),
            struct.pack("<i", self.num_vertices),
            struct.pack("<i", self.max_influences),
            self.cloth_raw,
        ))


@dataclass
class SkelLOD:
    strip: bytes
    sections: list[SkelSection]
    index_size: int                 # 2 or 4
    indices: np.ndarray             # flat
    active_bones: np.ndarray        # u16
    size: int
    num_vertices: int
    required_bones: np.ndarray      # u16
    import_map: np.ndarray          # i32
    max_import_vertex: int
    num_tex_coords: int
    vb_strip: bytes
    vb_num_uvs: int
    vb_full_uvs: int
    vb_extra_influences: int
    vb_extension: bytes             # 12
    vb_origin: bytes                # 12
    stride: int
    vertices: np.ndarray            # (N, stride) u8
    colors: tuple | None            # (strip bytes, stride, raw) or None
    adj_size: int
    adjacency: np.ndarray           # flat

    def to_bytes(self) -> bytes:
        out = [self.strip, struct.pack("<i", len(self.sections))]
        out += [s.to_bytes() for s in self.sections]
        out.append(_index_container(self.index_size, self.indices))
        out.append(_u16s(self.active_bones))
        out.append(struct.pack("<ii", self.size, self.num_vertices))
        out.append(_u16s(self.required_bones))
        out.append(struct.pack("<i", len(self.import_map)) + self.import_map.astype("<i4").tobytes())
        out.append(struct.pack("<ii", self.max_import_vertex, self.num_tex_coords))
        out.append(self.vb_strip)
        out.append(struct.pack("<iii", self.vb_num_uvs, self.vb_full_uvs, self.vb_extra_influences))
        out.append(self.vb_extension + self.vb_origin)
        out.append(struct.pack("<ii", self.stride, len(self.vertices)))
        out.append(np.ascontiguousarray(self.vertices, np.uint8).tobytes())
        if self.colors is not None:
            strip, stride, raw = self.colors
            out.append(strip + struct.pack("<ii", stride, len(raw) // max(stride, 1)) + raw)
        out.append(_index_container(self.adj_size, self.adjacency))
        return b"".join(out)

    # ---- decoded views of the GPU skin vertex ---------------------------
    @property
    def layout(self) -> tuple[int, int]:
        return mesh._skin_layout(self.stride, self.vb_num_uvs, bool(self.vb_full_uvs),
                                 bool(self.vb_extra_influences))


@dataclass
class SkelMesh:
    head: bytes                     # properties + guid flag, untouched
    strip: bytes
    bounds: tuple                   # 7 floats
    materials_raw: bytes
    refskel_raw: bytes
    bone_names: list[str]
    bone_parents: list[int]
    lods: list[SkelLOD]
    tail: bytes
    bounds_at: int = 0              # offset of the bounds in the blob

    def to_bytes(self) -> bytes:
        out = [self.head, self.strip, struct.pack("<7f", *self.bounds),
               self.materials_raw, self.refskel_raw, struct.pack("<i", len(self.lods))]
        out += [l.to_bytes() for l in self.lods]
        out.append(self.tail)
        return b"".join(out)


def _u16s(a: np.ndarray) -> bytes:
    return struct.pack("<i", len(a)) + np.asarray(a).astype("<u2").tobytes()


def _index_container(size: int, flat: np.ndarray) -> bytes:
    dtype = "<u4" if size == 4 else "<u2"
    return struct.pack("<Bii", size, size, len(flat)) + np.asarray(flat).astype(dtype).tobytes()


def _read_index_container(r) -> tuple[int, np.ndarray]:
    size = r.u8()
    if size not in (2, 4):
        raise SkelError(f"index size {size}")
    raw, element, n = r.bulk_array(size)
    return size, np.frombuffer(raw, "<u4" if size == 4 else "<u2").astype(np.uint32)


def _read_lod(r, vertex_colours: bool | None) -> SkelLOD:
    strip = r.raw(2)
    sections = []
    for _ in range(r.count(1 << 16)):
        s_strip = r.raw(2)
        material = r.u16()
        base_index = r.u32()
        tris = r.u32()
        sorting = r.u8()
        disabled = r.i32()
        cloth_section = r.i16()
        cloth_flag = r.u8()
        recompute = r.i32()
        shadow = r.i32()
        base_vertex = r.u32()
        bone_map = r.u16_array()
        nverts = r.i32()
        maxinf = r.i32()
        start = r.p
        cloth = r.count()
        r.raw(cloth * mesh.CLOTH_VERT_DATA_BYTES)
        r.raw(r.count() * 12)
        r.raw(r.count() * 12)
        r.i16()
        r.i16()
        sections.append(SkelSection(s_strip, material, base_index, tris, sorting, disabled,
                                    cloth_section, cloth_flag, recompute, shadow,
                                    base_vertex, bone_map, nverts, maxinf,
                                    r.d[start:r.p]))
    index_size, indices = _read_index_container(r)
    active = r.u16_array()
    size = r.i32()
    nverts = r.i32()
    required = r.u16_array()
    import_map = r.i32_array()
    max_import = r.i32()
    num_tex = r.i32()
    vb_strip = r.raw(2)
    vb_uvs = r.i32()
    vb_full = r.i32()
    vb_extra = r.i32()
    ext = r.raw(12)
    org = r.raw(12)
    raw, stride, count = r.bulk_array()
    vertices = np.frombuffer(raw, np.uint8).reshape(count, stride).copy()

    colors = None
    save = r.p
    if vertex_colours is not False:
        c_strip = r.d[r.p:r.p + 2]
        c_stride, c_n = struct.unpack_from("<ii", r.d, r.p + 2)
        if c_stride == 4 and c_n == count:
            r.raw(10)
            colors = (c_strip, c_stride, r.raw(c_stride * c_n))
        elif vertex_colours:
            raise SkelError("expected a colour buffer")
    if colors is None:
        r.p = save
    adj_size, adjacency = _read_index_container(r)
    return SkelLOD(strip, sections, index_size, indices, active, size, nverts, required,
                   import_map, max_import, num_tex, vb_strip, vb_uvs, vb_full, vb_extra,
                   ext, org, stride, vertices, colors, adj_size, adjacency)


def read_skeletal(blob: bytes, names: list[str]) -> SkelMesh:
    r = mesh._Reader(blob, mesh._properties_end(blob, names))
    mesh._skip_object_guid(r)
    head = blob[:r.p]
    strip = r.raw(2)
    bounds_at = r.p
    bounds = struct.unpack("<7f", r.raw(28))
    m0 = r.p
    for _ in range(r.count(1 << 12)):
        r.raw(4 + 8 + 4 + 4 + 16)
    materials_raw = blob[m0:r.p]
    k0 = r.p
    bone_info = []
    for _ in range(r.count(1 << 16)):
        bone_info.append((r.fname(names), r.i32()))
    if r.count(1 << 16) != len(bone_info):
        raise SkelError("reference pose does not match the bone list")
    r.raw(len(bone_info) * 40)
    for _ in range(r.count(1 << 16)):
        r.raw(12)
    refskel_raw = blob[k0:r.p]
    lods = [_read_lod(r, None) for _ in range(r.count(64))]
    return SkelMesh(head, strip, bounds, materials_raw, refskel_raw,
                    [n for n, _ in bone_info], [p for _, p in bone_info],
                    lods, blob[r.p:], bounds_at)


def read_package_mesh(data: bytes) -> tuple[upackage.Package, int, SkelMesh]:
    pkg = upackage.read_package(data)
    found = mesh.find_mesh_export(pkg)
    if found is None or found[1] != mesh.SKELETAL_MESH:
        raise SkelError("no SkeletalMesh export")
    index = found[0]
    return pkg, index, read_skeletal(pkg.export_blobs[index], pkg.name_list())


# --------------------------------------------------------------------------
# writing new geometry
# --------------------------------------------------------------------------

@dataclass
class NewSection:
    material_index: int
    indices: np.ndarray             # (T, 3) into the section's own vertex range
    positions: np.ndarray           # (V, 3) f32
    normals: np.ndarray             # (V, 3)
    tangents: np.ndarray            # (V, 3)
    tangent_sign: np.ndarray        # (V,) +1/-1
    uvs: np.ndarray                 # (V, 2)
    bones: np.ndarray               # (V, 4) skeleton bone indices
    weights: np.ndarray             # (V, 4) u8, rows sum to 255


def _pack_unit(v: np.ndarray, w) -> np.ndarray:
    v = np.asarray(v, np.float64)
    norm = np.linalg.norm(v, axis=1, keepdims=True)
    # Vectors already unit within packing precision (e.g. decoded from a
    # donor) are not renormalised, so they pack back to the same bytes.
    v = np.where(np.abs(norm - 1) < 0.02, v, v / np.maximum(norm, 1e-8))
    q = np.clip(np.round((v + 1.0) * 127.5), 0, 255).astype(np.uint8)
    w = np.broadcast_to(np.asarray(w, np.uint8), (len(v),))
    return np.concatenate([q, w[:, None]], axis=1)


def replace_lod0(skel: SkelMesh, sections: list[NewSection]) -> SkelMesh:
    """New LOD0 geometry, one entry per donor section kept; other LODs dropped.

    Keeps the donor's material slots and every per-section flag; rebuilds bone
    maps, vertex/index/adjacency buffers, active/required bones and bounds.
    """
    from . import meshbuild

    lod = skel.lods[0]
    # Written with four influences; a donor stored with eight only loses the spare four.
    stride = 8 + 8 + 12 + 4 * lod.vb_num_uvs
    if lod.vb_full_uvs or lod.stride != stride + (8 if lod.vb_extra_influences else 0):
        raise SkelError(f"unsupported donor vertex layout (stride {lod.stride})")
    if len(sections) != len(lod.sections):
        raise SkelError("one new section per donor section is required")

    rows, tris, new_sections = [], [], []
    base_vertex = base_index = 0
    used_bones: set[int] = set()
    for donor_s, s in zip(lod.sections, sections):
        n = len(s.positions)
        if n == 0 or len(s.indices) == 0:
            raise SkelError("empty section")
        bone_set = sorted(set(int(b) for b, w in zip(s.bones.ravel(), s.weights.ravel()) if w > 0)
                          or {int(s.bones[0, 0])})
        if len(bone_set) > 255:
            raise SkelError("too many bones in a section")
        local = {b: i for i, b in enumerate(bone_set)}
        lb = np.vectorize(lambda b: local.get(int(b), 0), otypes=[np.uint8])(s.bones)
        lb = np.where(s.weights > 0, lb, 0).astype(np.uint8)
        used_bones.update(bone_set)
        v = np.zeros((n, stride), np.uint8)
        v[:, 0:4] = _pack_unit(s.tangents, 128)
        sign = np.where(np.asarray(s.tangent_sign) < 0, 0, 255).astype(np.uint8)
        v[:, 4:8] = _pack_unit(s.normals, sign)
        v[:, 8:12] = lb
        v[:, 12:16] = s.weights.astype(np.uint8)
        v[:, 16:28] = np.ascontiguousarray(s.positions, "<f4").view(np.uint8).reshape(n, 12)
        uv = np.ascontiguousarray(s.uvs, "<f2").view(np.uint8).reshape(n, 4)
        for k in range(lod.vb_num_uvs):
            v[:, 28 + 4 * k:32 + 4 * k] = uv
        rows.append(v)
        tris.append(np.asarray(s.indices, np.uint32) + base_vertex)
        new_sections.append(SkelSection(
            donor_s.strip, donor_s.material_index, base_index, len(s.indices),
            donor_s.triangle_sorting, donor_s.disabled, donor_s.cloth_section,
            donor_s.cloth_flag, donor_s.recompute_tangent, donor_s.cast_shadow,
            base_vertex, np.array(bone_set, np.uint16), n,
            int(min(4, max(1, (s.weights > 0).sum(1).max()))), donor_s.cloth_raw))
        base_vertex += n
        base_index += 3 * len(s.indices)

    allv = np.concatenate(rows)
    alli = np.concatenate(tris)
    total = len(allv)
    wide = total > 0xFFFF
    positions = np.concatenate([s.positions for s in sections]).astype(np.float32)

    # Required bones: every bone used plus their ancestors, sorted (the engine
    # expects parents before children, which skeleton order already gives).
    req = set(used_bones)
    for b in list(used_bones):
        p = skel.bone_parents[b]
        while p >= 0:
            req.add(p)
            p = skel.bone_parents[p]
    req |= set(int(b) for b in lod.required_bones)

    new_lod = SkelLOD(
        lod.strip, new_sections, 4 if wide else 2, alli.ravel(),
        np.array(sorted(set(int(b) for b in lod.active_bones) | used_bones), np.uint16),
        total, total, np.array(sorted(req), np.uint16),
        np.zeros(0, np.int32), lod.max_import_vertex if len(lod.import_map) == 0 else 0,
        lod.num_tex_coords, lod.vb_strip, lod.vb_num_uvs, 0, 0,
        lod.vb_extension, lod.vb_origin, stride, allv,
        None if lod.colors is None else (lod.colors[0], 4, b"\xff" * (4 * total)),
        4 if wide else 2, meshbuild._adjacency(alli, wide).ravel())
    if len(lod.import_map):
        new_lod.import_map = np.arange(total, dtype=np.int32)
        new_lod.max_import_vertex = total - 1

    low, high = positions.min(0).astype(np.float64), positions.max(0).astype(np.float64)
    origin = (low + high) / 2
    old_origin = np.array(skel.bounds[:3])
    old_ext = np.array(skel.bounds[3:6])
    # Union with the donor's bounds: the head is placed by the skeleton, and
    # shrinking culling bounds is the risky direction.
    lo = np.minimum(low, old_origin - old_ext)
    hi = np.maximum(high, old_origin + old_ext)
    origin = (lo + hi) / 2
    extent = (hi - lo) / 2
    radius = max(float(np.linalg.norm(positions - origin, axis=1).max()), skel.bounds[6])
    return SkelMesh(skel.head, skel.strip, (*origin, *extent, radius), skel.materials_raw,
                    skel.refskel_raw, skel.bone_names, skel.bone_parents, [new_lod],
                    skel.tail, skel.bounds_at)


def decode_lod(lod: SkelLOD) -> dict:
    """Positions/normals/uvs/bones/weights of a SkelLOD (skeleton numbering)."""
    tw, inf = lod.layout
    v = lod.vertices
    n = len(v)
    pos = v[:, tw + 2 * inf:tw + 2 * inf + 12].copy().view("<f4").reshape(n, 3)
    uv_at = tw + 2 * inf + 12
    uvs = v[:, uv_at:uv_at + 4].copy().view("<f2").reshape(n, 2).astype(np.float32)
    nrm = v[:, 4:7].astype(np.float32) / 127.5 - 1
    tan = v[:, 0:3].astype(np.float32) / 127.5 - 1
    local = v[:, tw:tw + inf].astype(np.int64)
    weights = v[:, tw + inf:tw + 2 * inf].astype(np.int64)
    bones = np.zeros_like(local)
    for s in lod.sections:
        lo, hi = s.base_vertex, s.base_vertex + s.num_vertices
        bm = s.bone_map.astype(np.int64)
        bones[lo:hi] = bm[np.clip(local[lo:hi], 0, max(len(bm) - 1, 0))] if len(bm) else 0
    return dict(positions=pos, uvs=uvs, normals=nrm, tangents=tan, bones=bones,
                weights=weights, local=local,
                indices=lod.indices.reshape(-1, 3).astype(np.int64))


def _pack_xyz(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, np.float64)
    v = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8)
    return np.clip(np.round((v + 1.0) * 127.5), 0, 255).astype(np.uint8)


def with_lod0_positions(skel: SkelMesh, positions, normals, tangents) -> SkelMesh:
    """A copy of `skel` whose LOD0 vertices sit at new positions.

    Only the position and the packed TangentX / TangentZ xyz bytes change; the
    binormal sign (TangentZ.w), bone indices, weights, UVs, sections, index
    and adjacency buffers are the donor's, byte for byte. The bounds grow to
    cover the new shape (never shrink: culling bounds that are too small are
    the risky direction).
    """
    import copy
    lod = skel.lods[0]
    tw, inf = lod.layout
    if tw != 8:
        raise SkelError("only packed (8-byte) tangents are supported")
    n = len(lod.vertices)
    positions = np.asarray(positions, np.float32)
    if positions.shape != (n, 3):
        raise SkelError(f"expected {n} positions, got {positions.shape}")
    v = lod.vertices.copy()
    v[:, 0:3] = _pack_xyz(tangents)
    v[:, 4:7] = _pack_xyz(normals)
    at = tw + 2 * inf
    v[:, at:at + 12] = np.ascontiguousarray(positions, "<f4").view(np.uint8).reshape(n, 12)
    new_lod = copy.copy(lod)
    new_lod.vertices = v
    out = copy.copy(skel)
    out.lods = [new_lod] + list(skel.lods[1:])
    out.bounds = grown_bounds(skel.bounds, positions)
    return out


def grown_bounds(bounds, positions) -> tuple:
    origin = np.array(bounds[:3], np.float64)
    extent = np.array(bounds[3:6], np.float64)
    p = np.asarray(positions, np.float64)
    lo = np.minimum(p.min(0), origin - extent)
    hi = np.maximum(p.max(0), origin + extent)
    o = (lo + hi) / 2
    radius = max(float(np.linalg.norm(p - o, axis=1).max()), float(bounds[6]))
    return (*o.astype(np.float32).tolist(), *((hi - lo) / 2).astype(np.float32).tolist(),
            float(np.float32(radius)))


def write_package(data: bytes, skel: SkelMesh) -> bytes:
    """`data` (the donor package) with its SkeletalMesh export replaced."""
    pkg, index, _ = read_package_mesh(data)
    pkg.set_export_blob(index, skel.to_bytes())
    return pkg.to_bytes()
