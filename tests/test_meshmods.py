"""Reading replacement models, rebuilding static meshes, and the mod lifecycle.

Run: python tests/test_meshmods.py
Requires NBA Playgrounds to be installed (auto-detected).

Like `test_recovery`, this suite runs against its own private mod store -
LOCALAPPDATA is redirected before anything is imported - and writes its
override pak under a test-only name, so a real install's mods are never
touched.

The check that carries the most weight is the rebuild round trip: every static
mesh in the game is taken apart, written back around its own geometry, and
parsed again. Positions, indices, UVs, section slots and section sizes all have
to come back identical. A writer that produces a file which merely parses would
not survive that.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

import numpy as np

_STORE = tempfile.mkdtemp(prefix="nbapg_meshmod_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import (gamepath, mesh, meshbuild, meshexport, meshimport, meshindex,
                   modmanager, upak)

FAILURES: list[str] = []

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZMeshSelfTest_P.pak"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def _real_pak_state(root) -> tuple:
    path = gamepath.mod_pak_path(root)
    return (path.exists(), path.stat().st_size if path.exists() else 0)


def as_imported(parsed: mesh.MeshAsset) -> meshimport.ImportedMesh:
    """A parsed game mesh dressed up as though it had come from a file."""
    lod = parsed.lod
    names = [slot.slot_name for slot in parsed.materials]
    groups = [meshimport.Group(
        names[s.material_index] if s.material_index < len(names)
        else str(s.material_index), s.first_triangle, s.num_triangles)
        for s in lod.sections]
    return meshimport.ImportedMesh(
        positions=lod.positions, indices=lod.indices, normals=lod.normals,
        uvs=lod.uvs[0] if lod.uvs else None, colors=lod.colors,
        groups=groups).finish()


# --------------------------------------------------------------------------
# rebuilding
# --------------------------------------------------------------------------

def rebuild_round_trip(archive: upak.PakArchive, entries: list[meshindex.MeshEntry]):
    """Every static mesh, rebuilt around its own geometry, must come back."""
    problems: dict[str, str] = {}
    checked = 0
    worst_normal = 0.0

    for entry in entries:
        if entry.kind != mesh.STATIC_MESH:
            continue
        data = archive.read(entry.asset)
        before = mesh.parse_mesh(data, entry.asset)
        try:
            rebuilt, _report = meshbuild.build_static_mesh(data, as_imported(before))
            after = mesh.parse_mesh(rebuilt, entry.asset)
        except Exception as exc:
            problems.setdefault(f"rebuild failed: {exc}", entry.name)
            continue
        checked += 1
        old, new = before.lod, after.lod
        if not np.array_equal(new.positions, old.positions):
            problems.setdefault("positions changed", entry.name)
        if not np.array_equal(new.indices, old.indices):
            problems.setdefault("indices changed", entry.name)
        if old.uvs and not np.array_equal(new.uvs[0], old.uvs[0]):
            problems.setdefault("UVs changed", entry.name)
        if new.uv_count != old.uv_count:
            problems.setdefault("UV channel count changed", entry.name)
        if ([s.material_index for s in new.sections]
                != [s.material_index for s in old.sections]):
            problems.setdefault("section material slots changed", entry.name)
        if ([s.num_triangles for s in new.sections]
                != [s.num_triangles for s in old.sections]):
            problems.setdefault("section sizes changed", entry.name)
        if (old.colors is None) != (new.colors is None):
            problems.setdefault("vertex colours appeared or vanished", entry.name)
        if len(after.materials) != len(before.materials):
            problems.setdefault("material table changed", entry.name)
        worst_normal = max(worst_normal,
                           float(np.abs(new.normals - old.normals).max()))

    check("every static mesh rebuilds unchanged", not problems,
          f"{checked} meshes" if not problems
          else "; ".join(f"{k} ({v})" for k, v in problems.items()))
    # Normals survive a trip through FPackedNormal's single byte per axis.
    check("normals survive repacking", worst_normal < 0.02,
          f"worst drift {worst_normal:.4f}")


def rebuild_respects_new_geometry(archive: upak.PakArchive, asset: str):
    data = archive.read(asset)
    before = mesh.parse_mesh(data, asset)
    imported = as_imported(before)
    imported.positions = imported.positions * 2.0

    rebuilt, report = meshbuild.build_static_mesh(data, imported)
    after = mesh.parse_mesh(rebuilt, asset)
    check("a scaled replacement comes back scaled",
          np.allclose(after.lod.positions, before.lod.positions * 2.0, atol=1e-3))
    check("the render bounds grow with it",
          np.allclose(np.array(after.bounds_extent),
                      np.array(before.bounds_extent) * 2.0, rtol=1e-3, atol=1e-2),
          f"{np.round(after.bounds_extent, 1)} vs "
          f"{np.round(np.array(before.bounds_extent) * 2, 1)}")
    check("the rebuild reports what it wrote",
          report.vertices == before.vertex_count
          and report.triangles == before.triangle_count, report.summary)

    # Half the triangles: the section table has to follow.
    half = as_imported(before)
    keep = half.triangle_count // 2
    half.indices = half.indices[:keep]
    half.groups = [meshimport.Group("", 0, keep)]
    rebuilt, _ = meshbuild.build_static_mesh(data, half.finish())
    trimmed = mesh.parse_mesh(rebuilt, asset)
    check("a smaller replacement gets a smaller section table",
          trimmed.lod.triangle_count == keep
          and sum(s.num_triangles for s in trimmed.lod.sections) == keep,
          f"{trimmed.lod.triangle_count} triangles in "
          f"{len(trimmed.lod.sections)} section(s)")


def skeletal_meshes_are_refused(archive: upak.PakArchive, asset: str):
    data = archive.read(asset)
    parsed = mesh.parse_mesh(data, asset)
    try:
        meshbuild.build_static_mesh(data, as_imported(parsed))
    except meshbuild.BuildError as exc:
        check("rebuilding a skeletal mesh is refused, with a reason",
              "StaticMesh" in str(exc), str(exc))
        return
    check("rebuilding a skeletal mesh is refused, with a reason", False,
          "it was allowed")


def tangents_are_orthogonal():
    """A tangent frame the engine can use is orthogonal and unit length."""
    positions = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [10, 10, 0]],
                         dtype=np.float32)
    normals = np.tile(np.array([0, 0, 1], dtype=np.float32), (4, 1))
    uvs = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], dtype=np.float32)
    indices = np.array([[0, 1, 2], [1, 3, 2]], dtype=np.uint32)

    tangents, sign = meshbuild.compute_tangents(positions, normals, uvs, indices)
    check("tangents come back unit length",
          np.allclose(np.linalg.norm(tangents, axis=1), 1.0, atol=1e-4))
    check("tangents are perpendicular to the normals",
          float(np.abs((tangents * normals).sum(axis=1)).max()) < 1e-4)
    check("the bitangent sign is one or minus one",
          set(np.unique(sign).tolist()) <= {-1.0, 1.0})

    # A mesh with no UV area at all still has to produce a usable frame.
    flat_uvs = np.zeros((4, 2), dtype=np.float32)
    tangents, _ = meshbuild.compute_tangents(positions, normals, flat_uvs, indices)
    check("degenerate UVs still give a usable tangent frame",
          np.allclose(np.linalg.norm(tangents, axis=1), 1.0, atol=1e-4)
          and float(np.abs((tangents * normals).sum(axis=1)).max()) < 1e-4)


def packing_matches_the_shipped_encoding():
    values = np.array([[1.0, 0.0, -1.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    packed = meshbuild.pack_normals(values)
    check("packing sends +1, 0 and -1 to 255, 128 and 0",
          packed[0].tolist()[:3] == [255, 128, 0],
          str(packed[0].tolist()))
    check("the unused component is the 128 the shipped data holds",
          packed[0][3] == 128 and packed[1][3] == 128)


# --------------------------------------------------------------------------
# file loaders
# --------------------------------------------------------------------------

def file_round_trips(archive: upak.PakArchive, asset: str, folder: Path):
    """Export a mesh, read it back, and see how much of it survived."""
    parsed = mesh.parse_mesh(archive.read(asset), asset)
    lod = parsed.lod

    for suffix in ("obj", "ply", "glb"):
        path = folder / f"round.{suffix}"
        meshexport.export_mesh(parsed, path)
        loaded = meshimport.load(path)
        check(f"{suffix.upper()} keeps every triangle",
              loaded.triangle_count == lod.triangle_count,
              f"{loaded.triangle_count} vs {lod.triangle_count}")
        # Compare as a triangle soup: a loader is free to renumber vertices.
        before = np.sort(lod.positions[lod.indices.astype(np.int64)].reshape(-1, 3),
                         axis=0)
        after = np.sort(loaded.positions[loaded.indices.astype(np.int64)].reshape(-1, 3),
                        axis=0)
        check(f"{suffix.upper()} comes back in Unreal's coordinates",
              before.shape == after.shape
              and float(np.abs(before - after).max()) < 0.01,
              f"worst {float(np.abs(before - after).max()):.4f} cm"
              if before.shape == after.shape else "different vertex counts")

    path = folder / "round.stl"
    meshexport.export_mesh(parsed, path)
    loaded = meshimport.load(path)
    check("STL keeps every triangle and welds its corners",
          loaded.triangle_count == lod.triangle_count
          and loaded.vertex_count <= lod.vertex_count,
          f"{loaded.vertex_count} vertices from {lod.triangle_count * 3} corners")


def loaders_fill_in_the_gaps(folder: Path):
    """A file with no normals or UVs still has to import."""
    obj = folder / "bare.obj"
    obj.write_text("\n".join([
        "v 0 0 0", "v 10 0 0", "v 0 10 0", "v 10 10 0",
        "f 1 2 3", "f 2 4 3", "",
    ]), encoding="utf-8")
    loaded = meshimport.load(obj)
    check("an OBJ with no normals gets them computed",
          loaded.normals is not None
          and np.allclose(np.linalg.norm(loaded.normals, axis=1), 1.0, atol=1e-4))
    check("an OBJ with no UVs gets zeros rather than nothing",
          loaded.uvs is not None and loaded.uvs.shape == (4, 2))
    check("an OBJ imports as two triangles", loaded.triangle_count == 2)

    quad = folder / "ngon.obj"
    quad.write_text("v 0 0 0\nv 10 0 0\nv 10 10 0\nv 0 10 0\nf 1 2 3 4\n",
                    encoding="utf-8")
    check("a quad is triangulated", meshimport.load(quad).triangle_count == 2)

    empty = folder / "empty.obj"
    empty.write_text("v 0 0 0\n", encoding="utf-8")
    try:
        meshimport.load(empty)
        check("a file with no faces is refused", False, "it was accepted")
    except meshimport.ModelFileError as exc:
        check("a file with no faces is refused", True, str(exc))


def units_are_converted(folder: Path):
    """glTF is metres; the loader has to put it back in centimetres."""
    positions = np.array([[0, 0, 0], [100, 0, 0], [0, 100, 0]], dtype=np.float32)
    asset = mesh.MeshAsset(
        kind=mesh.STATIC_MESH, asset="", name="triangle",
        lods=[mesh.LOD(positions=positions,
                       normals=np.tile([0, -1, 0], (3, 1)).astype(np.float32),
                       tangents=np.tile([1, 0, 0], (3, 1)).astype(np.float32),
                       uvs=[np.zeros((3, 2), dtype=np.float32)],
                       indices=np.array([[0, 1, 2]], dtype=np.uint32),
                       sections=[mesh.Section(0, 0, 1, 0, 2)])])
    meshexport.export_mesh(asset, folder / "units.glb")
    loaded = meshimport.load(folder / "units.glb")
    check("a metre in a GLB comes back as a hundred centimetres",
          np.allclose(np.sort(loaded.positions, axis=0),
                      np.sort(positions, axis=0), atol=1e-3),
          str(np.round(loaded.positions, 2).tolist()))


def slot_mapping_follows_names():
    slots = ["Bark", "Leaves"]
    check("a group named after a slot lands on it",
          meshbuild._slot_for("Leaves", 0, slots, 2) == 1)
    check("matching ignores case and spacing",
          meshbuild._slot_for(" leaves ", 0, slots, 2) == 1)
    check("a group named after a slot number uses it",
          meshbuild._slot_for("1", 0, ["a", "b"], 2) == 1)
    check("an unknown name falls back to position",
          meshbuild._slot_for("Something", 1, slots, 2) == 1)
    check("groups past the last slot fold into it",
          meshbuild._slot_for("Something", 7, slots, 2) == 1)
    check("a name shared by two slots identifies neither",
          meshbuild._slot_for("Material #38", 1, ["Material #38", "Material #38"], 2)
          == 1)


# --------------------------------------------------------------------------
# the mod lifecycle
# --------------------------------------------------------------------------

def mod_lifecycle(manager: modmanager.ModManager, asset: str, folder: Path):
    before = manager.mesh(asset)
    original_size = (before.lod.positions.max(axis=0)
                     - before.lod.positions.min(axis=0)).max()

    # Export it, scale it up, and bring it back - the actual user workflow.
    manager.export_mesh(asset, folder / "edit.obj")
    edited = meshimport.load(folder / "edit.obj")
    edited.positions = edited.positions * 1.5
    _write_obj(folder / "edited.obj", edited)

    notes = manager.compare_to_original(asset, meshimport.load(folder / "edited.obj"))
    check("a sane replacement raises no warnings", not notes, "; ".join(notes))

    record, report = manager.import_model(asset, folder / "edited.obj")
    check("the mod is registered as a mesh mod",
          manager.is_modded(asset) and record.kind == modmanager.MESH
          and manager.mesh_mod_count == 1, record.summary)
    check("the override pak was written and verifies",
          manager.mod_pak_path.exists() and manager.verify_mod_pak()[0])
    check("the import report matches the file",
          report.triangles == edited.triangle_count, report.summary)

    after = manager.mesh(asset)
    grown = (after.lod.positions.max(axis=0) - after.lod.positions.min(axis=0)).max()
    check("the game now reads the replacement",
          abs(grown / original_size - 1.5) < 0.01,
          f"{grown:.0f} cm against {original_size:.0f} cm")

    manager.restore(asset)
    check("restoring drops the mod and the pak with it",
          not manager.is_modded(asset) and manager.mod_count == 0
          and not manager.mod_pak_path.exists())
    restored = manager.mesh(asset)
    check("the shipped geometry is back exactly",
          np.array_equal(restored.lod.positions, before.lod.positions))


def a_lost_mod_entry_is_recovered(manager: modmanager.ModManager, asset: str,
                                  folder: Path):
    """A mesh mod whose entry vanished has to be re-adopted, not orphaned.

    This is the failure that looks like the game ignoring a mod: the built
    file is still there and still in the pak, but nothing lists it, so the app
    would otherwise delete the pak and quietly undo the work.
    """
    manager.export_mesh(asset, folder / "recover.obj")
    manager.import_model(asset, folder / "recover.obj")

    manager._mods.clear()               # exactly what a lost mods.json leaves
    recovered = manager.recover_orphaned_mods()
    record = manager.mod_record(asset)
    check("a mesh mod is recovered from its built file",
          asset in recovered and record is not None
          and record.kind == modmanager.MESH,
          record.summary if record else "nothing recovered")
    manager.restore(asset)


def unit_mistakes_are_flagged(manager: modmanager.ModManager, asset: str,
                              folder: Path):
    manager.export_mesh(asset, folder / "metric.obj")
    tiny = meshimport.load(folder / "metric.obj")
    tiny.positions = tiny.positions / 100.0        # saved in metres by mistake
    notes = manager.compare_to_original(asset, tiny)
    check("a model a hundred times too small is called out",
          any("units" in n for n in notes), "; ".join(notes) or "nothing said")


def skeletal_import_is_refused(manager: modmanager.ModManager, asset: str,
                               folder: Path):
    manager.export_mesh(asset, folder / "skeletal.obj")
    try:
        manager.import_model(asset, folder / "skeletal.obj")
    except modmanager.ModManagerError as exc:
        check("importing over a skeletal mesh is refused, with a reason",
              "skeletal" in str(exc).lower(), str(exc))
        return
    check("importing over a skeletal mesh is refused, with a reason", False,
          "it was allowed")


def _write_obj(path: Path, imported: meshimport.ImportedMesh) -> None:
    """Write an ImportedMesh back out as OBJ, the way a modelling tool would."""
    lines = []
    for x, y, z in imported.positions:
        lines.append(f"v {x:.6f} {-y:.6f} {z:.6f}")
    for u, v in imported.uvs:
        lines.append(f"vt {u:.6f} {1.0 - v:.6f}")
    for a, b, c in imported.indices:
        lines.append(f"f {a + 1}/{a + 1} {b + 1}/{b + 1} {c + 1}/{c + 1}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------

BALL = ("NBAPlaygrounds/Content/Enviroment/Balls/Basketball_Ball_01/"
        "Basketball_Ball_01.uasset")
HEAD = ("NBAPlaygrounds/Content/Characters/Models/Players/"
        "084_Gordon_Hayward/084_Gordon_Hayward_Head.uasset")


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2
    real_pak_before = _real_pak_state(root)
    print(f"game root:  {root}")
    print(f"mod store:  {_STORE}  (private to this test)")

    manager = modmanager.ModManager(root, pak_name=TEST_PAK)
    if manager.mod_count:
        print("\nrefusing to run: the private store already has mods.")
        return 2
    archive = manager.archive
    folder = Path(tempfile.mkdtemp(prefix="nbapg_meshmod_"))

    try:
        print("\npacking and tangents")
        packing_matches_the_shipped_encoding()
        tangents_are_orthogonal()

        print("\nreading model files")
        loaders_fill_in_the_gaps(folder)
        units_are_converted(folder)
        file_round_trips(archive, BALL, folder)

        print("\nmaterial slots")
        slot_mapping_follows_names()

        print("\nrebuilding every static mesh in the game")
        rebuild_round_trip(archive, manager.meshes())

        print("\nrebuilding around new geometry")
        rebuild_respects_new_geometry(archive, BALL)
        skeletal_meshes_are_refused(archive, HEAD)

        print("\nthe mod lifecycle")
        mod_lifecycle(manager, BALL, folder)
        a_lost_mod_entry_is_recovered(manager, BALL, folder)
        unit_mistakes_are_flagged(manager, BALL, folder)
        skeletal_import_is_refused(manager, HEAD, folder)
    finally:
        for asset in list(manager.modded_assets()):
            manager.restore(asset)
        manager.close()
        shutil.rmtree(folder, ignore_errors=True)

    print()
    check("install left clean",
          manager.mod_count == 0 and not manager.mod_pak_path.exists())
    check("the real install's own override pak was never touched",
          _real_pak_state(root) == real_pak_before,
          f"{real_pak_before} -> {_real_pak_state(root)}")

    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed:")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_STORE, ignore_errors=True)
    raise SystemExit(code)
