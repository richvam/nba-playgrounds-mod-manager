"""Writing a parsed mesh out as OBJ, PLY, STL or GLB.

Every format here gets the same geometry; what differs is how much of it
survives. OBJ and PLY carry normals and UVs, STL carries triangles alone, and
GLB carries everything including the skeleton and the base colour texture.

**Coordinates.** Unreal is left-handed, Z-up, and measured in centimetres.
Nothing else is, so each export mirrors one axis to become right-handed:

    OBJ, PLY, STL   (x, -y, z)      right-handed Z-up, Blender's own axes
    GLB             (x, z, y)/100   right-handed Y-up in metres, per glTF

A single mirror also fixes the winding for free. Unreal's triangles are
clockwise-front, which is the opposite of what OBJ and glTF expect, and
mirroring one axis reverses the apparent winding - so the indices are written
in their original order and come out facing the right way. Reversing them as
well, which looks like the careful thing to do, turns every model inside out.
"""

from __future__ import annotations

import io
import json
import struct
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import mesh

FORMATS = ("obj", "glb", "ply", "stl")
FORMAT_LABELS = {
    "obj": "Wavefront OBJ",
    "glb": "glTF binary (GLB)",
    "ply": "Stanford PLY",
    "stl": "Stereolithography STL",
}

# Unreal centimetres to glTF metres.
GLTF_SCALE = 0.01


class ExportError(ValueError):
    pass


# --------------------------------------------------------------------------
# coordinate conversion
# --------------------------------------------------------------------------

def to_right_handed(v: np.ndarray) -> np.ndarray:
    """Unreal's left-handed Z-up to right-handed Z-up, still in centimetres."""
    out = np.array(v, dtype=np.float32, copy=True)
    out[:, 1] *= -1.0
    return out


def to_gltf(v: np.ndarray, scale: float = GLTF_SCALE) -> np.ndarray:
    """Unreal's left-handed Z-up centimetres to glTF's right-handed Y-up metres."""
    out = np.empty_like(v, dtype=np.float32)
    out[:, 0] = v[:, 0]
    out[:, 1] = v[:, 2]
    out[:, 2] = v[:, 1]
    return out * np.float32(scale)


# The same swap as `to_gltf`, as a matrix, for transforming bone poses.
_GLTF_BASIS = np.array([[1.0, 0.0, 0.0],
                        [0.0, 0.0, 1.0],
                        [0.0, 1.0, 0.0]], dtype=np.float64)


def _quat_to_matrix(q) -> np.ndarray:
    x, y, z, w = (float(c) for c in q)
    return np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ], dtype=np.float64)


def _bone_matrix(bone: mesh.Bone) -> np.ndarray:
    m = np.eye(4)
    m[:3, :3] = _quat_to_matrix(bone.rotation) @ np.diag(bone.scale)
    m[:3, 3] = bone.translation
    return m


def global_bone_matrices(bones: list[mesh.Bone]) -> list[np.ndarray]:
    """Each bone's reference pose in component space, in Unreal coordinates."""
    out: list[np.ndarray] = []
    for i, bone in enumerate(bones):
        local = _bone_matrix(bone)
        parent = bone.parent
        out.append(out[parent] @ local if 0 <= parent < i else local)
    return out


def _to_gltf_matrix(m: np.ndarray, scale: float) -> np.ndarray:
    """Rebase a component-space transform into glTF's axes and units."""
    basis = np.eye(4)
    basis[:3, :3] = _GLTF_BASIS
    out = basis @ m @ basis            # the swap is its own inverse
    out[:3, 3] *= scale
    return out


# --------------------------------------------------------------------------
# what actually gets written
# --------------------------------------------------------------------------

@dataclass
class ExportOptions:
    lod: int = 0
    uv_set: int = 0
    include_normals: bool = True
    include_uvs: bool = True
    include_colors: bool = True
    include_skin: bool = True          # GLB only, skeletal meshes only
    texture_png: bytes | None = None   # base colour, embedded or written beside
    scale: float = 1.0                 # applied on top of the format's own units


