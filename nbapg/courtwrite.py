"""Writing a `courtkit.Design` as packages of either game.

Every texture, material and mesh is a renamed copy of a shipped one with new
contents, the way the rest of the app makes things:

* a material is a small child of one shipped instance per kind of surface. A
  full copy of a PG1 material crashes the game; a child does not.
* a mesh is a shipped StaticMesh package with new geometry and material slots.
  It keeps the donor's collision shape, since the game stops with an error on a
  mesh without one, so whatever places it must switch collision off (as
  `courtscene.Scene.add` does). The walls and floor the players feel are in maps
  of their own, which a new court takes from its donor.
"""

from __future__ import annotations

import copy
import struct
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PIL import Image

from . import (appearance, courtkit, crosslook, jersey, meshbuild, meshimport, pg2look, pg2media,
               pg2mesh, pg2pkg, pg2tex, uasset, upackage)
from .courtkit import CUTOUT, SOLID, UNLIT, UNLIT_CUTOUT

SIZES = (256, 512, 1024, 2048, 4096)
SMALL = {"N": (128, 128, 255), "MARS": (0, 255, 200), "E": (0, 0, 0), "D": (255, 255, 255)}


class CourtWriteError(ValueError):
    pass


def _size(image: Image.Image) -> int:
    longest = max(image.size)
    return next((s for s in SIZES if s >= longest * 0.75), SIZES[-1])


def _density(p: courtkit.Part) -> float:
    """Centimetres per repeat of the picture, which texture streaming goes by."""
    a, b, c = (p.positions[p.tris[:, k]] for k in range(3))
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1).sum()
    u, v, w = (p.uvs[p.tris[:, k]].astype(np.float64) for k in range(3))
    e, f = v - u, w - u
    flat = np.abs(e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0]).sum()
    return float(np.sqrt(area / flat)) if flat > 1e-9 else 100.0


def _imported(parts: list[courtkit.Part]):
    """(ImportedMesh, sections) with one material slot per part."""
    starts = np.cumsum([0] + [len(p.positions) for p in parts])
    tris = np.concatenate([p.tris + s for p, s in zip(parts, starts)]).astype(np.uint32)
    model = meshimport.ImportedMesh(
        np.concatenate([p.positions for p in parts]).astype(np.float32), tris,
        np.concatenate([p.normals for p in parts]).astype(np.float32),
        np.concatenate([p.uvs for p in parts]).astype(np.float32))
    sections, at = [], 0
    for slot, p in enumerate(parts):
        sections.append((slot, at * 3, len(p.tris)))
        at += len(p.tris)
    if model.vertex_count > meshbuild.MAX_VERTICES:
        raise CourtWriteError("a shape has too many corners")
    return model, sections


class _Writer:
    """Shared by both games. `folder` is the new court's own, "/Game/Maps/X/"."""

    def __init__(self, folder: str):
        self.folder = folder + "Parts/"
        self.files: dict[str, bytes] = {}
        self.pool = ThreadPoolExecutor(crosslook.WORKERS)
        self.jobs: list = []
        self.sheets: dict[tuple, str] = {}

    def sheet(self, name: str, role: str, image: Image.Image | None) -> str:
        """The path of a texture; plain ones and repeats are made once."""
        image = image if image is not None else Image.new("RGB", (8, 8), SMALL[role])
        key = (role, image.mode, image.size, hash(image.tobytes()))
        if key not in self.sheets:
            path = f"{self.folder}{name}_{role}"
            self._texture(path, role, image, _size(image))
            self.sheets[key] = path
        return self.sheets[key]

    def write(self, design: courtkit.Design, progress=None) -> dict[str, tuple[str, list[str]]]:
        """Make everything; {shape: (mesh path, material paths)}."""
        progress = progress or (lambda done, total, text: None)
        materials = {}
        for k, (name, made) in enumerate(design.materials.items()):
            progress(k, len(design.materials) * 2, "Painting")
            materials[name] = self.material(name, made)
        out = {}
        for name, parts in design.shapes.items():
            path = f"{self.folder}{name}_Mesh"
            self._mesh(path, parts, [materials[p.material] for p in parts])
            out[name] = (path, [materials[p.material] for p in parts])
        for k, job in enumerate(self.jobs):
            progress(len(self.jobs) + k, len(self.jobs) * 2, "Compressing")
            self.files.update(job.result())
        self.pool.shutdown()
        self.jobs = []
        return out

    def material(self, name: str, made: courtkit.Material) -> str:
        path = f"{self.folder}{name}_Mat"
        textures = {"Diffuse": self.sheet(name, "D", made.colour)}
        if made.kind in (SOLID, CUTOUT):
            textures["Normal"] = self.sheet(name, "N", made.normal)
            textures["MARS_Mask"] = self.sheet(name, "MARS", made.mars)
            if made.kind == SOLID:
                textures["Emissive"] = self.sheet(name, "E", made.glow)
        glow = tuple(float(v) for v in made.glow_colour) if made.glow is not None else (0.0,) * 4
        self._material(path, made.kind, textures, {"Emissive Color": glow} if made.kind == SOLID else {})
        return path

    def close(self) -> None:
        self.pool.shutdown(cancel_futures=True)


