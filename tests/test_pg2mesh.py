"""NBA Playgrounds 2 models: parsing, texturing, exporting, replacing.

Run: python tests/test_pg2mesh.py
Needs the NBA Playgrounds 2 install (auto-detected), which is only read. No mod
manager is built and all output goes to a temporary folder (set NBAPG_TEST_TMP
to choose where).

Coverage: every mesh in the game is parsed to the last byte of its export and
has its normal encoding checked; the geometry itself is checked on every 12th; every 5th static mesh, and every one
that is unusual, is taken apart and written back.
"""

from __future__ import annotations

import collections
import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import (mesh, meshexport, meshimport, pg2, pg2media, pg2mesh, pg2pkg,
                   render3d, upak)

FAILURES: list[str] = []
BALL = "Enviroment/Balls/Basketball_Ball_01/Basketball_Ball_01"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def as_imported(parsed: mesh.MeshAsset) -> meshimport.ImportedMesh:
    """A parsed game mesh dressed up as though it had come from a file."""
    lod = parsed.lod
    names = [slot.slot_name for slot in parsed.materials]
    unique = len({n.strip().lower() for n in names}) == len(names)
    groups = [meshimport.Group(
        names[s.material_index] if unique and s.material_index < len(names)
        else str(s.material_index), s.first_triangle, s.num_triangles)
        for s in lod.sections]
    return meshimport.ImportedMesh(
        positions=lod.positions, indices=lod.indices, normals=lod.normals,
        uvs=lod.uvs[0] if lod.uvs else None, colors=lod.colors, groups=groups).finish()


def soup(positions, indices) -> np.ndarray:
    corners = positions[indices.astype(np.int64)].reshape(-1, 9)
    return corners[np.lexsort(np.round(corners, 2).T[::-1])]


# --------------------------------------------------------------------------

def from_patch(archive, path: str) -> bool:
    return archive.files[path + ".uexp"][0].endswith("_P.pak")


def normals_are_decoded_right(archive, entries) -> None:
    """Both normal encodings: the wrong one gives vectors of the wrong length."""
    real, seen = pg2mesh._frames, []

    def spy(raw, count, high):
        unsigned = pg2mesh._is_unsigned(raw, high)
        rows = np.frombuffer(raw, "u1" if unsigned else "i1").reshape(count, 8)
        rows = rows / 127.5 - 1 if unsigned else rows / 127.0
        length = np.linalg.norm(rows[:, 4:7], axis=1)
        seen.append((unsigned, float(np.abs(length - 1).mean())))
        return real(raw, count, high)

    pg2mesh._frames = spy
    old, wrong = [], []
    try:
        for entry in entries:
            seen.clear()
            pg2mesh.load_mesh(archive, entry.asset)
            if any(u for u, _ in seen):
                old.append(entry.asset)
            if any(off > 0.02 for _, off in seen):
                wrong.append(entry.asset)
    finally:
        pg2mesh._frames = real
    check("normals of every mesh come out unit length", not wrong,
          f"{len(entries) - len(wrong)}/{len(entries)} {wrong[:3]}")
    check("the old encoding is found on exactly the meshes the patch left alone",
          set(old) == {e.asset for e in entries if not from_patch(archive, e.asset)},
          f"{len(old)} meshes")


def geometry_is_sane(archive, entries) -> None:
    problems = collections.Counter()
    checked = 0
    agree = total = 0
    for entry in entries[::12]:
        parsed = pg2mesh.load_mesh(archive, entry.asset)
        checked += 1
        for lod in parsed.lods:
            if not np.isfinite(lod.positions).all():
                problems["positions not finite"] += 1
            if sum(s.num_triangles for s in lod.sections) != lod.triangle_count:
                problems["sections do not cover the triangles"] += 1
            if any(s.material_index >= len(parsed.materials) for s in lod.sections):
                problems["a section names a missing slot"] += 1
            if lod.bone_weights is not None \
                    and np.abs(lod.bone_weights.sum(axis=1) - 1).max() > 0.01:
                problems["skin weights do not sum to one"] += 1
            # A wrong byte layout or normal encoding would show up here: the
            # stored normals have to agree with the triangles themselves.
            corners = lod.positions[lod.indices.astype(np.int64)]
            face = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
            size = np.linalg.norm(face, axis=1)
            keep = size > 1e-3
            stored = lod.normals[lod.indices.astype(np.int64)].mean(axis=1)[keep]
            dots = np.abs((face[keep] / size[keep, None] * stored).sum(axis=1))
            agree += int((dots > 0.5).sum())
            total += int(keep.sum())
    check("sampled geometry is coherent", not problems, f"{checked} meshes {dict(problems)}")
    check("stored normals agree with the faces", agree / total > 0.97, f"{agree / total:.2%}")


