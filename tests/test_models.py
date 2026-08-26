"""Mesh parsing, exporting and rendering, against the real game install.

Run: python tests/test_models.py
Requires NBA Playgrounds to be installed (auto-detected).

Nothing here writes to the game folder, so unlike the mod-lifecycle suites this
one is safe to run with mods active.

The load-bearing check is the structural one: every cooked StaticMesh in the
game is parsed all the way through - sections, all four vertex buffers, all
five index buffers, distance-field markers, bounds, and the trailing material
table - and the parse has to finish on the last byte of the export. A layout
that is merely plausible does not land there.
"""

from __future__ import annotations

import json
import math
import os
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import (gamepath, material, mesh, meshexport, meshindex, render3d,
                   upackage, upak)

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def parse_every_mesh(archive: upak.PakArchive, entries: list[meshindex.MeshEntry]):
    """Parse every indexed mesh and check the geometry makes sense."""
    failures: list[str] = []
    problems: dict[str, str] = {}
    parsed_count = 0
    worst_weight = 0.0
    worst_normal = 0.0

    for entry in entries:
        try:
            parsed = mesh.parse_mesh(archive.read(entry.asset), entry.asset)
        except Exception as exc:
            failures.append(f"{entry.name}: {exc}")
            continue
        parsed_count += 1
        for lod in parsed.lods:
            if lod.triangle_count and int(lod.indices.max()) >= lod.vertex_count:
                problems.setdefault("index out of range", entry.name)
            covered = sum(s.num_triangles for s in lod.sections)
            if covered != lod.triangle_count:
                problems.setdefault("sections do not tile the index buffer", entry.name)
            for section in lod.sections:
                if section.material_index >= max(len(parsed.materials), 1):
                    problems.setdefault("material slot out of range", entry.name)
            if lod.vertex_count:
                lengths = np.linalg.norm(lod.normals, axis=1)
                worst_normal = max(worst_normal, float(np.abs(lengths - 1).max()))
            if lod.bone_weights is not None and lod.vertex_count:
                sums = lod.bone_weights.sum(axis=1)
                worst_weight = max(worst_weight, float(np.abs(sums - 1.0).max()))
            if lod.bone_indices is not None and len(parsed.bones):
                if int(lod.bone_indices.max()) >= len(parsed.bones):
                    problems.setdefault("bone index out of range", entry.name)

    check("every indexed mesh parses", not failures,
          f"{parsed_count} parsed" if not failures
          else f"{len(failures)} failed, first: {failures[0]}")
    check("indices, sections and slots are all in range", not problems,
          "; ".join(f"{k} ({v})" for k, v in problems.items()))
    check("normals are unit length", worst_normal < 0.05,
          f"worst deviation {worst_normal:.4f}")
    check("skin weights sum to one", worst_weight < 0.02,
          f"worst deviation {worst_weight:.4f}")


def static_chain_reaches_the_end(archive: upak.PakArchive,
                                 entries: list[meshindex.MeshEntry]):
    """Every StaticMesh must parse to exactly the last byte of its export."""
    checked = 0
    wrong: list[str] = []
    for entry in entries:
        if entry.kind != mesh.STATIC_MESH:
            continue
        data = archive.read(entry.asset)
        package = upackage.read_package(data)
        found = mesh.find_mesh_export(package)
        if found is None:
            wrong.append(f"{entry.name}: no mesh export")
            continue
        index, _ = found
        blob = package.export_blobs[index]
        names = package.name_list()
        reader = mesh._Reader(blob, mesh._properties_end(blob, names))
        mesh._skip_object_guid(reader)
        try:
            mesh._read_static_mesh(reader, names)
        except Exception as exc:
            wrong.append(f"{entry.name}: {exc}")
            continue
        checked += 1
        if reader.p != len(blob):
            wrong.append(f"{entry.name}: stopped {len(blob) - reader.p} bytes early")
    check("every static mesh parses to the end of its export", not wrong,
          f"{checked} meshes" if not wrong else f"{len(wrong)} wrong, first: {wrong[0]}")