def _lod(asset: mesh.MeshAsset, options: ExportOptions) -> mesh.LOD:
    if not asset.lods:
        raise ExportError("this mesh has no geometry to export")
    index = max(0, min(options.lod, len(asset.lods) - 1))
    return asset.lods[index]


def _uv(lod: mesh.LOD, options: ExportOptions) -> np.ndarray | None:
    if not options.include_uvs or not lod.uvs:
        return None
    return lod.uvs[max(0, min(options.uv_set, len(lod.uvs) - 1))]


def _material_names(asset: mesh.MeshAsset, lod: mesh.LOD) -> list[str]:
    """A usable name for every material slot the LOD's sections refer to."""
    highest = max((s.material_index for s in lod.sections), default=-1)
    names = []
    for i in range(max(len(asset.materials), highest + 1)):
        if i < len(asset.materials) and asset.materials[i].name:
            names.append(asset.materials[i].name)
        else:
            names.append(f"{asset.name}_material_{i}")
    return names


# --------------------------------------------------------------------------
# OBJ
# --------------------------------------------------------------------------

def write_obj(asset: mesh.MeshAsset, path: Path, options: ExportOptions) -> list[Path]:
    lod = _lod(asset, options)
    positions = to_right_handed(lod.positions) * options.scale
    normals = to_right_handed(lod.normals) if options.include_normals else None
    uv = _uv(lod, options)
    names = _material_names(asset, lod)
    written = [path]

    out = io.StringIO()
    out.write(f"# {asset.name} - exported by NBA Playgrounds Mod Manager\n")
    out.write(f"# {asset.asset}\n")
    if names:
        out.write(f"mtllib {path.stem}.mtl\n")
    out.write(f"o {asset.name}\n")

    for x, y, z in positions:
        out.write(f"v {x:.6f} {y:.6f} {z:.6f}\n")
    if uv is not None:
        # OBJ's V axis runs the other way from Unreal's.
        for u, v in uv:
            out.write(f"vt {u:.6f} {1.0 - v:.6f}\n")
    if normals is not None:
        for x, y, z in normals:
            out.write(f"vn {x:.6f} {y:.6f} {z:.6f}\n")

    def corner(i: int) -> str:
        one = i + 1
        if uv is not None and normals is not None:
            return f"{one}/{one}/{one}"
        if uv is not None:
            return f"{one}/{one}"
        if normals is not None:
            return f"{one}//{one}"
        return str(one)

    for number, section in enumerate(lod.drawn_sections):
        first = section.first_triangle
        tris = lod.indices[first:first + section.num_triangles]
        if not tris.size:
            continue
        slot = section.material_index
        out.write(f"g {asset.name}_section_{number}\n")
        if slot < len(names):
            out.write(f"usemtl {names[slot]}\n")
        for a, b, c in tris:
            out.write(f"f {corner(int(a))} {corner(int(b))} {corner(int(c))}\n")

    path.write_text(out.getvalue(), encoding="utf-8")

    if names:
        texture_name = ""
        if options.texture_png:
            texture_path = path.with_name(f"{path.stem}_D.png")
            texture_path.write_bytes(options.texture_png)
            written.append(texture_path)
            texture_name = texture_path.name
        mtl = io.StringIO()
        for name in names:
            mtl.write(f"newmtl {name}\n")
            mtl.write("Ka 1.000 1.000 1.000\nKd 1.000 1.000 1.000\nd 1.0\nillum 2\n")
            if texture_name:
                mtl.write(f"map_Kd {texture_name}\n")
            mtl.write("\n")
        mtl_path = path.with_suffix(".mtl")
        mtl_path.write_text(mtl.getvalue(), encoding="utf-8")
        written.append(mtl_path)
    return written


# --------------------------------------------------------------------------
# PLY
# --------------------------------------------------------------------------

