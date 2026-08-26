"""Reading a replacement model back out of OBJ, GLB, PLY or STL.

This is the mirror of `meshexport`: the same four formats, the same axis
conventions, read back into Unreal's own left-handed Z-up centimetres.

    OBJ, PLY, STL   (x, -y, z)          treated as centimetres
    GLB             (x, z, y) x 100     glTF is Y-up and in metres

Two things every loader here has to do, because a file from a modelling tool
will not have done them:

- **Triangulate and index.** OBJ faces can be n-gons and STL has no index
  buffer at all, so faces are fanned into triangles and identical corners are
  welded into one vertex.
- **Fill in what is missing.** A mesh with no normals gets area-weighted ones,
  and a mesh with no UVs gets zeros. Tangents are always recomputed, never
  read, because the game needs them in its own packed form and no exporter
  agrees on how to hand them over.

What is deliberately not attempted: materials. An imported file's material
names are used only to keep its groups apart, and those groups are mapped onto
the material slots the game asset already has. Adding a slot would mean adding
a material to the package, which is a different job from replacing geometry.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FORMATS = ("obj", "glb", "gltf", "ply", "stl")

# Unreal centimetres per glTF metre.
GLTF_SCALE = 100.0


class ModelFileError(ValueError):
    """The file could not be read as a mesh."""


@dataclass
class Group:
    """A run of triangles the file kept together, usually one material."""
    name: str
    first_triangle: int
    triangle_count: int


@dataclass
class ImportedMesh:
    positions: np.ndarray                   # (V, 3) float32, Unreal centimetres
    indices: np.ndarray                     # (T, 3) uint32
    normals: np.ndarray | None = None       # (V, 3) float32
    uvs: np.ndarray | None = None           # (V, 2) float32
    colors: np.ndarray | None = None        # (V, 4) uint8
    groups: list[Group] = field(default_factory=list)
    source: str = ""

    @property
    def vertex_count(self) -> int:
        return int(self.positions.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.indices.shape[0])

    def size(self) -> np.ndarray:
        if not self.vertex_count:
            return np.zeros(3)
        return self.positions.max(axis=0) - self.positions.min(axis=0)

    def finish(self) -> "ImportedMesh":
        """Fill in whatever the file did not provide, and sanity-check it."""
        if self.vertex_count == 0 or self.triangle_count == 0:
            raise ModelFileError("the file contains no triangles")
        if int(self.indices.max()) >= self.vertex_count:
            raise ModelFileError("the file has a face pointing at a missing vertex")
        if not np.isfinite(self.positions).all():
            raise ModelFileError("the file has vertices at infinity")
        if self.normals is None or not np.isfinite(self.normals).all():
            self.normals = compute_normals(self.positions, self.indices)
        if self.uvs is None:
            self.uvs = np.zeros((self.vertex_count, 2), dtype=np.float32)
        self.uvs = np.nan_to_num(self.uvs.astype(np.float32))
        if not self.groups:
            self.groups = [Group("", 0, self.triangle_count)]
        return self


def compute_normals(positions: np.ndarray, indices: np.ndarray) -> np.ndarray:
    """Area-weighted vertex normals, which is what a smooth shade wants."""
    normals = np.zeros_like(positions, dtype=np.float32)
    corners = positions[indices.astype(np.int64)]
    face = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    for column in range(3):
        np.add.at(normals, indices[:, column].astype(np.int64), face)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    return (normals / np.maximum(lengths, 1e-8)).astype(np.float32)


# --------------------------------------------------------------------------
# coordinate conversion
# --------------------------------------------------------------------------

def from_right_handed(v: np.ndarray, scale: float = 1.0) -> np.ndarray:
    """Right-handed Z-up centimetres back to Unreal's left-handed Z-up."""
    out = np.array(v, dtype=np.float32, copy=True) * np.float32(scale)
    out[:, 1] *= -1.0
    return out


def from_gltf(v: np.ndarray, scale: float = GLTF_SCALE) -> np.ndarray:
    """glTF's right-handed Y-up metres back to Unreal's centimetres."""
    out = np.empty_like(v, dtype=np.float32)
    out[:, 0] = v[:, 0]
    out[:, 1] = v[:, 2]
    out[:, 2] = v[:, 1]
    return out * np.float32(scale)