def rebuild_round_trip(archive, entries) -> None:
    statics = [e for e in entries if e.kind == mesh.STATIC_MESH]
    chosen = {e.asset: e for e in statics[::5]}
    for e in statics:                          # and everything out of the ordinary
        if e.lods > 1 or e.asset + ".ubulk" in archive.files or e.materials > 8 \
                or e.vertices > 65535 or not from_patch(archive, e.asset):
            chosen[e.asset] = e
    problems: dict[str, str] = {}
    worst, same_sign, signs = 0.0, 0, 0
    for path in chosen:
        uasset, uexp, _ = pg2media.read_split(archive, path)
        before_pkg = pg2.read_package_420(uasset, uexp)
        before = pg2mesh.parse_package(before_pkg, path)
        try:
            files, _report = pg2mesh.build_static_mesh(uasset, uexp, as_imported(before))
        except Exception as exc:
            problems.setdefault(f"failed: {exc}", path)
            continue
        after_pkg = pg2.read_package_420(files[".uasset"], files[".uexp"])
        after = pg2mesh.parse_package(after_pkg, path)
        old, new = before.lod, after.lod
        for label, same in (
                ("positions", np.array_equal(old.positions, new.positions)),
                ("indices", np.array_equal(old.indices, new.indices)),
                ("UVs", not old.uvs or np.array_equal(old.uvs[0], new.uvs[0])),
                ("UV set count", max(old.uv_count, 1) == new.uv_count),
                ("sections", [(s.material_index, s.num_triangles) for s in old.sections]
                 == [(s.material_index, s.num_triangles) for s in new.sections]),
                ("colours", (old.colors is None) == (new.colors is None)
                 and (old.colors is None or np.array_equal(old.colors, new.colors))),
                ("materials", before.materials == after.materials),
                ("names", before_pkg.names == after_pkg.names)):
            if not same:
                problems.setdefault(label + " changed", path)
        index = next(i for i, e in enumerate(before_pkg.exports)
                     if before_pkg.class_of(e) == mesh.STATIC_MESH)
        for i in range(index):
            if before_pkg.export_blob(i) != after_pkg.export_blob(i):
                problems.setdefault("another export changed", path)
        length = np.linalg.norm(old.normals, axis=1) > 0.5
        if length.any():
            worst = max(worst, float(np.abs(new.normals - old.normals)[length].max()))
    check("static meshes rebuild unchanged", not problems, f"{len(chosen)} meshes {problems}")
    check("normals survive repacking", worst < 0.03, f"worst drift {worst:.4f}")


def replacing(archive, tmp: Path) -> None:
    parsed = pg2mesh.load_mesh(archive, BALL)
    uasset, uexp, _ = pg2media.read_split(archive, BALL)

    model = as_imported(parsed)
    model.positions = model.positions * 2.0
    files, report = pg2mesh.build_static_mesh(uasset, uexp, model)
    after = pg2mesh.parse_mesh(files[".uasset"], files[".uexp"], BALL)
    check("a doubled ball comes back doubled, bounds included",
          np.allclose(after.lod.positions, parsed.lod.positions * 2)
          and np.allclose(after.bounds_extent, np.ptp(model.positions, axis=0) / 2, rtol=1e-3),
          report.summary)
    pkg = pg2.read_package_420(files[".uasset"], files[".uexp"])
    index = next(i for i, e in enumerate(pkg.exports) if pkg.class_of(e) == mesh.STATIC_MESH)
    culling = pg2.read_properties(pkg, index)["ExtendedBounds"]["SphereRadius"]
    check("the culling bounds follow", abs(culling - np.linalg.norm(
        model.positions - after.bounds_origin, axis=1).max()) < 0.1, f"{culling:.2f}")

    cube = tmp / "cube.obj"
    v = [(x, y, z) for x in (-9, 9) for y in (-9, 9) for z in (-9, 9)]
    f = [(1, 2, 4, 3), (5, 7, 8, 6), (1, 5, 6, 2), (3, 4, 8, 7), (1, 3, 7, 5), (2, 6, 8, 4)]
    cube.write_text("".join(f"v {x} {y} {z}\n" for x, y, z in v)
                    + "".join("f " + " ".join(map(str, q)) + "\n" for q in f))
    files, report = pg2mesh.replace_static_mesh(archive, BALL, cube)
    made = pg2mesh.parse_mesh(files[".uasset"], files[".uexp"], BALL)
    check("an OBJ cube replaces the ball", made.triangle_count == 12
          and made.lod.uv_count == parsed.lod.uv_count, report.summary)

    pak = tmp / "check_P.pak"
    pg2pkg.write_pak(pak, {BALL + ext: data for ext, data in files.items()})
    with upak.PakArchive([str(pak)]) as made_pak:
        back = {ext: made_pak.read(pg2pkg.pak_path(BALL + ext)[len(made_pak.mount):])
                for ext in files}
    check("it survives a trip through a pak", back == files)

    head = "Characters/Models/Players/001_Allen_Iverson/001_Allen_Iverson_Head"
    try:
        pg2mesh.replace_static_mesh(archive, head, cube)
        check("a skeletal mesh is refused", False)
    except pg2mesh.BuildError as exc:
        check("a skeletal mesh is refused", True, str(exc))