def write_ply(asset: mesh.MeshAsset, path: Path, options: ExportOptions) -> list[Path]:
    lod = _lod(asset, options)
    positions = to_right_handed(lod.positions) * options.scale
    normals = to_right_handed(lod.normals) if options.include_normals else None
    uv = _uv(lod, options)
    colors = lod.colors if options.include_colors else None

    fields = ["property float x", "property float y", "property float z"]
    dtype: list[tuple] = [("x", "<f4"), ("y", "<f4"), ("z", "<f4")]
    if normals is not None:
        fields += ["property float nx", "property float ny", "property float nz"]
        dtype += [("nx", "<f4"), ("ny", "<f4"), ("nz", "<f4")]
    if uv is not None:
        fields += ["property float s", "property float t"]
        dtype += [("s", "<f4"), ("t", "<f4")]
    if colors is not None:
        fields += ["property uchar red", "property uchar green",
                   "property uchar blue", "property uchar alpha"]
        dtype += [("red", "u1"), ("green", "u1"), ("blue", "u1"), ("alpha", "u1")]

    count = lod.vertex_count
    rows = np.zeros(count, dtype=dtype)
    rows["x"], rows["y"], rows["z"] = positions.T
    if normals is not None:
        rows["nx"], rows["ny"], rows["nz"] = normals.T
    if uv is not None:
        rows["s"], rows["t"] = uv[:, 0], 1.0 - uv[:, 1]
    if colors is not None:
        rows["red"], rows["green"], rows["blue"], rows["alpha"] = colors.T

    drawn = lod.drawn_indices
    faces = np.zeros(len(drawn), dtype=[("n", "u1"), ("v", "<u4", 3)])
    faces["n"] = 3
    faces["v"] = drawn

    header = "\n".join([
        "ply",
        "format binary_little_endian 1.0",
        f"comment {asset.name} exported by NBA Playgrounds Mod Manager",
        f"comment source {asset.asset}",
        f"element vertex {count}",
        *fields,
        f"element face {len(drawn)}",
        "property list uchar uint vertex_indices",
        "end_header",
        "",
    ])
    with open(path, "wb") as fh:
        fh.write(header.encode("ascii"))
        fh.write(rows.tobytes())
        fh.write(faces.tobytes())
    return [path]


# --------------------------------------------------------------------------
# STL
# --------------------------------------------------------------------------

def write_stl(asset: mesh.MeshAsset, path: Path, options: ExportOptions) -> list[Path]:
    lod = _lod(asset, options)
    positions = to_right_handed(lod.positions) * options.scale
    tris = lod.drawn_indices.astype(np.int64)
    corners = positions[tris]                       # (T, 3, 3)

    face_normals = np.cross(corners[:, 1] - corners[:, 0],
                            corners[:, 2] - corners[:, 0])
    lengths = np.linalg.norm(face_normals, axis=1, keepdims=True)
    np.maximum(lengths, 1e-12, out=lengths)
    face_normals = (face_normals / lengths).astype(np.float32)

    rows = np.zeros(len(tris), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)),
                                      ("attr", "<u2")])
    rows["n"] = face_normals
    rows["v"] = corners.astype(np.float32)

    header = f"{asset.name} - NBA Playgrounds Mod Manager".encode("utf-8")[:80]
    with open(path, "wb") as fh:
        fh.write(header.ljust(80, b"\0"))
        fh.write(struct.pack("<I", len(tris)))
        fh.write(rows.tobytes())
    return [path]


# --------------------------------------------------------------------------
# GLB
# --------------------------------------------------------------------------

class _BufferBuilder:
    """Accumulates buffer views, keeping each one four-byte aligned."""

    def __init__(self):
        self.data = bytearray()
        self.views: list[dict] = []

    def add(self, payload: bytes, target: int | None = None) -> int:
        while len(self.data) % 4:
            self.data.append(0)
        view = {"buffer": 0, "byteOffset": len(self.data), "byteLength": len(payload)}
        if target is not None:
            view["target"] = target
        self.data.extend(payload)
        self.views.append(view)
        return len(self.views) - 1