def known_mesh(archive: upak.PakArchive, asset: str):
    """A mesh whose numbers can be checked against what the game shows."""
    parsed = mesh.parse_mesh(archive.read(asset), asset)
    check("a player head parses as a skeletal mesh",
          parsed.kind == mesh.SKELETAL_MESH, parsed.kind)
    check("it has two material slots, face and eyes", len(parsed.materials) == 2,
          ", ".join(s.name for s in parsed.materials))
    check("its sections use both slots",
          sorted({s.material_index for s in parsed.lod.sections}) == [0, 1])
    check("it is rigged to the shared player skeleton",
          len(parsed.bones) > 50 and parsed.bones[0].name == "Root",
          f"{len(parsed.bones)} bones, root {parsed.bones[0].name}")

    low = parsed.lod.positions.min(axis=0)
    high = parsed.lod.positions.max(axis=0)
    # A head is roughly a 30 cm cube, sitting near the top of a 2 m player.
    check("it is head-sized and at head height",
          15 < float(high[2] - low[2]) < 70 and 140 < float(high[2]) < 230,
          f"{float(high[2] - low[2]):.0f} cm tall, top at {float(high[2]):.0f} cm")
    return parsed


def bone_pose_matches_the_mesh(archive: upak.PakArchive, asset: str):
    """The reference pose has to land inside the body it deforms."""
    parsed = mesh.parse_mesh(archive.read(asset), asset)
    matrices = meshexport.global_bone_matrices(parsed.bones)
    positions = np.array([m[:3, 3] for m in matrices])
    lod = parsed.lod

    inside = (positions.min(axis=0) >= lod.positions.min(axis=0) - 10).all() and \
             (positions.max(axis=0) <= lod.positions.max(axis=0) + 10).all()
    check("every bone sits inside the mesh it deforms", bool(inside),
          f"bones {positions.min(axis=0).round(0)}..{positions.max(axis=0).round(0)}, "
          f"mesh {lod.positions.min(axis=0).round(0)}..{lod.positions.max(axis=0).round(0)}")

    dominant = lod.bone_indices[np.arange(lod.vertex_count),
                                lod.bone_weights.argmax(axis=1)]
    distance = np.linalg.norm(lod.positions - positions[dominant], axis=1)
    check("vertices sit near the bone that drives them",
          float(np.median(distance)) < 30.0,
          f"median {float(np.median(distance)):.1f} cm, max {float(distance.max()):.1f} cm")


def materials_resolve(manager_read, archive: upak.PakArchive,
                      entries: list[meshindex.MeshEntry]):
    """Material slots should lead to textures that are really in the paks."""
    names = set(archive.names())
    lowercase = {n.lower(): n for n in names}

    def read(path: str) -> bytes:
        resolved = names and (path if path in names else lowercase.get(path.lower(), ""))
        if not resolved:
            raise KeyError(path)
        return archive.read(resolved)

    resolved = 0
    slots = 0
    for entry in entries:
        parsed = mesh.parse_mesh(archive.read(entry.asset), entry.asset)
        for slot in range(len(parsed.materials)):
            slots += 1
            asset = parsed.materials[slot].asset
            if not asset:
                continue
            texture = material.base_colour_texture(read, material.package_to_asset(asset))
            if texture and (texture in names or texture.lower() in lowercase):
                resolved += 1
    share = resolved / max(slots, 1)
    check("most material slots resolve to a base colour texture", share > 0.6,
          f"{resolved} of {slots} slots ({share:.0%})")
    _ = manager_read


# --------------------------------------------------------------------------
# export
# --------------------------------------------------------------------------

def read_obj(path: Path) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    positions, normals, faces = [], [], []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("v "):
            positions.append([float(v) for v in line.split()[1:4]])
        elif line.startswith("vn "):
            normals.append([float(v) for v in line.split()[1:4]])
        elif line.startswith("f "):
            faces.append([int(c.split("/")[0]) - 1 for c in line.split()[1:4]])
    return np.array(positions), np.array(normals), np.array(faces)


def read_ply(path: Path) -> tuple[int, int]:
    with open(path, "rb") as fh:
        vertices = faces = 0
        while True:
            line = fh.readline().decode("ascii").strip()
            if line.startswith("element vertex"):
                vertices = int(line.split()[-1])
            elif line.startswith("element face"):
                faces = int(line.split()[-1])
            elif line == "end_header" or not line:
                break
    return vertices, faces


