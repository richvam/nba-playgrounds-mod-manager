"""Read and write the render data of a cooked UE 4.20 SkeletalMesh (PG2).

`pg2mesh` reads skeletal geometry for viewing. This module keeps every field, so
an export can be written back: `read(...).to_bytes()` gives the shipped bytes
again (checked on every skeletal mesh PG2 ships), and `replace_lod0` puts new
geometry into one.

Layout after the tagged properties and the object guid flag:

    strip(2)  bounds(7 x f32)  material table  reference skeleton
    int32 bCooked  int32 NumLODs, per LOD:
        strip(2)  sections  index buffer  ActiveBoneIndices  RequiredBones
        positions  tangents + UVs  skin weights
        [colours, when bHasVertexColors]
        [adjacency, unless stripped]
        [cloth, when a section is cloth]
    int32 0
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np

from . import mesh, pg2media, pg2pkg
from .skelmesh import NewSection, SkelError


@dataclass
class Section:
    strip: bytes
    material_index: int
    base_index: int
    num_triangles: int
    flags: bytes                    # bRecomputeTangent, bCastShadow (2 x int32)
    base_vertex: int
    cloth: bytes                    # ClothMappingData, element data only
    bone_map: np.ndarray
    num_vertices: int
    max_influences: int
    cloth_asset: bytes              # int16 index, guid, int32 LOD
    duplicates: np.ndarray          # u32
    duplicate_ranges: np.ndarray    # (NumVertices, 2) u32: length, first
    disabled: int

    def to_bytes(self) -> bytes:
        return b"".join((
            self.strip, struct.pack("<HII", self.material_index, self.base_index,
                                    self.num_triangles),
            self.flags, struct.pack("<I", self.base_vertex),
            struct.pack("<i", len(self.cloth) // mesh.CLOTH_VERT_DATA_BYTES), self.cloth,
            _u16s(self.bone_map), struct.pack("<ii", self.num_vertices, self.max_influences),
            self.cloth_asset,
            struct.pack("<i", len(self.duplicates)), self.duplicates.astype("<u4").tobytes(),
            struct.pack("<i", len(self.duplicate_ranges)),
            self.duplicate_ranges.astype("<u4").tobytes(), struct.pack("<i", self.disabled)))


@dataclass
class LOD:
    strip: bytes
    sections: list[Section]
    index_size: int
    indices: np.ndarray             # flat, u32
    active_bones: np.ndarray
    required_bones: np.ndarray
    positions: np.ndarray           # (N, 3) f32
    vb_strip: bytes
    num_uvs: int
    full_uvs: int
    high_tangents: int
    frames: np.ndarray              # (N, 8 or 16) u8
    uvs: np.ndarray                 # (N, sets, 2) f16 or f32
    weight_strip: bytes
    extra_influences: int
    weights: np.ndarray             # (N, 8 or 16) u8: bones, then weights
    colors: tuple[bytes, bytes] | None      # strip, everything after it
    adjacency: tuple[int, np.ndarray] | None
    cloth_tail: bytes

    def to_bytes(self) -> bytes:
        n = len(self.positions)
        out = [self.strip, struct.pack("<i", len(self.sections))]
        out += [s.to_bytes() for s in self.sections]
        out += [struct.pack("<B", self.index_size), _bulk(self.index_size, self._flat(
            self.index_size, self.indices)), _u16s(self.active_bones), _u16s(self.required_bones)]
        out += [struct.pack("<ii", 12, n), _bulk(12, self.positions.astype("<f4").tobytes())]
        out += [self.vb_strip, struct.pack("<iiii", self.num_uvs, n, self.full_uvs,
                                           self.high_tangents),
                _bulk(self.frames.shape[1], self.frames.tobytes()),
                _bulk(8 if self.full_uvs else 4, self.uvs.tobytes())]
        out += [self.weight_strip, struct.pack("<ii", self.extra_influences, n),
                _bulk(self.weights.shape[1], self.weights.tobytes())]
        if self.colors is not None:
            out += self.colors
        if self.adjacency is not None:
            size, flat = self.adjacency
            out += [struct.pack("<B", size), _bulk(size, self._flat(size, flat))]
        out.append(self.cloth_tail)
        return b"".join(out)

    @staticmethod
    def _flat(size: int, values: np.ndarray) -> bytes:
        return values.astype("<u4" if size == 4 else "<u2").tobytes()

    @property
    def unsigned(self) -> bool:
        """Packed normals as a pre-4.20 cook wrote them."""
        return bool(len(self.frames)) and self.high_tangents == 0 and \
            float((self.frames[:, 3] == 128).mean()) > 0.5


@dataclass
class SkelMesh:
    head: bytes
    strip: bytes
    bounds: tuple
    materials: bytes                # element data only, 40 bytes each
    refskel: bytes
    bone_names: list[str]
    bone_parents: list[int]
    lods: list[LOD]
    tail: bytes

    def to_bytes(self) -> bytes:
        return b"".join([self.head, self.strip, struct.pack("<7f", *self.bounds),
                         struct.pack("<i", len(self.materials) // 36), self.materials,
                         self.refskel, struct.pack("<ii", 1, len(self.lods)),
                         *(l.to_bytes() for l in self.lods), self.tail])


def _u16s(values: np.ndarray) -> bytes:
    return struct.pack("<i", len(values)) + np.asarray(values).astype("<u2").tobytes()


def _bulk(size: int, raw: bytes) -> bytes:
    return struct.pack("<ii", size, len(raw) // size) + raw


def _read_lod(r: mesh._Reader, has_colors: bool) -> LOD:
    strip = r.raw(2)
    sections = []
    for _ in range(r.count(1 << 16)):
        s_strip, slot, base, tris = r.raw(2), r.u16(), r.u32(), r.u32()
        flags, vertex = r.raw(8), r.u32()
        cloth = r.raw(r.count() * mesh.CLOTH_VERT_DATA_BYTES)
        bone_map, count, most = r.u16_array(), r.i32(), r.i32()
        asset = r.raw(22)
        dup = np.frombuffer(r.raw(4 * r.count()), "<u4")
        ranges = np.frombuffer(r.raw(8 * r.count()), "<u4").reshape(-1, 2)
        sections.append(Section(s_strip, slot, base, tris, flags, vertex, cloth, bone_map,
                                count, most, asset, dup, ranges, r.i32()))
    size = r.u8()
    raw, _, _ = r.bulk_array(size)
    indices = np.frombuffer(raw, "<u4" if size == 4 else "<u2").astype(np.uint32)
    active, required = r.u16_array(), r.u16_array()
    r.raw(8)
    raw, _, n = r.bulk_array(12)
    positions = np.frombuffer(raw, "<f4").reshape(n, 3)
    vb_strip, sets, _, full, high = r.raw(2), r.i32(), r.i32(), r.i32(), r.i32()
    raw, stride, _ = r.bulk_array()
    frames = np.frombuffer(raw, np.uint8).reshape(n, stride)
    raw, _, _ = r.bulk_array()
    uvs = np.frombuffer(raw, "<f4" if full else "<f2").reshape(n, sets, 2)
    w_strip, extra, _ = r.raw(2), r.i32(), r.i32()
    raw, stride, _ = r.bulk_array()
    weights = np.frombuffer(raw, np.uint8).reshape(n, stride)
    colors = None
    if has_colors:
        c_strip, start = r.raw(2), r.p
        r.i32()
        if r.i32():
            r.bulk_array(4)
        colors = c_strip, r.d[start:r.p]
    adjacency = None
    if not strip[1] & 1:
        a_size = r.u8()
        raw, _, _ = r.bulk_array(a_size)
        adjacency = a_size, np.frombuffer(raw, "<u4" if a_size == 4 else "<u2").astype(np.uint32)
    start = r.p
    if any(s.cloth for s in sections):
        r.raw(2)
        r.bulk_array()
        r.raw(8 * r.count())
    return LOD(strip, sections, size, indices, active, required, positions, vb_strip, sets, full,
               high, frames, uvs, w_strip, extra, weights, colors, adjacency, r.d[start:r.p])


def read(blob: bytes, names: list[str]) -> SkelMesh:
    """`blob`: a SkeletalMesh export's bytes; `names`: its package's name table."""
    tags, start = pg2media.walk_tags(names, blob)
    has_colors = any(t.name == "bHasVertexColors" and blob[t.value_at - 2] for t in tags)
    r = mesh._Reader(blob, start)
    mesh._skip_object_guid(r)
    head, strip = blob[:r.p], r.raw(2)
    bounds = struct.unpack("<7f", r.raw(28))
    materials = r.raw(36 * r.count(1 << 12))
    at = r.p
    bones, parents = [], []
    for _ in range(r.count(1 << 16)):
        index, number, parent = r.i32(), r.i32(), r.i32()
        bones.append(pg2pkg.join_name(names[index], number))
        parents.append(parent)
    r.raw(40 * r.count(1 << 16))
    r.raw(12 * r.count(1 << 16))
    refskel = blob[at:r.p]
    if not r.i32():
        raise SkelError("this SkeletalMesh was not cooked with render data")
    lods = [_read_lod(r, has_colors) for _ in range(r.count(64))]
    return SkelMesh(head, strip, bounds, materials, refskel, bones, parents, lods, blob[r.p:])


def find(package: pg2pkg.Package) -> tuple[int, SkelMesh]:
    export = package.find_export(class_name="SkeletalMesh")
    if export < 0:
        raise SkelError("no SkeletalMesh export")
    return export, read(package.payload(export), package.name_list())


# --------------------------------------------------------------------------
# writing new geometry
# --------------------------------------------------------------------------

def _duplicates(positions: np.ndarray, base: int) -> tuple[np.ndarray, np.ndarray]:
    """For each vertex, the section's other vertices at the same place."""
    _, group = np.unique(positions, axis=0, return_inverse=True)
    members: dict[int, list[int]] = {}
    for i, g in enumerate(group.ravel().tolist()):
        members.setdefault(g, []).append(i)
    flat: list[int] = []
    ranges = np.zeros((len(positions), 2), np.uint32)
    for i, g in enumerate(group.ravel().tolist()):
        others = [m + base for m in members[g] if m != i]
        ranges[i] = len(others), len(flat)
        flat += others
    return np.array(flat or [0], np.uint32), ranges