# --------------------------------------------------------------------------
# PG1
# --------------------------------------------------------------------------

_P1 = "NBAPlaygrounds/Content/Enviroment/Playgrounds/"
PG1_PARENTS = {SOLID: _P1 + "LasVegas/Assets/Limo_Int_M", CUTOUT: _P1 + "Tokyo/Building/TokyoHouse03_Mat",
               UNLIT: _P1 + "Playgrounds_01/Unlit_MatteSky_Inst",
               UNLIT_CUTOUT: _P1 + "Tokyo/Vegetation/Cherry_Tree_Leaves_03_Mat"}
_V, _T = _P1 + "LasVegas/Assets/", _P1 + "Playgrounds_01/Assets/Taxi_NYC"
_SIDEWALK = _P1 + "Playgrounds_01/Building_Area/Sidewalk"
PG1_TEXTURES = {
    "D": {256: _V + "dog_D", 512: _V + "post_advertising_D", 1024: _V + "Street_Light_Casino_Adverisment_D",
          2048: _T + "_D", 4096: _SIDEWALK + "_D"},
    "A": {256: _V + "Fence_D", 512: _P1 + "LasVegas/Building/VegasBuildingNiz06_D",
          1024: _P1 + "Playgrounds_01/Building_Area/Flowerpot_Branches_D", 2048: _V + "PalmTree_D",
          4096: _P1 + "LasVegas/PlaygroundVegas06_D"},
    "N": {256: _V + "dog_N", 512: _V + "post_advertising_N", 1024: _V + "Street_Light_Casino_Adverisment_N",
          2048: _T + "_N", 4096: _SIDEWALK + "_N"},
    "MARS": {256: _V + "Fountain_MARS", 512: _V + "post_advertising_MARS",
             1024: _V + "Street_Light_Casino_Adverisment_MARS", 2048: _T + "_MARS",
             4096: _P1 + "Shanghai/Assets/shanghai_wall_MARS"},
    "E": {256: _V + "dog_E", 512: _V + "post_advertising_E", 1024: _V + "Street_Light_Casino_Adverisment_E",
          2048: _P1 + "London/Building/Westminster_Bridge_E", 4096: _P1 + "Shanghai/Assets/shanghai_wall_E"}}
PG1_MESH = _P1 + "Playgrounds_01/Building_Area/Building_Area_05"


def pg1_file(path: str) -> str:
    return "NBAPlaygrounds/Content/" + path.removeprefix("/Game/") + ".uasset"