def read_glb(path: Path) -> tuple[dict, bytes]:
    data = path.read_bytes()
    magic, version, total = struct.unpack_from("<III", data, 0)
    assert magic == 0x46546C67 and version == 2 and total == len(data), "bad GLB header"
    json_length, json_type = struct.unpack_from("<II", data, 12)
    assert json_type == 0x4E4F534A, "first GLB chunk is not JSON"
    gltf = json.loads(data[20:20 + json_length])
    binary_length, binary_type = struct.unpack_from("<II", data, 20 + json_length)
    assert binary_type == 0x004E4942, "second GLB chunk is not BIN"
    start = 28 + json_length
    return gltf, data[start:start + binary_length]


def glb_accessor(gltf: dict, binary: bytes, index: int) -> np.ndarray:
    accessor = gltf["accessors"][index]
    view = gltf["bufferViews"][accessor["bufferView"]]
    dtype = {5126: "<f4", 5125: "<u4", 5123: "<u2", 5121: "u1"}[accessor["componentType"]]
    count = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[accessor["type"]]
    flat = np.frombuffer(binary, dtype=dtype, count=accessor["count"] * count,
                         offset=view.get("byteOffset", 0))
    return flat.reshape(accessor["count"], count) if count > 1 else flat


def exports_round_trip(archive: upak.PakArchive, asset: str, folder: Path):
    parsed = mesh.parse_mesh(archive.read(asset), asset)
    lod = parsed.lod

    written = meshexport.export_mesh(parsed, folder / "model.obj")
    check("OBJ brings its material library with it",
          {p.suffix for p in written} == {".obj", ".mtl"},
          ", ".join(p.name for p in written))
    positions, normals, faces = read_obj(folder / "model.obj")
    check("OBJ has every vertex and triangle",
          len(positions) == lod.vertex_count and len(faces) == lod.triangle_count,
          f"{len(positions)} verts, {len(faces)} tris")
    check("OBJ mirrors Y into a right-handed frame",
          np.allclose(positions[:, 1], -lod.positions[:, 1], atol=1e-3))
    face_normals = np.cross(positions[faces[:, 1]] - positions[faces[:, 0]],
                            positions[faces[:, 2]] - positions[faces[:, 0]])
    agree = (face_normals * normals[faces].mean(axis=1)).sum(axis=1) > 0
    check("OBJ triangles wind the way their normals point", agree.mean() > 0.98,
          f"{agree.mean():.1%} of faces")

    meshexport.export_mesh(parsed, folder / "model.ply")
    vertices, ply_faces = read_ply(folder / "model.ply")
    check("PLY declares every vertex and triangle",
          vertices == lod.vertex_count and ply_faces == lod.triangle_count,
          f"{vertices} verts, {ply_faces} faces")

    meshexport.export_mesh(parsed, folder / "model.stl")
    with open(folder / "model.stl", "rb") as fh:
        fh.seek(80)
        stl_faces = struct.unpack("<I", fh.read(4))[0]
    expected = 84 + stl_faces * 50
    check("STL has one facet per triangle and no bytes to spare",
          stl_faces == lod.triangle_count
          and (folder / "model.stl").stat().st_size == expected,
          f"{stl_faces} facets")

    meshexport.export_mesh(parsed, folder / "model.glb")
    gltf, binary = read_glb(folder / "model.glb")
    primitives = gltf["meshes"][0]["primitives"]
    check("GLB has one primitive per section",
          len(primitives) == len(lod.sections), f"{len(primitives)} primitives")
    total = sum(gltf["accessors"][p["indices"]]["count"] for p in primitives)
    check("GLB indices account for every triangle", total == lod.triangle_count * 3,
          f"{total} indices")
    glb_positions = glb_accessor(gltf, binary, primitives[0]["attributes"]["POSITION"])
    check("GLB is Y-up and in metres",
          np.allclose(glb_positions[:, 1], lod.positions[:, 2] / 100.0, atol=1e-4)
          and np.allclose(glb_positions[:, 2], lod.positions[:, 1] / 100.0, atol=1e-4))
    return gltf, binary


