"""PG2 looks as PG1 packages: a head, a body and an outfit with their own art.

PG1 draws a player as three skeletal meshes. The head mesh carries its own two
materials; the body wears `SkinMaterialInstanceAP`; the outfit has exactly three
slots, the first two sharing the cloth material and the third the shoes. A PG2
look (`pg2look.Look`) is written into shipped PG1 meshes used as containers, so
the skeleton reference and every flag are ones PG1 already loads.

The sheets keep PG2's own UVs. Where one PG1 slot has to hold several PG2
materials (shirt and shorts, shoes and socks) their sheets are packed into one
and the UVs moved to match.

Materials are small child instances of shipped PG1 ones (a full copy crashes
the game). PG1's `Standard_Char` reads roughness and specular as
`lerp(Min, Max, MARS.b / a)` with limits set per material; the children set
those limits to 0 and 1, so PG2's values arrive unchanged.
"""

from __future__ import annotations

import os
import struct
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace

import numpy as np
from PIL import Image

from . import animations, appearance, crossanim, jersey, pg2look, pg2pkg, pg2skel, roster, skelmesh, uasset, upackage
from .pg2look import Look, LookError, Painter, Piece, Surface

ROOT = "NBAPlaygrounds/Content/"
PLAYERS = ROOT + "Characters/Models/Players/"
OUTFITS = ROOT + "Characters/Models/Outfits/Outfit_02/Outfit_2a/"
BODIES = ROOT + "Characters/Models/Bodies/Body_Type_01/"

# Shipped packages used as containers and material parents.
HEAD = PLAYERS + "003_Anfernee_Hardaway/003_Anfernee_Hardaway_Head.uasset"
SKIN_MATERIAL = PLAYERS + "003_Anfernee_Hardaway/003_Anfernee_Hardaway_Mat.uasset"
HEAD_EYES = PLAYERS + "003_Anfernee_Hardaway/003_Anfernee_Hardaway_Eye_Mat.uasset"
EYE_MATERIAL = PLAYERS + "012_Danny_Ainge/012_Danny_Ainge_Eye_Mat.uasset"
CLOTH_MATERIAL = PLAYERS + "001_Allen_Iverson/001_Allen_Iverson_Cloth_White_Mat.uasset"
# A head with glasses and a see-through material PG1 ships, and a picture that keeps its alpha.
LENS_HEAD = PLAYERS + "026_James_Worthy/026_James_Worthy_Head.uasset"
LENS_HEAD_SLOTS = [PLAYERS + f"026_James_Worthy/026_James_Worthy_{k}.uasset"
                   for k in ("Glass_Mat", "Mat", "Eye_Mat")]
LENS_MATERIAL = ROOT + "Characters/Models/Npc/waiter/tray_M.uasset"
ALPHA_TEXTURE = PLAYERS + "032_John_Stockton/032_John_Stockton_D.uasset"
TEXTURES = {role: PLAYERS + f"003_Anfernee_Hardaway/003_Anfernee_Hardaway_{role}.uasset"
            for role in ("D", "N", "MARS")}
BODY_NAMES = {"S_Slim": "Small_Slim_V2", "S_Strong": "Small_Strong_V2",
              "M_Slim": "Medium_Slim_V2", "M_Strong": "Medium_Strong_V2",
              "T_Slim": "Tall_Slim_V2", "T_Strong": "Tall_Strong_V2"}
NO_SMALL_STRONG = {"S_Strong": "S_Slim"}     # the simple outfit is not made in that build
CARD_DONOR = "003_Anfernee_Hardaway"
SHEET = 2048
GUTTER = 8                                  # texels kept clear round each packed sheet
# PG2 bones PG1's skeleton does not have move with the head.
SPARE_BONE = "Bone__Head"
# Resizing and block compression happen in numpy and PIL, outside the interpreter lock.
WORKERS = min(6, os.cpu_count() or 1)