# --------------------------------------------------------------------------
# OBJ
# --------------------------------------------------------------------------

def load_obj(path: Path, scale: float = 1.0) -> ImportedMesh:
    positions: list[tuple] = []
    texcoords: list[tuple] = []
    normals: list[tuple] = []

    corner_index: dict[tuple, int] = {}
    out_positions: list[tuple] = []
    out_uvs: list[tuple] = []
    out_normals: list[tuple] = []
    triangles: list[tuple] = []
    groups: list[Group] = []
    have_normals = False
    have_uvs = False

    def corner(token: str) -> int:
        nonlocal have_normals, have_uvs
        if token in corner_index:
            return corner_index[token]
        parts = (token.split("/") + ["", ""])[:3]
        vi = _obj_index(parts[0], len(positions))
        ti = _obj_index(parts[1], len(texcoords))
        ni = _obj_index(parts[2], len(normals))
        if vi is None:
            raise ModelFileError(f"face refers to vertex {parts[0]}, which is not there")
        out_positions.append(positions[vi])
        if ti is not None:
            out_uvs.append(texcoords[ti])
            have_uvs = True
        else:
            out_uvs.append((0.0, 0.0))
        if ni is not None:
            out_normals.append(normals[ni])
            have_normals = True
        else:
            out_normals.append((0.0, 0.0, 0.0))
        corner_index[token] = len(out_positions) - 1
        return corner_index[token]

    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line or line[0] == "#":
                continue
            fields = line.split()
            if not fields:
                continue
            keyword = fields[0]
            if keyword == "v" and len(fields) >= 4:
                positions.append(tuple(float(v) for v in fields[1:4]))
            elif keyword == "vt" and len(fields) >= 3:
                # OBJ's V axis runs the other way from Unreal's.
                texcoords.append((float(fields[1]), 1.0 - float(fields[2])))
            elif keyword == "vn" and len(fields) >= 4:
                normals.append(tuple(float(v) for v in fields[1:4]))
            elif keyword in ("usemtl", "g", "o"):
                name = fields[1] if len(fields) > 1 else ""
                if keyword == "usemtl" or not groups:
                    groups.append(Group(name, len(triangles), 0))
            elif keyword == "f" and len(fields) >= 4:
                fan = [corner(token) for token in fields[1:]]
                for i in range(1, len(fan) - 1):
                    triangles.append((fan[0], fan[i], fan[i + 1]))

    if not triangles:
        raise ModelFileError("no faces found in the OBJ")
    _close_groups(groups, len(triangles))

    return ImportedMesh(
        positions=from_right_handed(np.array(out_positions, dtype=np.float32), scale),
        indices=np.array(triangles, dtype=np.uint32),
        normals=(from_right_handed(np.array(out_normals, dtype=np.float32))
                 if have_normals else None),
        uvs=np.array(out_uvs, dtype=np.float32) if have_uvs else None,
        groups=groups, source=str(path)).finish()


def _obj_index(token: str, total: int) -> int | None:
    if not token:
        return None
    value = int(token)
    return value - 1 if value > 0 else total + value


def _close_groups(groups: list[Group], total: int) -> None:
    for i, group in enumerate(groups):
        end = groups[i + 1].first_triangle if i + 1 < len(groups) else total
        group.triangle_count = max(0, end - group.first_triangle)
    groups[:] = [g for g in groups if g.triangle_count]


# --------------------------------------------------------------------------
# PLY
# --------------------------------------------------------------------------

_PLY_TYPES = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1",
    "short": "<i2", "int16": "<i2", "ushort": "<u2", "uint16": "<u2",
    "int": "<i4", "int32": "<i4", "uint": "<u4", "uint32": "<u4",
    "float": "<f4", "float32": "<f4", "double": "<f8", "float64": "<f8",
}