def _pack(vectors: np.ndarray, spare: np.ndarray | int, unsigned: bool) -> np.ndarray:
    v = np.asarray(vectors, np.float64)
    v = v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8)
    out = np.empty((len(v), 4), np.uint8)
    if unsigned:
        out[:, :3] = np.clip(np.round((v + 1) * 127.5), 0, 255)
    else:
        out[:, :3] = np.rint(v * 127).astype(np.int8).view(np.uint8)
    out[:, 3] = spare
    return out


def replace_lod0(skel: SkelMesh, sections: list[NewSection]) -> SkelMesh:
    """`skel` with new geometry. Each section says which material slot it wears.

    One LOD, no cloth simulation, plain 4-influence skinning. A section's `uvs`
    may be one (V, 2) array or a list of them; missing sets repeat the first.
    """
    from . import meshbuild

    old = skel.lods[0]
    donor = next((s for s in old.sections if not s.cloth and not s.disabled), old.sections[0])
    slots = len(skel.materials) // 36
    new, rows, indices = [], {k: [] for k in ("pos", "frame", "uv", "weight")}, []
    vertex = index = 0
    used: set[int] = set()
    for s in sections:
        n = len(s.positions)
        if not n or not len(s.indices):
            raise SkelError("empty section")
        if not 0 <= s.material_index < slots:
            raise SkelError(f"the donor has no material slot {s.material_index}")
        bones = sorted({int(b) for b, w in zip(s.bones.ravel(), s.weights.ravel()) if w > 0})
        if not bones or len(bones) > 255 or bones[-1] >= len(skel.bone_names):
            raise SkelError("a section's bones do not fit")
        local = np.zeros(max(bones) + 1, np.uint8)
        local[bones] = np.arange(len(bones))
        used.update(bones)
        positions = np.asarray(s.positions, np.float32)
        sets = s.uvs if isinstance(s.uvs, list) else [s.uvs]
        sets = [sets[k] if k < len(sets) else sets[0] for k in range(old.num_uvs)]
        packed_bones = np.where(s.weights > 0, local[np.where(s.weights > 0, s.bones, bones[0])], 0)
        negative = np.asarray(s.tangent_sign) < 0
        old_style = old.unsigned
        rows["pos"].append(positions)
        rows["frame"].append(np.concatenate([
            _pack(s.tangents, 128 if old_style else 127, old_style),
            _pack(s.normals, np.where(negative, 0 if old_style else 0x81,
                                      255 if old_style else 127), old_style)], 1))
        rows["uv"].append(np.stack(sets, 1))
        rows["weight"].append(np.concatenate([packed_bones.astype(np.uint8),
                                              s.weights.astype(np.uint8)], 1))
        indices.append(np.asarray(s.indices, np.uint32) + vertex)
        dup, ranges = _duplicates(positions, vertex)
        new.append(Section(donor.strip, s.material_index, index, len(s.indices), donor.flags,
                           vertex, b"", np.array(bones, np.uint16), n,
                           int(max(1, (s.weights > 0).sum(1).max())),
                           struct.pack("<h", -1) + bytes(16) + struct.pack("<i", -1)
                           if donor.cloth else donor.cloth_asset, dup, ranges, 0))
        vertex += n
        index += 3 * len(s.indices)

    required = {int(b) for b in old.required_bones}
    for bone in used:
        while bone >= 0:
            required.add(bone)
            bone = skel.bone_parents[bone]
    tris = np.concatenate(indices)
    wide = vertex > 0xFFFF
    positions = np.concatenate(rows["pos"])
    lod = LOD(old.strip, new, 4 if wide else 2, tris.ravel(),
              np.array(sorted({int(b) for b in old.active_bones} | used), np.uint16),
              np.array(sorted(required), np.uint16), positions, old.vb_strip, old.num_uvs, 0, 0,
              np.concatenate(rows["frame"]), np.concatenate(rows["uv"]).astype("<f2"),
              old.weight_strip, 0, np.concatenate(rows["weight"]), None, None, b"")
    if old.colors is not None:
        lod.colors = old.colors[0], struct.pack("<ii", 4, vertex) + _bulk(4, b"\xff" * 4 * vertex)
    if old.adjacency is not None:
        lod.adjacency = (4 if wide else 2), meshbuild._adjacency(tris, wide).ravel()
    from .skelmesh import grown_bounds
    return SkelMesh(skel.head, skel.strip, grown_bounds(skel.bounds, positions), skel.materials,
                    skel.refskel, skel.bone_names, skel.bone_parents, [lod], skel.tail)