@dataclass
class Files:
    """New packages by pak path, and what the player's blueprint should name."""
    files: dict[str, bytes] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)     # head, body, outfit, material, texture
    head: str = ""
    body: str = ""
    outfit: str = ""
    skin: str = ""
    cloth: dict[str, str] = field(default_factory=dict)     # "home" / "away"
    shoes: dict[str, str] = field(default_factory=dict)

    def add(self, asset: str, data: bytes, kind: str) -> str:
        self.files[asset], self.kinds[asset] = data, kind
        return asset


# --------------------------------------------------------------------------
# sheets
# --------------------------------------------------------------------------

def _full(value, size) -> np.ndarray:
    """A surface channel as an (H, W) array of `size`."""
    if np.ndim(value) == 0:
        return np.full(size, float(value), np.float32)
    return pg2look._fit(np.asarray(value, np.float32)[..., None], size)[..., 0]


def _resize(channel: np.ndarray, box, size) -> np.ndarray:
    """The part of a channel inside `box` (u0, v0, u1, v1), resampled."""
    h, w = channel.shape
    area = (box[0] * w, box[1] * h, box[2] * w, box[3] * h)
    out = Image.fromarray(channel.astype(np.float32)).resize(
        (size[1], size[0]), Image.BICUBIC, box=area)
    return np.asarray(out)


@dataclass
class Sheet:
    """A packed set of surfaces and where each one went."""
    rgb: np.ndarray
    normal: np.ndarray
    metal: np.ndarray
    ao: np.ndarray
    rough: np.ndarray
    spec: np.ndarray
    places: list[tuple]                     # (box in the source, box in the sheet)
    alpha: np.ndarray | None = None         # None: solid all over

    def move(self, index: int, uvs: np.ndarray) -> np.ndarray:
        (u0, v0, u1, v1), (x0, y0, x1, y1) = self.places[index]
        uv = (np.asarray(uvs, np.float64) - (u0, v0)) / (max(u1 - u0, 1e-9), max(v1 - v0, 1e-9))
        return (uv * (x1 - x0, y1 - y0) + (x0, y0)).astype(np.float32)


def _used(pieces: list[Piece]) -> tuple:
    """The UV box pieces use, or the whole sheet when it nearly covers it."""
    uv = np.concatenate([p.uvs for p in pieces])
    low, high = uv.min(0).clip(0, 1), uv.max(0).clip(0, 1)
    low, high = np.maximum(low - 0.004, 0), np.minimum(high + 0.004, 1)
    return float(low[0]), float(low[1]), float(high[0]), float(high[1])


def pack(surfaces: list[Surface], groups: list[list[Piece]], size: int = SHEET) -> Sheet:
    """Several surfaces on one sheet, in rows sized by the cloth they cover."""
    boxes = [_used(g) for g in groups] if len(groups) > 1 else [(0.0, 0.0, 1.0, 1.0)]
    weights = np.array([max(sum(p.area() for p in g), 1.0) for g in groups]) ** 0.5
    share = np.maximum(weights / weights.sum(), 0.12)
    edges = np.concatenate([[0], np.cumsum(share / share.sum())]) * size
    edges = np.round(edges / 4).astype(int) * 4
    planes = {k: np.zeros((size, size), np.float32) for k in
              ("r", "g", "b", "x", "y", "metal", "ao", "rough", "spec", "alpha")}
    places = []
    for surface, box, top, bottom in zip(surfaces, boxes, edges, edges[1:]):
        gap = GUTTER if len(groups) > 1 else 0
        inner = (bottom - top - 2 * gap, size - 2 * gap)
        shape = surface.rgb.shape[:2]
        normal = surface.normal if surface.normal is not None else \
            np.full((4, 4, 2), 0.5, np.float32)
        source = {"r": surface.rgb[..., 0], "g": surface.rgb[..., 1], "b": surface.rgb[..., 2],
                  "x": normal[..., 0], "y": normal[..., 1],
                  "metal": _full(surface.metal, shape), "ao": _full(surface.ao, shape),
                  "rough": _full(surface.rough, shape), "spec": _full(surface.spec, shape),
                  "alpha": _full(1.0 if surface.alpha is None else surface.alpha, shape)}
        with ThreadPoolExecutor(WORKERS) as pool:
            fitted = pool.map(lambda c: _resize(np.asarray(c), box, inner), source.values())
            for key, channel in zip(source, fitted):
                planes[key][top:bottom] = np.pad(channel, gap, mode="edge")
        places.append((box, (gap / size, (top + gap) / size, 1 - gap / size,
                             (bottom - gap) / size)))
    return Sheet(np.stack([planes[c] for c in "rgb"], -1), np.stack([planes["x"], planes["y"]], -1),
                 planes["metal"], planes["ao"], planes["rough"], planes["spec"], places,
                 None if all(s.alpha is None for s in surfaces) else planes["alpha"])