class PG1CourtWriter(_Writer):
    def __init__(self, read, folder: str):
        """`read` gives a shipped package's bytes by its pak path."""
        super().__init__(folder)
        self.read = read
        self.parents: dict[str, tuple] = {}

    def _texture(self, path: str, role: str, image: Image.Image, size: int) -> None:
        source = PG1_TEXTURES["A" if image.mode == "RGBA" else role][size] + ".uasset"
        data = appearance.clone_texture(self.read(source), source, pg1_file(path))
        self.jobs.append(self.pool.submit(
            lambda: {pg1_file(path): uasset.replace_texture(data, image)}))

    def _material(self, path: str, kind: str, textures: dict, values: dict) -> None:
        source = PG1_PARENTS[kind] + ".uasset"
        if kind not in self.parents:
            data = self.read(source)
            self.parents[kind] = data, crosslook._parameters(data)
        data, known = self.parents[kind]
        swap = {}
        for parameter, texture in known:
            if parameter in textures:
                swap[texture] = pg1_file(textures[parameter])
        if "Diffuse" not in {p for p, _t in known}:
            raise CourtWriteError(f"{source} has no colour picture to replace")
        child = jersey.child_material(data, source, pg1_file(path), swap)
        self.files[pg1_file(path)] = crosslook._set_values(child, values) if values else child

    def _mesh(self, path: str, parts: list, materials: list[str]) -> None:
        source = PG1_MESH + ".uasset"
        package = upackage.read_package(self.read(source))
        export, _kind = meshbuild.mesh.find_mesh_export(package)
        blob, names = package.export_blobs[export], package.name_list()
        layout = meshbuild._read_layout(blob, names)
        model, sections = _imported(parts)
        normals = model.normals
        tangents, sign = meshbuild.compute_tangents(model.positions, normals, model.uvs, model.indices)
        old = struct.unpack_from("<i", layout.material_tail, 0)[0]
        rest = layout.material_tail[4 + 36 * old:]
        table = b""
        for slot, (p, material) in enumerate(zip(parts, materials)):
            if slot < old:                      # reuse the donor's own imports
                ref = struct.unpack_from("<i", layout.material_tail, 4 + 36 * slot)[0]
                entry = package.import_at(ref)
                package.import_at(entry.outer_index).object_name = package.fname(material)
                entry.object_name = package.fname(material.rsplit("/", 1)[-1])
                entry.class_name = package.fname("MaterialInstanceConstant")
            else:
                outer = package.add_import("/Script/CoreUObject", "Package", 0, material)
                ref = package.add_import("/Script/Engine", "MaterialInstanceConstant", outer,
                                         material.rsplit("/", 1)[-1])
            table += struct.pack("<i", ref) + struct.pack("<ii", *package.fname(f"Slot{chr(65 + slot % 26)}"))
            table += struct.pack("<ii4f", 1, 0, *[_density(p)] * 4)
        names = package.name_list()
        layout.uv_sets, layout.full_precision_uvs, layout.had_colors = 1, True, False
        report = meshbuild.BuildReport(vertices=model.vertex_count, triangles=model.triangle_count,
                                       uv_sets=1)
        wide = model.vertex_count > 0xFFFF
        positions = np.ascontiguousarray(model.positions, "<f4")
        body = (struct.pack("<i", 1)
                + meshbuild._write_lod(model, positions, normals, tangents, sign, model.uvs, model.indices,
                                       sections, layout, wide, report)
                + struct.pack("<i", 1) + b"\0\0" + meshbuild._bounds(positions)
                + struct.pack("<i", layout.share_static_lighting) + layout.screen_sizes
                + struct.pack("<i", 0) + struct.pack("<i", len(parts)) + table + rest)
        package.set_export_blob(export, meshbuild._patch_extended_bounds(layout.prefix + body, names, positions))
        _rename_pg1(package, source, pg1_file(path))
        self.files[pg1_file(path)] = package.to_bytes()


def _rename_pg1(package, source: str, target: str) -> None:
    """`appearance._rename_self` for a package with more than one export."""
    pairs = {appearance.soft_path(source).split(".", 1)[0].lower():
             appearance.soft_path(target).split(".", 1)[0],
             source.rsplit("/", 1)[-1].removesuffix(".uasset").lower():
             target.rsplit("/", 1)[-1].removesuffix(".uasset")}
    done = set()
    for entry in package.names:
        new = pairs.get(entry.text.lower())
        if new:
            done.add(entry.text.lower())
            entry.text, entry.raw = new, None
    stem = source.rsplit("/", 1)[-1].removesuffix(".uasset").lower()
    if stem not in done:
        raise CourtWriteError(f"{source} does not name itself as expected")
    package._name_index.clear()
    package.set_package_source(target.rsplit("/", 1)[-1].removesuffix(".uasset"))




# --------------------------------------------------------------------------
# PG2
# --------------------------------------------------------------------------

PG2_PARENTS = {SOLID: "Enviroment/Playgrounds/CarlVinson/Assets/f18_green",
               CUTOUT: "_DLC3/Maps/Valentine/temp_Assets/Plants/SFC_Plants_Masked_01_Mat",
               UNLIT: "Maps/SantaMonica/Assets/Background/SantaMonica_SkyDome",
               UNLIT_CUTOUT: "Maps/SantaMonica/Assets/Materials/Bush01_Plane"}