_COMPONENT = {"<f4": 5126, "<u4": 5125, "<u2": 5123, "u1": 5121}
_ELEMENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def _accessor(gltf: dict, builder: _BufferBuilder, array: np.ndarray, kind: str,
              dtype: str, target: int | None = None, normalized: bool = False) -> int:
    data = np.ascontiguousarray(array, dtype=np.dtype(dtype))
    count = data.size // _ELEMENTS[kind]
    accessor = {
        "bufferView": builder.add(data.tobytes(), target),
        "componentType": _COMPONENT[dtype],
        "count": int(count),
        "type": kind,
    }
    if normalized:
        accessor["normalized"] = True
    if kind == "VEC3" and dtype == "<f4" and count:
        flat = data.reshape(count, 3)
        accessor["min"] = [float(v) for v in flat.min(axis=0)]
        accessor["max"] = [float(v) for v in flat.max(axis=0)]
    gltf["accessors"].append(accessor)
    return len(gltf["accessors"]) - 1


def write_glb(asset: mesh.MeshAsset, path: Path, options: ExportOptions) -> list[Path]:
    lod = _lod(asset, options)
    scale = GLTF_SCALE * options.scale
    builder = _BufferBuilder()
    gltf: dict = {
        "asset": {"version": "2.0",
                  "generator": "NBA Playgrounds Mod Manager",
                  "copyright": asset.asset},
        "accessors": [], "meshes": [], "nodes": [], "materials": [],
        "scenes": [{"nodes": [0]}], "scene": 0,
    }

    attributes = {
        "POSITION": _accessor(gltf, builder, to_gltf(lod.positions, scale),
                              "VEC3", "<f4", 34962),
    }
    if options.include_normals:
        attributes["NORMAL"] = _accessor(gltf, builder, to_gltf(lod.normals, 1.0),
                                         "VEC3", "<f4", 34962)
    uv = _uv(lod, options)
    if uv is not None:
        attributes["TEXCOORD_0"] = _accessor(gltf, builder, uv, "VEC2", "<f4", 34962)
    if options.include_colors and lod.colors is not None:
        attributes["COLOR_0"] = _accessor(gltf, builder, lod.colors, "VEC4", "u1",
                                          34962, normalized=True)

    skinned = (options.include_skin and asset.bones
               and lod.bone_indices is not None and lod.bone_weights is not None)
    if skinned:
        # glTF takes influences four at a time; this title never uses more.
        joints = np.ascontiguousarray(lod.bone_indices[:, :4], dtype="<u2")
        weights = np.ascontiguousarray(lod.bone_weights[:, :4], dtype="<f4")
        totals = weights.sum(axis=1, keepdims=True)
        weights = np.divide(weights, totals, out=np.zeros_like(weights),
                            where=totals > 0)
        attributes["JOINTS_0"] = _accessor(gltf, builder, joints, "VEC4", "<u2", 34962)
        attributes["WEIGHTS_0"] = _accessor(gltf, builder, weights, "VEC4", "<f4", 34962)

    material_names = _material_names(asset, lod)
    material_index = _glb_material(gltf, builder, options, asset)

    primitives = []
    for section in lod.drawn_sections:
        first = section.first_triangle
        tris = lod.indices[first:first + section.num_triangles]
        if not tris.size:
            continue
        primitive = {
            "attributes": dict(attributes),
            "indices": _accessor(gltf, builder, tris, "SCALAR", "<u4", 34963),
            "mode": 4,
        }
        if material_index is not None:
            primitive["material"] = material_index
        primitives.append(primitive)
    if not primitives:
        raise ExportError("this mesh has no triangles to export")

    gltf["meshes"].append({"name": asset.name, "primitives": primitives})
    _ = material_names

    root = {"name": asset.name, "mesh": 0}
    gltf["nodes"].append(root)
    if skinned:
        root["skin"] = 0
        _glb_skin(gltf, builder, asset, scale)

    _write_glb_file(path, gltf, bytes(builder.data), builder.views)
    return [path]