def _byte(a: np.ndarray) -> np.ndarray:
    return np.clip(np.round(a * 255), 0, 255).astype(np.uint8)


def images(sheet: Sheet) -> dict[str, Image.Image]:
    """PG1's three textures."""
    blue = np.sqrt(np.clip(1 - ((sheet.normal * 2 - 1) ** 2).sum(-1), 0, 1)) / 2 + 0.5
    paint = pg2look.to_srgb(sheet.rgb)
    if sheet.alpha is not None:
        paint = np.dstack([paint, sheet.alpha])
    return {
        "D": Image.fromarray(_byte(paint)),
        "N": Image.fromarray(_byte(np.dstack([sheet.normal, blue]))),
        "MARS": Image.fromarray(_byte(np.dstack([
            sheet.metal, sheet.ao, sheet.rough, sheet.spec])))}


# --------------------------------------------------------------------------
# materials and textures
# --------------------------------------------------------------------------

PLAIN_LIMITS = {"Min Roughness": 0.0, "Max Roughness": 1.0,
                "Min Specular": 0.0, "Max Specular": 1.0}
# PG1 tints edges purple and blue; PG2 does not, and strong colours wash out.
FAINT_EDGES = {"Back_Light_Color": (0.08, 0.08, 0.08, 5.0),
               "Back_Light_Color_02": (0.08, 0.08, 0.08, 5.0)}
NO_SHEEN = {"Fresnel Color": (0.0, 0.0, 0.0, 0.0)}      # PG1's white bloom on cloth


def _parameters(data: bytes) -> list[tuple[str, str]]:
    """(parameter, texture asset) of a PG1 material instance."""
    view = crossanim.PG1View(data)
    out = []
    for p in pg2pkg._read_props(pg2pkg._Reader(view, view.payload(0))):
        if p.name == "TextureParameterValues":
            for item in p.value.items:
                fields = {f.name: f.value for f in item}
                path = view.object_path(fields["ParameterValue"].index)
                out.append((fields["ParameterName"],
                            ROOT + pg2look.content(path) + ".uasset"))
    return out


def _set_values(data: bytes, values: dict[str, float | tuple]) -> bytes:
    """Overwrite scalar and vector parameters a material instance already stores.

    Each is a name property holding the parameter's name, then the value's own
    tag: a float, or a linear colour struct (its guid and flag come first).
    """
    package = upackage.read_package(data)
    blob = bytearray(package.export_blobs[0])
    for name, value in values.items():
        vector = isinstance(value, tuple)
        index = package.find_name(name)
        tag = struct.pack("<ii", package.find_name("LinearColor" if vector else "FloatProperty"), 0)
        at = blob.find(struct.pack("<ii", index, 0)) if index >= 0 else -1
        at = blob.find(tag, at) if at >= 0 else -1
        if at < 0:
            raise LookError(f"the material stores no {name}")
        if vector:
            struct.pack_into("<4f", blob, at + 8 + 16 + 1, *value)
        else:
            struct.pack_into("<f", blob, at + 8 + 4 + 4 + 1, value)
    package.set_export_blob(0, bytes(blob))
    return package.to_bytes()