def load_ply(path: Path, scale: float = 1.0) -> ImportedMesh:
    with open(path, "rb") as fh:
        header, encoding = _ply_header(fh)
        body = fh.read()

    vertex = next((e for e in header if e["name"] == "vertex"), None)
    face = next((e for e in header if e["name"] == "face"), None)
    if vertex is None or face is None:
        raise ModelFileError("the PLY has no vertex or face element")

    if encoding == "ascii":
        values, triangles = _ply_ascii(body, header)
    else:
        big_endian = encoding == "binary_big_endian"
        values, triangles = _ply_binary(body, header, big_endian)

    def column(*names) -> np.ndarray | None:
        for name in names:
            if name in values:
                return values[name].astype(np.float32)
        return None

    x, y, z = column("x"), column("y"), column("z")
    if x is None or y is None or z is None:
        raise ModelFileError("the PLY has no x/y/z vertex positions")
    positions = np.stack([x, y, z], axis=1)

    nx, ny, nz = column("nx"), column("ny"), column("nz")
    normals = np.stack([nx, ny, nz], axis=1) if nx is not None and ny is not None \
        and nz is not None else None

    u = column("s", "u", "texture_u")
    v = column("t", "v", "texture_v")
    uvs = np.stack([u, 1.0 - v], axis=1) if u is not None and v is not None else None

    red, green, blue = column("red"), column("green"), column("blue")
    colors = None
    if red is not None and green is not None and blue is not None:
        alpha = column("alpha")
        if alpha is None:
            alpha = np.full(len(red), 255.0, dtype=np.float32)
        colors = np.stack([red, green, blue, alpha], axis=1).astype(np.uint8)

    return ImportedMesh(
        positions=from_right_handed(positions, scale),
        indices=triangles,
        normals=from_right_handed(normals) if normals is not None else None,
        uvs=uvs, colors=colors, source=str(path)).finish()


def _ply_header(fh) -> tuple[list[dict], str]:
    if fh.readline().strip() != b"ply":
        raise ModelFileError("not a PLY file")
    elements: list[dict] = []
    encoding = ""
    while True:
        raw = fh.readline()
        if not raw:
            raise ModelFileError("the PLY header never ends")
        line = raw.decode("ascii", "replace").strip()
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "format":
            encoding = fields[1]
        elif fields[0] == "element":
            elements.append({"name": fields[1], "count": int(fields[2]),
                             "properties": []})
        elif fields[0] == "property" and elements:
            if fields[1] == "list":
                elements[-1]["properties"].append(
                    {"list": True, "count_type": fields[2], "type": fields[3],
                     "name": fields[4]})
            else:
                elements[-1]["properties"].append(
                    {"list": False, "type": fields[1], "name": fields[2]})
        elif fields[0] == "end_header":
            break
    if encoding not in ("ascii", "binary_little_endian", "binary_big_endian"):
        raise ModelFileError(f"unsupported PLY format '{encoding}'")
    return elements, encoding


def _ply_binary(body: bytes, header: list[dict], big_endian: bool):
    values: dict[str, np.ndarray] = {}
    triangles: list[tuple] = []
    offset = 0
    for element in header:
        if element["name"] == "vertex" and not any(p["list"] for p in element["properties"]):
            dtype = np.dtype([(p["name"], _ply_dtype(p["type"], big_endian))
                              for p in element["properties"]])
            rows = np.frombuffer(body, dtype=dtype, count=element["count"],
                                 offset=offset)
            offset += dtype.itemsize * element["count"]
            for name in dtype.names:
                values[name] = rows[name].astype(np.float64)
            continue
        for _ in range(element["count"]):
            for prop in element["properties"]:
                if prop["list"]:
                    count_dtype = np.dtype(_ply_dtype(prop["count_type"], big_endian))
                    count = int(np.frombuffer(body, count_dtype, 1, offset)[0])
                    offset += count_dtype.itemsize
                    item = np.dtype(_ply_dtype(prop["type"], big_endian))
                    entries = np.frombuffer(body, item, count, offset).astype(np.int64)
                    offset += item.itemsize * count
                    if element["name"] == "face":
                        triangles.extend(_fan(entries))
                else:
                    item = np.dtype(_ply_dtype(prop["type"], big_endian))
                    offset += item.itemsize
    return values, np.array(triangles, dtype=np.uint32)