def _glb_material(gltf: dict, builder: _BufferBuilder, options: ExportOptions,
                  asset: mesh.MeshAsset) -> int | None:
    name = asset.materials[0].name if asset.materials else f"{asset.name}_material"
    material = {
        "name": name or f"{asset.name}_material",
        "pbrMetallicRoughness": {"metallicFactor": 0.0, "roughnessFactor": 0.8},
        "doubleSided": True,
    }
    if options.texture_png:
        view = builder.add(options.texture_png)
        gltf["images"] = [{"bufferView": view, "mimeType": "image/png",
                           "name": f"{asset.name}_D"}]
        gltf["samplers"] = [{"magFilter": 9729, "minFilter": 9987,
                             "wrapS": 10497, "wrapT": 10497}]
        gltf["textures"] = [{"sampler": 0, "source": 0}]
        material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    gltf["materials"].append(material)
    return len(gltf["materials"]) - 1


def _glb_skin(gltf: dict, builder: _BufferBuilder, asset: mesh.MeshAsset,
              scale: float) -> None:
    """Add the reference skeleton as nodes, plus inverse bind matrices."""
    globals_ue = global_bone_matrices(asset.bones)
    globals_gl = [_to_gltf_matrix(m, scale) for m in globals_ue]

    base = len(gltf["nodes"])                      # the mesh node is already in
    joint_nodes = []
    for i, bone in enumerate(asset.bones):
        parent = bone.parent
        if 0 <= parent < i:
            local = np.linalg.inv(globals_gl[parent]) @ globals_gl[i]
        else:
            local = globals_gl[i]
        node = {
            "name": bone.name,
            # glTF matrices are column-major.
            "matrix": [float(v) for v in local.T.reshape(16)],
        }
        gltf["nodes"].append(node)
        joint_nodes.append(base + i)

    for i, bone in enumerate(asset.bones):
        if 0 <= bone.parent < len(asset.bones) and bone.parent != i:
            parent_node = gltf["nodes"][base + bone.parent]
            parent_node.setdefault("children", []).append(base + i)

    inverse = np.stack([np.linalg.inv(m).T for m in globals_gl]).astype(np.float32)
    accessor = _accessor(gltf, builder, inverse, "MAT4", "<f4")
    roots = [base + i for i, b in enumerate(asset.bones)
             if not 0 <= b.parent < len(asset.bones) or b.parent == i]
    gltf["skins"] = [{"joints": joint_nodes,
                      "inverseBindMatrices": accessor,
                      "skeleton": roots[0] if roots else joint_nodes[0]}]
    # The skeleton's roots sit in the scene beside the mesh node, which is
    # what importers expect: a skinned mesh is not a child of its own bones.
    gltf["scenes"][0]["nodes"] = [0] + roots


def _write_glb_file(path: Path, gltf: dict, binary: bytes, views: list[dict]) -> None:
    gltf["bufferViews"] = views
    gltf["buffers"] = [{"byteLength": len(binary)}]
    for key in ("materials", "meshes", "nodes", "accessors"):
        if not gltf.get(key):
            gltf.pop(key, None)

    json_bytes = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
    json_bytes += b" " * (-len(json_bytes) % 4)
    binary += b"\0" * (-len(binary) % 4)

    total = 12 + 8 + len(json_bytes) + (8 + len(binary) if binary else 0)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<III", 0x46546C67, 2, total))
        fh.write(struct.pack("<II", len(json_bytes), 0x4E4F534A))
        fh.write(json_bytes)
        if binary:
            fh.write(struct.pack("<II", len(binary), 0x004E4942))
            fh.write(binary)


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

_WRITERS = {"obj": write_obj, "glb": write_glb, "ply": write_ply, "stl": write_stl}


def export_mesh(asset: mesh.MeshAsset, path: str | Path,
                options: ExportOptions | None = None) -> list[Path]:
    """Write `asset` to `path`, picking the format from the file extension.

    Returns every file written - OBJ brings a material library and possibly a
    texture along with it.
    """
    path = Path(path)
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in _WRITERS:
        raise ExportError(f"cannot export to .{suffix} files")
    path.parent.mkdir(parents=True, exist_ok=True)
    return _WRITERS[suffix](asset, path, options or ExportOptions())