class PG1Writer:
    """Writes one player's packages. `read` gives a shipped PG1 package's bytes."""

    def __init__(self, read, folder: str, stem: str, archive, build: str = "MediumStrong",
                 shape: str = ""):
        """`build` is a key of `pg2look.BUILDS`; PG2's `archive` has its skeleton,
        unless `shape` names the PG1 body the meshes were modelled on."""
        self.read, self.out = read, Files()
        self.base = f"{folder}{stem}"
        self.pool, self.jobs = ThreadPoolExecutor(WORKERS), []
        short, name = pg2look.BUILDS[build]
        self.body = f"{BODIES}{BODY_NAMES[name]}.uasset"
        if shape:
            self.body = shape
            package, _, skel = skelmesh.read_package_mesh(read(shape))
            self.modelled = Skeleton(skel.refskel_raw, package.name_list())
            return
        package = pg2look.package(archive, pg2look.BODIES.format(short))
        self.modelled = Skeleton(pg2skel.find(package)[1].refskel, package.name_list())

    def textures(self, name: str, art: dict[str, Image.Image]) -> dict[str, str]:
        """New textures `<stem>_<name>_D/N/MARS`; {shipped texture: new texture}."""
        moved = {}
        for role, image in art.items():
            src = ALPHA_TEXTURE if role == "D" and image.mode == "RGBA" else TEXTURES[role]
            dst = f"{self.base}_{name}_{role}.uasset"
            data = appearance.clone_texture(self.read(src), src, dst)
            self.out.add(dst, b"", "texture")
            self.jobs.append((dst, self.pool.submit(uasset.replace_texture, data, image)))
            moved[TEXTURES[role]] = dst
        return moved

    def finish(self) -> Files:
        """The packages, once every texture has been compressed."""
        try:
            for dst, job in self.jobs:
                self.out.files[dst] = job.result()
        finally:
            self.pool.shutdown()
        return self.out

    def material(self, name: str, parent: str, sheet: Sheet) -> str:
        """A child of a shipped `Standard_Char` instance wearing `sheet`."""
        data = self.read(parent)
        new = self.textures(name, images(sheet))
        by_role = {}
        for parameter, texture in _parameters(data):
            role = {"Diffuse": "D", "Normal": "N", "MARS_Mask": "MARS"}.get(parameter)
            if role:
                by_role[texture] = new[TEXTURES[role]]
        if len(by_role) != 3:
            raise LookError(f"{parent} does not name the three textures of a character")
        dst = f"{self.base}_{name}_Mat.uasset"
        child = jersey.child_material(data, parent, dst, by_role)
        if parent == LENS_MATERIAL:             # it has neither limits nor lit edges
            return self.out.add(dst, child, "material")
        values = {**PLAIN_LIMITS, **FAINT_EDGES}
        if any(n.text == "Fresnel Color" for n in upackage.read_package(child).names):
            values.update(NO_SHEEN)
        return self.out.add(dst, _set_values(child, values), "material")

    def eyes(self, surface: Surface) -> str:
        sheet = pack([surface], [[_whole()]], 1024)
        texture = self.textures("Eyes", {"D": images(sheet)["D"]})[TEXTURES["D"]]
        data = self.read(EYE_MATERIAL)
        old = next(t for p, t in _parameters(data) if p == "Diffuse")
        dst = f"{self.base}_Eyes_Mat.uasset"
        data = appearance.clone_material(data, EYE_MATERIAL, dst, {old: texture})
        return self.out.add(dst, _set_values(data, {"MARS Direct value": (0.0, 1.0, 0.3, 0.5)}),
                            "material")

    def mesh(self, name: str, donor: str, sections: list[Piece], kind: str,
             swaps: dict[str, str] | None = None) -> str:
        """`sections`, one per donor section, in a copy of the donor's package."""
        data = self.read(donor)
        for src, dst in (swaps or {}).items():
            data = jersey.repoint_import(data, src, dst)
        pkg, export, skel = skelmesh.read_package_mesh(data)
        other, _, body = skelmesh.read_package_mesh(self.read(self.body))
        skel.refskel_raw = Skeleton(body.refskel_raw, other.name_list()).fitted(
            pkg.add_name, self.modelled)
        skel.bone_names, skel.bone_parents = body.bone_names, body.bone_parents
        lod = skel.lods[0]
        lod.active_bones = np.zeros(0, np.uint16)
        lod.required_bones = np.arange(len(body.bone_names), dtype=np.uint16)
        new = skelmesh.replace_lod0(skel, [to_section(p, skel.bone_names) for p in sections])
        pkg.set_export_blob(export, new.to_bytes())
        dst = f"{self.base}_{name}.uasset"
        appearance._rename_self(pkg, donor, dst)
        return self.out.add(dst, pkg.to_bytes(), kind)