def glb_skin_is_a_bind_pose(gltf: dict, binary: bytes, parsed: mesh.MeshAsset):
    """Bind pose means joint transform times inverse bind is the identity."""
    skin = gltf["skins"][0]
    inverse_bind = glb_accessor(gltf, binary, skin["inverseBindMatrices"])
    inverse_bind = inverse_bind.reshape(-1, 4, 4)
    nodes = gltf["nodes"]
    parents: dict[int, int] = {}
    for i, node in enumerate(nodes):
        for child in node.get("children", []):
            parents[child] = i

    def global_matrix(index: int) -> np.ndarray:
        node = nodes[index]
        local = (np.array(node["matrix"], dtype=np.float64).reshape(4, 4).T
                 if "matrix" in node else np.eye(4))
        parent = parents.get(index)
        return global_matrix(parent) @ local if parent is not None else local

    worst = 0.0
    for slot, joint in enumerate(skin["joints"]):
        product = global_matrix(joint) @ inverse_bind[slot].T
        worst = max(worst, float(np.abs(product - np.eye(4)).max()))
    check("GLB joints and inverse bind matrices agree", worst < 1e-4,
          f"worst error {worst:.2e}")
    check("GLB carries one joint per bone",
          len(skin["joints"]) == len(parsed.bones),
          f"{len(skin['joints'])} joints, {len(parsed.bones)} bones")

    weights = glb_accessor(gltf, binary,
                           gltf["meshes"][0]["primitives"][0]["attributes"]["WEIGHTS_0"])
    sums = weights.sum(axis=1)
    check("GLB skin weights are normalised",
          float(np.abs(sums - 1.0).max()) < 1e-3,
          f"worst {float(np.abs(sums - 1.0).max()):.2e}")


# --------------------------------------------------------------------------
# rendering
# --------------------------------------------------------------------------

def renderer_draws_the_mesh(archive: upak.PakArchive, asset: str):
    parsed = mesh.parse_mesh(archive.read(asset), asset)
    lod = parsed.lod
    scene = render3d.Scene(positions=lod.positions, indices=lod.indices,
                           normals=lod.normals)
    camera = render3d.Camera()
    camera.frame_box(lod.positions.min(axis=0), lod.positions.max(axis=0), 4 / 3)
    options = render3d.RenderOptions(shading=render3d.SHADED, supersample=1)
    frame = render3d.render(scene, camera, 240, 180, options)

    check("a render is the size that was asked for", frame.shape == (180, 240, 3),
          str(frame.shape))
    background = np.array(options.background, dtype=np.uint8)
    drawn = (frame != background).any(axis=2)
    check("framing puts the model on screen", 0.05 < drawn.mean() < 0.95,
          f"{drawn.mean():.1%} of pixels covered")

    # Orbiting a quarter turn has to change what is on screen.
    turned = camera.clone()
    turned.orbit(math.pi / 2, 0.0)
    other = render3d.render(scene, turned, 240, 180, options)
    check("orbiting changes the picture", not np.array_equal(frame, other))


def depth_test_orders_by_distance():
    """Two quads, one behind the other: the near one has to win every pixel."""
    # Both quads lie in the XZ plane, facing a camera that looks along +Y.
    near = np.array([[-10, 0, -10], [10, 0, -10], [10, 0, 10], [-10, 0, 10]],
                    dtype=np.float32)
    far = near.copy()
    far[:, 1] += 40                      # pushed away along the view axis
    positions = np.concatenate([near, far])
    indices = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.uint32)
    colors = np.zeros((8, 4), dtype=np.uint8)
    colors[:4] = (255, 0, 0, 255)
    colors[4:] = (0, 0, 255, 255)
    normals = np.tile(np.array([0, -1, 0], dtype=np.float32), (8, 1))

    scene = render3d.Scene(positions=positions, indices=indices, normals=normals,
                           colors=colors)
    camera = render3d.Camera(target=np.zeros(3), distance=120.0,
                             yaw=math.radians(270.0), pitch=0.0)
    options = render3d.RenderOptions(shading=render3d.SHADED, supersample=1,
                                     vertex_colors=True)
    frame = render3d.render(scene, camera, 120, 120, options)
    middle = frame[60, 60].astype(int)
    check("the nearer surface wins the depth test",
          middle[0] > middle[2], f"pixel {tuple(middle)}")

    behind = render3d.Camera(target=np.zeros(3), distance=120.0,
                             yaw=math.radians(90.0), pitch=0.0)
    flipped = render3d.render(scene, behind, 120, 120, options)
    middle = flipped[60, 60].astype(int)
    check("seen from the other side the other surface wins",
          middle[2] > middle[0], f"pixel {tuple(middle)}")