_S = "Maps/SantaMonica/Assets/"
# Never one from Test/: those keep an older layout, which PG2 cannot load. It stops with
# "Corrupt data found".
PG2_TEXTURES = {
    "D": {256: _S + "Textures/seagull_02_D", 512: _S + "SantaMonica_Stairs/SantaMonica_Stairs_D",
          1024: "Enviroment/Balls/Basketball_Ball_01/Basketball_Ball_02_D",
          2048: "Enviroment/Playgrounds/CarlVinson/Assets/Carl_Playground_V2_D",
          4096: "Maps/GrandCanyon/Assets/GrandCanyon_Court/GrandCanyon_Court_D"},
    "A": {256: "Maps/SanFrancisco/Assets/Props/spikedriver_D",
          512: "Maps/Seasons_Courts/Assets/BenchPlatform/BenchPlatform_D",
          1024: "Maps/Seasons_Courts/Assets/Flags_and_Banners/Flags_and_Banners_D",
          2048: "Maps/Seoul/Assets/Walls/wall_Corner/corner_wall_D",
          4096: "_DLC_PG1/Enviroment/Playgrounds/Playgrounds_01/NewYork_Playground_01_D"},
    "N": {256: "Maps/Seasons_Courts/Assets/Guitar/Guitar_N",
          512: "Enviroment/Playgrounds/CarlVinson/Assets/Barrel/barrel_N",
          1024: "Maps/Seasons_Courts/Assets/Seasons_Basket/basket_london_02_N",
          2048: _S + "SM_Court/SM_Court_N", 4096: "Maps/Moscow/Assets/Playground_Moscow/Moscow_PlaygroundCourt_N"},
    "MARS": {256: "Enviroment/Playgrounds/CarlVinson/Assets/Fence_Carl_MARS",
             512: _S + "FoodTruck/FoodTruck_Base_MARS", 1024: "Maps/Seasons_Courts/Assets/Trophy/Trophy_Mars",
             2048: "Enviroment/Playgrounds/CarlVinson/Assets/playground_carl_MARS",
             4096: "Maps/HighSchool/Assets/Playground/highschool_playground_01_mars"},
    "E": {256: "Maps/Moscow/Assets/Moscow_Lightpole/Moscow_Lightpole_E",
          512: "Maps/Moscow/Assets/PhotoSet/Moscow_PhotoSet_E",
          1024: "Maps/Moscow/Assets/Moscow_DJSet/Moscow_DJSet_E",
          4096: "_DLC5/Maps/Mars/Assets/Court/Mars_Court_E"}}
PG2_TEXTURES["E"][2048] = PG2_TEXTURES["D"][2048]
PG2_CHILD = "Characters/Models/Players/052_Spudd_Webb/052_Spudd_Webb_Head_Mat"
PG2_MESH = "Maps/Australia/Assets/Props/Sign_02"           # one material, so none is left over


def _repoint(pkg: pg2pkg.Package, ref: int, path: str, kind: str = "") -> None:
    """Have an import of `pkg` name another asset."""
    if ref >= 0:
        return
    entry = pkg.imports[-ref - 1]
    pkg.imports[-entry.outer_index - 1].object_name = pkg.fname(path)
    entry.object_name = pkg.fname(path.rsplit("/", 1)[-1])
    if kind:
        entry.class_name = pkg.fname(kind)