def _whole() -> Piece:
    """A stand-in piece covering a whole sheet."""
    uv = np.array([[0, 0], [1, 0], [0, 1]], np.float32)
    points = np.pad(uv, ((0, 0), (0, 1)))
    zeros = np.zeros((3, 4), int)
    return Piece(points, points, points, np.ones(3), uv, zeros, zeros,
                 np.array([[0, 1, 2]]), [])


# --------------------------------------------------------------------------
# geometry
# --------------------------------------------------------------------------

def to_section(piece: Piece, bone_names: list[str]) -> skelmesh.NewSection:
    """A piece with its bones numbered for a skeleton; unknown ones go to the head."""
    index = {name: i for i, name in enumerate(bone_names)}
    table = np.array([index.get(name, index[SPARE_BONE]) for name in piece.bone_names])
    return skelmesh.NewSection(
        0, piece.tris, piece.positions, piece.normals, piece.tangents, piece.sign,
        piece.uvs, table[piece.bones], piece.weights)


@dataclass
class Skeleton:
    """A mesh's stored bones and the pose it was modelled in."""
    raw: bytes                  # bones (12 bytes each), poses (40 each), name table
    names: list[str]            # the name table of the package it is from

    def _poses(self) -> dict[str, int]:
        """{bone: where its pose is}."""
        count = struct.unpack_from("<i", self.raw)[0]
        return {self.names[struct.unpack_from("<i", self.raw, 4 + 12 * i)[0]]
                + f"#{struct.unpack_from('<i', self.raw, 8 + 12 * i)[0]}":
                8 + 12 * count + 40 * i for i in range(count)}

    def fitted(self, number_of, modelled: "Skeleton") -> bytes:
        """These bones for another package, posed as `modelled` is.

        Each build has a skeleton of its own shape, and a mesh is bent by the
        difference between the moving bones and the pose it stores. The ball is
        no part of the player and keeps its place.
        """
        out = bytearray(self.raw)
        count = struct.unpack_from("<i", self.raw)[0]
        table = 8 + 52 * count
        for start, rows in ((4, count),
                            (table + 4, struct.unpack_from("<i", self.raw, table)[0])):
            for at in range(start, start + 12 * rows, 12):
                struct.pack_into("<i", out, at,
                                 number_of(self.names[struct.unpack_from("<i", self.raw, at)[0]]))
        theirs = modelled._poses()
        for bone, at in self._poses().items():
            if bone in theirs and not bone.startswith("Bone__Ball"):
                out[at:at + 40] = modelled.raw[theirs[bone]:theirs[bone] + 40]
        return bytes(out)