def clipping_survives_the_camera_inside_the_mesh(archive: upak.PakArchive, asset: str):
    """Zooming inside a model must not crash or blank the view."""
    parsed = mesh.parse_mesh(archive.read(asset), asset)
    lod = parsed.lod
    scene = render3d.Scene(positions=lod.positions, indices=lod.indices,
                           normals=lod.normals)
    centre = (lod.positions.min(axis=0) + lod.positions.max(axis=0)) / 2
    camera = render3d.Camera(target=centre.astype(np.float64), distance=1.0)
    options = render3d.RenderOptions(shading=render3d.SHADED, supersample=1)
    frame = render3d.render(scene, camera, 160, 120, options)
    background = np.array(options.background, dtype=np.uint8)
    drawn = (frame != background).any(axis=2)
    check("the view still draws with the camera inside the model",
          drawn.mean() > 0.5, f"{drawn.mean():.1%} of pixels covered")


# --------------------------------------------------------------------------
# index
# --------------------------------------------------------------------------

def index_is_consistent(archive: upak.PakArchive, entries: list[meshindex.MeshEntry]):
    check("the index found meshes of both kinds",
          any(e.kind == mesh.STATIC_MESH for e in entries)
          and any(e.kind == mesh.SKELETAL_MESH for e in entries),
          f"{sum(1 for e in entries if e.kind == mesh.STATIC_MESH)} static, "
          f"{sum(1 for e in entries if e.kind == mesh.SKELETAL_MESH)} skeletal")
    check("every indexed mesh has geometry",
          all(e.triangles > 0 and e.vertices > 0 for e in entries))
    check("only skeletal meshes have bones",
          all((e.bones > 0) == (e.kind == mesh.SKELETAL_MESH) for e in entries))
    check("player heads are indexed under Player Models",
          any(e.category == "Player Models" and e.name.endswith("_Head")
              for e in entries))

    sample = entries[0]
    again = meshindex.describe(archive.read(sample.asset), sample.asset, sample.size)
    check("re-describing an asset gives the same row", again == sample,
          f"{sample.name}")


# --------------------------------------------------------------------------

HEAD = ("NBAPlaygrounds/Content/Characters/Models/Players/"
        "084_Gordon_Hayward/084_Gordon_Hayward_Head.uasset")
BODY = ("NBAPlaygrounds/Content/Characters/Models/Bodies/"
        "Body_Type_01/Tall_Strong_V2.uasset")


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2
    print(f"game root: {root}\n")

    pak_paths = gamepath.pak_files(root)
    archive = upak.PakArchive(pak_paths)

    print("indexing meshes")
    entries = meshindex.get_index(pak_paths, archive)
    print(f"  {len(entries)} meshes\n")
    index_is_consistent(archive, entries)

    print("\nparsing every mesh in the game")
    parse_every_mesh(archive, entries)

    print("\nstatic mesh structure")
    static_chain_reaches_the_end(archive, entries)

    print("\na known mesh")
    parsed = known_mesh(archive, HEAD)

    print("\nreference skeleton")
    bone_pose_matches_the_mesh(archive, BODY)

    print("\nmaterials")
    materials_resolve(None, archive, entries[:120])

    print("\nexport round trips")
    with tempfile.TemporaryDirectory() as folder:
        gltf, binary = exports_round_trip(archive, HEAD, Path(folder))
        glb_skin_is_a_bind_pose(gltf, binary, parsed)

    print("\nrendering")
    renderer_draws_the_mesh(archive, HEAD)
    depth_test_orders_by_distance()
    clipping_survives_the_camera_inside_the_mesh(archive, HEAD)

    archive.close()

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