def _ply_ascii(body: bytes, header: list[dict]):
    tokens = body.split()
    at = 0
    values: dict[str, list] = {}
    triangles: list[tuple] = []
    for element in header:
        for _ in range(element["count"]):
            for prop in element["properties"]:
                if prop["list"]:
                    count = int(tokens[at])
                    at += 1
                    entries = [int(tokens[at + i]) for i in range(count)]
                    at += count
                    if element["name"] == "face":
                        triangles.extend(_fan(entries))
                else:
                    if element["name"] == "vertex":
                        values.setdefault(prop["name"], []).append(float(tokens[at]))
                    at += 1
    return ({k: np.array(v, dtype=np.float64) for k, v in values.items()},
            np.array(triangles, dtype=np.uint32))


def _ply_dtype(name: str, big_endian: bool) -> str:
    dtype = _PLY_TYPES.get(name)
    if dtype is None:
        raise ModelFileError(f"unsupported PLY property type '{name}'")
    return dtype.replace("<", ">") if big_endian and dtype[0] == "<" else dtype


def _fan(entries) -> list[tuple]:
    return [(int(entries[0]), int(entries[i]), int(entries[i + 1]))
            for i in range(1, len(entries) - 1)]


# --------------------------------------------------------------------------
# STL
# --------------------------------------------------------------------------

def load_stl(path: Path, scale: float = 1.0) -> ImportedMesh:
    data = path.read_bytes()
    corners = _stl_binary(data)
    if corners is None:
        corners = _stl_ascii(data)
    if corners is None or not len(corners):
        raise ModelFileError("no triangles found in the STL")

    # STL repeats every corner, so vertices are welded back together by
    # position - without that a 10,000-triangle model imports as 30,000
    # unshared vertices and shades faceted.
    flat = corners.reshape(-1, 3)
    unique, inverse = np.unique(np.round(flat.astype(np.float64), 4),
                                axis=0, return_inverse=True)
    return ImportedMesh(
        positions=from_right_handed(unique.astype(np.float32), scale),
        indices=inverse.reshape(-1, 3).astype(np.uint32),
        source=str(path)).finish()


def _stl_binary(data: bytes) -> np.ndarray | None:
    if len(data) < 84:
        return None
    count = struct.unpack_from("<I", data, 80)[0]
    if 84 + count * 50 != len(data):
        return None
    rows = np.frombuffer(data, dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)),
                                      ("attr", "<u2")], count=count, offset=84)
    return rows["v"]


def _stl_ascii(data: bytes) -> np.ndarray | None:
    text = data.decode("ascii", "replace")
    if "facet" not in text:
        return None
    corners = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[0] == "vertex":
            corners.append([float(v) for v in fields[1:4]])
    if len(corners) < 3:
        return None
    usable = (len(corners) // 3) * 3
    return np.array(corners[:usable], dtype=np.float32).reshape(-1, 3, 3)


# --------------------------------------------------------------------------
# glTF / GLB
# --------------------------------------------------------------------------

_GLTF_COMPONENTS = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2",
                    5125: "<u4", 5126: "<f4"}
_GLTF_ELEMENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4,
                  "MAT2": 4, "MAT3": 9, "MAT4": 16}