def join(pieces: list[Piece]) -> Piece:
    """Several pieces as one."""
    names = list(dict.fromkeys(n for p in pieces for n in p.bone_names))
    index = {n: i for i, n in enumerate(names)}
    offsets = np.cumsum([0] + [len(p.positions) for p in pieces])
    return Piece(*(np.concatenate([getattr(p, k) for p in pieces]) for k in
                   ("positions", "normals", "tangents", "sign", "uvs")),
                 np.concatenate([np.array([index[n] for n in p.bone_names])[p.bones]
                                 for p in pieces]),
                 np.concatenate([p.weights for p in pieces]),
                 np.concatenate([p.tris + o for p, o in zip(pieces, offsets)]),
                 names, pieces[0].material, slot=pieces[0].slot)


def _split(piece: Piece, parts: int) -> list[Piece]:
    """A piece cut into `parts` runs of triangles, for slots that must be filled."""
    where = np.arange(len(piece.tris)) * parts // len(piece.tris)
    return [piece.keep(where == k) for k in range(parts)]


def dressed(writer: PG1Writer, painter: Painter, name: str, pieces: list[Piece],
            materials: list[str] | None = None, donor: str = CLOTH_MATERIAL
            ) -> tuple[str, list[Piece]]:
    """One PG1 material for pieces that may wear several PG2 ones.

    Returns the material and the pieces with their UVs on its sheet.
    `materials` paints them with others (the away kit) on the same layout.
    """
    materials = materials or [p.material for p in pieces]
    if len(set(materials)) == 1 and materials[0].startswith(ROOT):
        return materials[0], list(pieces)       # PG1's own already
    groups: dict[str, list[int]] = {}
    for i, p in enumerate(pieces):
        groups.setdefault(p.material, []).append(i)
    paint = [painter.surface(materials[members[0]], pieces[members[0]])
             for members in groups.values()]
    if donor != LENS_MATERIAL:              # only lenses are see-through
        paint = [replace(s, alpha=None) for s in paint]
    sheet = pack(paint, [[pieces[i] for i in members] for members in groups.values()])
    moved = list(pieces)
    for k, members in enumerate(groups.values()):
        for i in members:
            p = pieces[i]
            moved[i] = Piece(p.positions, p.normals, p.tangents, p.sign, sheet.move(k, p.uvs),
                             p.bones, p.weights, p.tris, p.bone_names, p.material, slot=p.slot)
    return writer.material(name, donor, sheet), moved


# --------------------------------------------------------------------------
# whole looks
# --------------------------------------------------------------------------

def is_eyes(painter: Painter, piece: Piece) -> bool:
    return not piece.material.startswith(ROOT) and \
        painter.material(piece.material).family in pg2look.EYE_FAMILIES


def is_lens(painter: Painter, piece: Piece) -> bool:
    return painter.material(piece.material).family in pg2look.LENSES


def write_head(writer: PG1Writer, painter: Painter, look: Look) -> None:
    eyes = [p for p in look.head if is_eyes(painter, p)]
    lens = [p for p in look.head if is_lens(painter, p)]
    skin = [p for p in look.head if not is_eyes(painter, p) and not is_lens(painter, p)]
    if not skin:
        raise LookError(f"{look.name}'s head has no skin")
    material, skin = dressed(writer, painter, "Head", skin, donor=SKIN_MATERIAL)
    if eyes:
        eye_material = writer.eyes(painter.surface(eyes[0].material))
        parts = [join(eyes), join(skin)]    # the container's order: eyes, then skin
    else:
        eye_material, parts = material, _split(join(skin), 2)
    donor, swaps = HEAD, {SKIN_MATERIAL: material, HEAD_EYES: eye_material}
    if lens:                                # another container: lens, skin, eyes
        glass, lens = dressed(writer, painter, "Lens", lens, donor=LENS_MATERIAL)
        donor, parts = LENS_HEAD, [join(lens), *reversed(parts)]
        swaps = dict(zip(LENS_HEAD_SLOTS, (glass, material, eye_material)))
    writer.out.head = writer.mesh("Head", donor, parts, "head", swaps)