def materials_survive_obj(archive, entries, tmp: Path) -> None:
    """Export to OBJ and import back: every triangle keeps its material."""
    checked, wrong = 0, []
    for entry in entries:
        if entry.kind != mesh.STATIC_MESH or not 2 <= entry.materials <= 6 \
                or not 200 < entry.triangles < 3000 or checked == 25:
            continue
        checked += 1
        before = pg2mesh.load_mesh(archive, entry.asset)
        out = tmp / "slots.obj"
        pg2mesh.export_mesh(archive, entry.asset, out, with_texture=False)
        files, _ = pg2mesh.replace_static_mesh(archive, entry.asset, out)
        after = pg2mesh.parse_mesh(files[".uasset"], files[".uexp"])
        worn = [[(m.materials[s.material_index].name, s.num_triangles)
                 for s in m.lod.sections if s.num_triangles] for m in (before, after)]
        if worn[0] != worn[1]:
            wrong.append(entry.asset)
    check("materials survive an OBJ round trip", checked == 25 and not wrong,
          f"{checked - len(wrong)}/{checked} {wrong[:3]}")


def exporting(archive, tmp: Path) -> None:
    for path in (BALL, "Characters/Models/Npc/Seoul/NPC_04/NPC_04_Seoul_Skeletal"):
        parsed = pg2mesh.load_mesh(archive, path)
        want = soup(parsed.lod.positions, parsed.lod.drawn_indices)
        for ext in meshexport.FORMATS:
            out = tmp / f"{parsed.name}.{ext}"
            written = pg2mesh.export_mesh(archive, path, out)
            loaded = meshimport.load(out)
            got = soup(loaded.positions, loaded.indices)
            check(f"{parsed.name}.{ext} holds the same triangles",
                  got.shape == want.shape and np.abs(
                      np.sort(got, axis=0) - np.sort(want, axis=0)).max() < 0.05,
                  f"{len(got)} triangles, {len(written)} file(s)")
    glb = (tmp / "NPC_04_Seoul_Skeletal.glb").read_bytes()
    check("a skeletal GLB carries its skeleton and texture",
          b'"skins"' in glb and b'"JOINTS_0"' in glb and b"\x89PNG" in glb)


def textures(archive, entries) -> None:
    found = wanted = 0
    for entry in entries[::25]:
        for slot in pg2mesh.load_mesh(archive, entry.asset).materials:
            if slot.asset.startswith("/Game/"):
                wanted += 1
                found += bool(pg2mesh.base_colour_texture(archive, slot.asset))
    check("most materials lead to a colour texture", found / wanted > 0.75, f"{found}/{wanted}")
    parsed = pg2mesh.load_mesh(archive, BALL)
    image = pg2mesh.slot_texture(archive, parsed)
    red, _green, blue = np.asarray(image.convert("RGB")).reshape(-1, 3).mean(axis=0)
    check("the ball's texture is orange", red > 1.5 * blue, f"{image.size}")
    scene = pg2mesh.build_scene(archive, parsed)
    camera = render3d.Camera()
    camera.frame_box(scene.positions.min(axis=0), scene.positions.max(axis=0))
    frame = render3d.render(scene, camera, 200, 200).astype(int)
    drawn = np.abs(frame - render3d.RenderOptions().background).sum(axis=2) > 12
    # A circle fills pi/4 of the square around it.
    rows, columns = np.nonzero(drawn)
    box = (np.ptp(rows) + 1) * (np.ptp(columns) + 1)
    check("the ball renders as a textured disc", abs(drawn.sum() / box - np.pi / 4) < 0.04
          and frame[drawn][:, 0].mean() > 1.5 * frame[drawn][:, 2].mean(),
          f"{drawn.sum() / box:.3f} of its box")


def main() -> int:
    root = pg2.resolve_pg2_root()
    if root is None:
        print("NBA Playgrounds 2 not found; cannot run verification.")
        return 2
    archive = pg2.PG2Archive(root)
    tmp = Path(tempfile.mkdtemp(prefix="pg2mesh_", dir=os.environ.get("NBAPG_TEST_TMP")))
    try:
        print("\nlisting every mesh")
        paths = pg2media.paths_of_class(archive, mesh.MESH_CLASSES)
        cache = tmp / "meshes.json"
        entries = pg2mesh.get_index(archive, cache)
        check("every mesh in the paks parses to its last byte",
              len(entries) == len(paths) > 3100, f"{len(entries)} of {len(paths)}")
        print("      ", dict(collections.Counter(e.kind for e in entries)),
              dict(collections.Counter(e.category for e in entries)))
        check("the cached index reads back the same",
              cache.is_file() and pg2mesh.get_index(archive, cache) == entries)
        normals_are_decoded_right(archive, entries)
        geometry_is_sane(archive, entries)
        print("\ntextures")
        textures(archive, entries)
        print("\nexporting")
        exporting(archive, tmp)
        print("\nreplacing")
        rebuild_round_trip(archive, entries)
        materials_survive_obj(archive, entries, tmp)
        replacing(archive, tmp)
    finally:
        archive.close()
        shutil.rmtree(tmp, ignore_errors=True)

    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed: {FAILURES}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