def load_glb(path: Path, scale: float = GLTF_SCALE) -> ImportedMesh:
    gltf, buffers = _gltf_document(path)
    positions: list[np.ndarray] = []
    normals: list[np.ndarray] = []
    uvs: list[np.ndarray] = []
    colors: list[np.ndarray] = []
    triangles: list[np.ndarray] = []
    groups: list[Group] = []
    have_normals = have_uvs = have_colors = True
    base = 0
    # Primitives of one mesh usually share their attribute accessors and
    # differ only in indices - which is exactly what this module's own
    # exporter writes. Reusing the vertex block keeps a re-imported file the
    # size it started as instead of one copy per material.
    blocks: dict[tuple, int] = {}

    for node_index, transform in _gltf_nodes(gltf):
        node = gltf["nodes"][node_index]
        if "mesh" not in node:
            continue
        for primitive in gltf["meshes"][node["mesh"]].get("primitives", []):
            if primitive.get("mode", 4) != 4:
                continue                    # only triangle lists
            attributes = primitive.get("attributes", {})
            if "POSITION" not in attributes:
                continue
            local = _apply(transform,
                           _gltf_accessor(gltf, buffers, attributes["POSITION"]))
            count = len(local)

            if "indices" in primitive:
                strip = _gltf_accessor(gltf, buffers, primitive["indices"])
                faces = strip.reshape(-1).astype(np.int64)
            else:
                faces = np.arange(count, dtype=np.int64)
            usable = (faces.size // 3) * 3
            faces = faces[:usable].reshape(-1, 3)

            shared = (node_index, tuple(sorted(attributes.items())))
            if shared in blocks:
                groups.append(Group(str(primitive.get("material", "")),
                                    sum(len(t) for t in triangles), len(faces)))
                triangles.append(faces + blocks[shared])
                continue
            blocks[shared] = base

            positions.append(local)
            if "NORMAL" in attributes:
                rotated = _apply(transform, _gltf_accessor(
                    gltf, buffers, attributes["NORMAL"]), directional=True)
                normals.append(rotated)
            else:
                have_normals = False
                normals.append(np.zeros((count, 3), dtype=np.float32))
            if "TEXCOORD_0" in attributes:
                uvs.append(_gltf_accessor(gltf, buffers, attributes["TEXCOORD_0"]))
            else:
                have_uvs = False
                uvs.append(np.zeros((count, 2), dtype=np.float32))
            if "COLOR_0" in attributes:
                colors.append(_gltf_colors(
                    gltf, buffers, attributes["COLOR_0"], count))
            else:
                have_colors = False
                colors.append(np.full((count, 4), 255, dtype=np.uint8))

            groups.append(Group(str(primitive.get("material", "")),
                                sum(len(t) for t in triangles), len(faces)))
            triangles.append(faces + base)
            base += count

    if not positions:
        raise ModelFileError("the glTF has no triangle geometry")

    return ImportedMesh(
        positions=from_gltf(np.concatenate(positions), scale),
        indices=np.concatenate(triangles).astype(np.uint32),
        normals=from_gltf(np.concatenate(normals), 1.0) if have_normals else None,
        uvs=np.concatenate(uvs).astype(np.float32) if have_uvs else None,
        colors=np.concatenate(colors) if have_colors else None,
        groups=groups, source=str(path)).finish()


def _gltf_document(path: Path) -> tuple[dict, list[bytes]]:
    data = path.read_bytes()
    if data[:4] == b"glTF":
        _, version, total = struct.unpack_from("<III", data, 0)
        if version != 2:
            raise ModelFileError(f"glTF version {version} is not supported")
        gltf = None
        binary = b""
        at = 12
        while at + 8 <= min(total, len(data)):
            length, kind = struct.unpack_from("<II", data, at)
            chunk = data[at + 8:at + 8 + length]
            if kind == 0x4E4F534A:
                gltf = json.loads(chunk)
            elif kind == 0x004E4942:
                binary = chunk
            at += 8 + length + (-length % 4)
        if gltf is None:
            raise ModelFileError("the GLB has no JSON chunk")
        buffers = [binary]
    else:
        gltf = json.loads(data.decode("utf-8"))
        buffers = []

    resolved: list[bytes] = []
    for i, buffer in enumerate(gltf.get("buffers", [])):
        uri = buffer.get("uri")
        if uri is None:
            resolved.append(buffers[0] if buffers else b"")
        elif uri.startswith("data:"):
            import base64
            resolved.append(base64.b64decode(uri.split(",", 1)[1]))
        else:
            from urllib.parse import unquote
            resolved.append((path.parent / unquote(uri)).read_bytes())
        _ = i
    return gltf, resolved or buffers


def _gltf_nodes(gltf: dict):
    """Walk the default scene, yielding each node with its world transform."""
    nodes = gltf.get("nodes", [])
    scenes = gltf.get("scenes", [])
    roots = scenes[gltf.get("scene", 0)]["nodes"] if scenes else range(len(nodes))
    stack = [(int(i), np.eye(4)) for i in roots]
    seen: set[int] = set()
    while stack:
        index, parent = stack.pop()
        if index in seen or not 0 <= index < len(nodes):
            continue
        seen.add(index)
        transform = parent @ _gltf_local(nodes[index])
        yield index, transform
        for child in nodes[index].get("children", []):
            stack.append((int(child), transform))


def _gltf_local(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
    out = np.eye(4)
    if "rotation" in node:
        x, y, z, w = node["rotation"]
        out[:3, :3] = np.array([
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ])
    if "scale" in node:
        out[:3, :3] = out[:3, :3] @ np.diag(node["scale"])
    if "translation" in node:
        out[:3, 3] = node["translation"]
    return out


def _apply(transform: np.ndarray, points: np.ndarray,
           directional: bool = False) -> np.ndarray:
    rotation = transform[:3, :3]
    out = points.astype(np.float64) @ rotation.T
    if not directional:
        out = out + transform[:3, 3]
    return out.astype(np.float32)


def _gltf_accessor(gltf: dict, buffers: list[bytes], index: int) -> np.ndarray:
    accessor = gltf["accessors"][index]
    component = _GLTF_COMPONENTS.get(accessor["componentType"])
    if component is None:
        raise ModelFileError(f"unsupported glTF component type "
                           f"{accessor['componentType']}")
    width = _GLTF_ELEMENTS[accessor["type"]]
    count = accessor["count"]
    if "bufferView" not in accessor:
        return np.zeros((count, width) if width > 1 else count, dtype=np.float32)

    view = gltf["bufferViews"][accessor["bufferView"]]
    data = buffers[view.get("buffer", 0)]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    item = np.dtype(component).itemsize * width
    stride = view.get("byteStride") or item
    if stride == item:
        flat = np.frombuffer(data, dtype=component, count=count * width, offset=start)
        values = flat.reshape(count, width) if width > 1 else flat
    else:
        raw = np.frombuffer(data, dtype=np.uint8, count=stride * count, offset=start)
        block = raw.reshape(count, stride)[:, :item].copy()
        values = block.view(component).reshape(count, width)
        if width == 1:
            values = values.reshape(count)
    return np.array(values)


def _gltf_colors(gltf: dict, buffers: list[bytes], index: int,
                 count: int) -> np.ndarray:
    accessor = gltf["accessors"][index]
    raw = _gltf_accessor(gltf, buffers, index)
    if accessor["componentType"] == 5126:
        scaled = np.clip(raw, 0.0, 1.0) * 255.0
    elif accessor["componentType"] == 5123:
        scaled = raw.astype(np.float32) / 65535.0 * 255.0
    else:
        scaled = raw.astype(np.float32)
    out = np.full((count, 4), 255, dtype=np.uint8)
    out[:, :scaled.shape[1]] = scaled.astype(np.uint8)
    return out


# --------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------

_LOADERS = {"obj": load_obj, "ply": load_ply, "stl": load_stl,
            "glb": load_glb, "gltf": load_glb}

_DEFAULT_SCALE = {"obj": 1.0, "ply": 1.0, "stl": 1.0,
                  "glb": GLTF_SCALE, "gltf": GLTF_SCALE}


def load(path: str | Path, scale: float | None = None) -> ImportedMesh:
    """Read a model file, picking the reader from its extension.

    `scale` overrides the format's assumed units, in Unreal centimetres per
    file unit - useful when a modelling tool wrote metres into an OBJ.

    Anything that goes wrong comes back as a `ModelFileError` naming the file.
    A truncated GLB otherwise surfaces as a JSON decoding error, which tells
    the person who picked the file nothing they can act on.
    """
    path = Path(path)
    suffix = path.suffix.lower().lstrip(".")
    if suffix not in _LOADERS:
        raise ModelFileError(
            f"cannot read .{suffix} files - try OBJ, GLB, PLY or STL")
    factor = _DEFAULT_SCALE[suffix] if scale is None else scale
    try:
        return _LOADERS[suffix](path, factor)
    except ModelFileError:
        raise
    except OSError as exc:
        raise ModelFileError(f"{path.name} could not be read: {exc}") from exc
    except Exception as exc:
        raise ModelFileError(
            f"{path.name} is not a readable {suffix.upper()} file "
            f"({type(exc).__name__}: {exc})") from exc