def write_body(writer: PG1Writer, painter: Painter, look: Look) -> None:
    material, body = dressed(writer, painter, "Body", look.body, donor=SKIN_MATERIAL)
    writer.out.skin = material
    writer.out.body = writer.mesh("Body", writer.body, [join(body)], "body")


def write_outfit(writer: PG1Writer, painter: Painter, look: Look, away: Look | None = None) -> None:
    """The clothes. `away` is the same clothes in the away colours."""
    cloth, shoes = look.cloth, look.shoes
    material, cloth_moved = dressed(writer, painter, "Cloth", cloth)
    writer.out.cloth = {"home": material, "away": material}
    if away is not None and [p.material for p in away.cloth] != [p.material for p in cloth]:
        writer.out.cloth["away"], _ = dressed(
            writer, painter, "ClothAway", cloth, [p.material for p in away.cloth])
    shoes_moved: list[Piece] = []
    writer.out.shoes = dict(writer.out.cloth)
    if shoes:
        material, shoes_moved = dressed(writer, painter, "Shoes", shoes)
        writer.out.shoes = {"home": material, "away": material}
        if away is not None and [p.material for p in away.shoes] != [p.material for p in shoes]:
            writer.out.shoes["away"], _ = dressed(
                writer, painter, "ShoesAway", shoes, [p.material for p in away.shoes])
    worn = join(cloth_moved)
    if shoes_moved:
        parts = [*_split(worn, 2), join(shoes_moved)]
    else:
        parts = _split(worn, 3)             # one-piece outfits bring their own shoes
    build = pg2look.BUILDS[look.build][1]
    donor = f"{OUTFITS}Outfit_02a_{NO_SMALL_STRONG.get(build, build)}.uasset"
    writer.out.outfit = writer.mesh("Outfit", donor, parts, "outfit")


def convert(read, painter: Painter, look: Look, folder: str, stem: str,
            away: Look | None = None) -> Files:
    """A whole PG2 look as PG1 packages in `folder`, named from `stem`."""
    writer = PG1Writer(read, folder, stem, painter.archive, look.build)
    write_head(writer, painter, look)
    write_body(writer, painter, look)
    write_outfit(writer, painter, look, away)
    return writer.finish()


# --------------------------------------------------------------------------
# card pictures
# --------------------------------------------------------------------------

# PG2's card is a leaning frame: how far its top sits to the right of its foot,
# and the upright part of it, as shares of the picture.
CARD_LEAN = 50 / 266
CARD_INNER = (0.012, 0.0, 0.80, 1.0)