class PG2CourtWriter(_Writer):
    def __init__(self, archive, folder: str):
        super().__init__(folder)
        self.archive = archive

    def _store(self, path: str, parts) -> dict[str, bytes]:
        rel = path.removeprefix("/Game/")
        return {rel + ext: data for ext, data in zip((".uasset", ".uexp", ".ubulk"), parts) if data}

    def _texture(self, path: str, role: str, image: Image.Image, size: int) -> None:
        source = PG2_TEXTURES["A" if image.mode == "RGBA" else role][size]
        pkg = pg2look.package(self.archive, source)
        pkg.rename_package("/Game/" + source, path)
        bulk = self.archive.read_file(source + ".ubulk") if source + ".ubulk" in self.archive.files else b""

        def fill():
            done = pg2tex.replace_in(pkg, bulk, image)
            return self._store(path, (*pkg.to_parts(), done))
        self.jobs.append(self.pool.submit(fill))

    def _material(self, path: str, kind: str, textures: dict, values: dict) -> None:
        pkg = pg2look.package(self.archive, PG2_CHILD)
        pkg.rename_package("/Game/" + PG2_CHILD, path)
        parent = "/Game/" + PG2_PARENTS[kind]
        known, _switches = pg2look._settings(pg2look.package(self.archive, PG2_PARENTS[kind]))
        props = pkg.properties(0)
        rows = props.find("TextureParameterValues").value.items
        # The container's own pictures become ours first, or they would load for nothing.
        # Never two imports of one asset: no shipped package has that.
        old = [next(p for p in r if p.name == "ParameterValue").value.index for r in rows]
        for ref, texture in zip(old, textures.values()):
            _repoint(pkg, ref, texture)
        sample, rows[:] = rows[0], []
        for slot, texture in textures.items():
            row = copy.deepcopy(sample)
            ref = pkg.import_object(texture, "Texture2D")
            pkg.add_dependency(0, ref)
            for p in row:
                if p.name == "ParameterInfo":
                    next(q for q in p.value if q.name == "Name").value = slot
                elif p.name == "ParameterValue":
                    p.value = pg2pkg.ObjectRef(ref)
            rows.append(row)
        for key in ("ScalarParameterValues", "VectorParameterValues"):
            rows = props.find(key).value.items
            sample, rows[:] = rows[0], []
            for name, value in values.items():
                if key.startswith("Vector") and isinstance(known.get(name), tuple):
                    row = copy.deepcopy(sample)
                    for p in row:
                        if p.name == "ParameterInfo":
                            next(q for q in p.value if q.name == "Name").value = name
                        elif p.name == "ParameterValue":
                            p.value = pg2pkg.Native(p.value.struct, list(value))
                    rows.append(row)
        props.remove("BasePropertyOverrides")
        props.remove("TextureStreamingData")
        before = "/Game/" + pg2look.content(props.get("Parent"))
        props.commit()
        if not pkg.replace_path(before, parent):
            raise CourtWriteError("the material container does not name its parent")
        self.files.update(self._store(path, pkg.to_parts()))

    def _mesh(self, path: str, parts: list, materials: list[str]) -> None:
        pkg = pg2look.package(self.archive, PG2_MESH)
        pkg.rename_package("/Game/" + PG2_MESH, path)
        plain = pg2mesh.pg2.read_package_420(*pkg.to_parts())
        export, _kind = pg2mesh._mesh_export(plain)
        blob = plain.export_blob(export)
        start = pg2media.walk_tags(plain.names, blob)[1]
        layout, _origin, _extent = pg2mesh._read_static(blob, plain.names, start)
        model, sections = _imported(parts)
        for k, (ref, _name) in enumerate(layout.materials):
            if k < len(set(materials)):
                _repoint(pkg, ref, list(dict.fromkeys(materials))[k], "MaterialInstanceConstant")
        refs = {}
        for material in dict.fromkeys(materials):
            refs[material] = pkg.import_object(material, "MaterialInstanceConstant")
            pkg.add_dependency(export, refs[material])
        table = struct.pack("<i", len(parts))
        for slot, (p, material) in enumerate(zip(parts, materials)):
            table += struct.pack("<i", refs[material]) + pkg.fname_bytes(f"Slot{chr(65 + slot % 26)}")
            table += struct.pack("<ii4f", 1, 0, *[_density(p)] * 4)
        layout.full_precision_uvs = True
        layout.section_flags = {k: (0, 1) for k in range(len(parts))}
        report = meshbuild.BuildReport(vertices=model.vertex_count, triangles=model.triangle_count, uv_sets=1)
        bounds = meshbuild._bounds(np.ascontiguousarray(model.positions, "<f4"))
        tail = blob[layout.bounds_at + 28:]
        keep = len(tail) - (4 + 36 * len(layout.materials))
        names = [n.text for n in pkg.names]
        new = (pg2mesh._with_extended_bounds(blob[:layout.lods_at], names, bounds) + struct.pack("<i", 1)
               + pg2mesh._write_static_lod(model, layout, sections, model.indices, report)
               + b"\x01\x00" + struct.pack("<i", 0) + bounds + tail[:keep] + table)
        pkg.set_raw_payload(export, new)
        done = pkg.to_parts()
        pg2mesh.parse_mesh(*done)               # never hand back something unreadable
        self.files.update(self._store(path, done))