def _contain(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    """`image` as large as fits, centred on a clear sheet."""
    scale = min(size[0] / image.width, size[1] / image.height)
    small = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))),
                         Image.LANCZOS)
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.paste(small, ((size[0] - small.width) // 2, (size[1] - small.height) // 2))
    return out


def upright_card(card: Image.Image, size: tuple[int, int]) -> Image.Image:
    """PG2's leaning card as PG1's upright one: straightened, then cropped to fit."""
    w, h = card.size
    lean = CARD_LEAN * w
    # Each row slides left by its share of the lean.
    flat = card.convert("RGBA").transform(
        (w, h), Image.AFFINE, (1, -lean / h, lean, 0, 1, 0), Image.BICUBIC)
    flat = flat.crop((round(CARD_INNER[0] * w), 0, round(CARD_INNER[2] * w), h))
    scale = max(size[0] / flat.width, size[1] / flat.height)
    big = flat.resize((round(flat.width * scale), round(flat.height * scale)), Image.LANCZOS)
    left = (big.width - size[0]) // 2
    return big.crop((left, 0, left + size[0], size[1]))


def card_pictures(painter: Painter, parameters: str) -> dict[str, Image.Image]:
    """PG1's card pictures for a PG2 player: {icon property or "twin": picture}."""
    blueprint = pg2look.Blueprint(painter.archive, parameters)

    def picture(*keys):
        for key in keys:
            path = blueprint.get(key)
            if path:
                try:
                    image = np.asarray(painter.image(path))
                except (KeyError, LookError):
                    continue
                if image.dtype.kind == "f":
                    image = _byte(image)
                return Image.fromarray(image).convert("RGBA")
        return None

    out = {}
    card = picture("CardWidgetImageUnselected", "CardWidgetImageSelected")
    if card is not None:
        out[roster.LOBBY_ICON] = upright_card(card, (400, 778))
        out[roster.ROUND_ICON] = _contain(card, (209, 442))
    for slot, keys in ((roster.LEVELUP_ICON, ("LobbyIconOff", "LevelupIcon")),
                       ("twin", ("LobbyIconOn", "LobbyIconOff"))):
        icon = picture(*keys)
        if icon is not None:
            out[slot] = _contain(icon, (106, 106))
    return out


def write_cards(read, pictures: dict[str, Image.Image], stem: str
                ) -> tuple[dict[str, bytes], dict[str, str]]:
    """New card textures named for `stem`: their packages, and {property: asset}."""
    files, paths = {}, {}
    off, on = appearance.NAMEPLATE_TWIN
    for slot, _, directory, pattern in appearance.ICON_SLOTS:
        for key, src_name, dst_name in (
                (slot, pattern.format(name=CARD_DONOR), pattern.format(name=stem)),
                *([("twin", pattern.format(name=CARD_DONOR).removesuffix(off) + on,
                    pattern.format(name=stem).removesuffix(off) + on)]
                  if slot == roster.LEVELUP_ICON else [])):
            if key not in pictures:
                continue
            src, dst = f"{directory}{src_name}.uasset", f"{directory}{dst_name}.uasset"
            files[dst] = uasset.replace_texture(appearance.clone_texture(read(src), src, dst),
                                                pictures[key])
            if key == slot:
                paths[slot] = dst
    return files, paths


def paths(files: Files) -> dict[str, str]:
    """The soft paths a player's blueprint must name to wear `files`, by slot."""
    out = {roster.HEAD_MESH: files.head, roster.BODY_MESH: files.body,
           roster.OUTFIT_MESH: files.outfit, roster.SKIN_MATERIAL: files.skin}
    for side, group in (("home", appearance.HOME_OUTFIT), ("away", appearance.AWAY_OUTFIT)):
        out[f"{group}.{appearance.CLOTH_MATERIAL}"] = files.cloth.get(side, "")
        out[f"{group}.{appearance.SHOES_MATERIAL}"] = files.shoes.get(side, "")
    return {slot: appearance.soft_path(asset) for slot, asset in out.items() if asset}


def wear(data: bytes, asset: str, slots: dict[str, str], template: bytes,
         order: list[str] | None = None) -> bytes:
    """A player's blueprint naming other parts. `slots` is what `paths` returns.

    A variant (a player's other-team card) inherits parts it does not store, even
    single fields of a kit; those it gets copied from `template` first.
    """
    player = roster.parse_player(data, asset)
    if player is None:
        raise LookError(f"{asset} is not a player")
    missing = {slot.split(".")[0] for slot in slots} - set(player.by_name)
    editor, slots = roster.PlayerEditor(data, asset), dict(slots)
    for group in {s.split(".")[0] for s in slots if "." in s} - missing:
        fields = (appearance.CLOTH_MATERIAL, appearance.SHOES_MATERIAL)
        stored = {f"{group}.{f}": editor.struct_asset_path(group, f) for f in fields}
        if any(s in stored and not stored[s] for s in slots):
            missing.add(group)
            slots = {**{k: v for k, v in stored.items() if v}, **slots}
    if missing:
        data = animations.copy_properties(data, {name: template for name in missing}, order, asset)
    editor = roster.PlayerEditor(data, asset)
    for slot, path in slots.items():
        group, _, field_name = slot.partition(".")
        if field_name:
            editor.set_struct_asset_path(group, field_name, path)
        else:
            editor.set_asset_path(slot, path)
    return editor.to_bytes()
