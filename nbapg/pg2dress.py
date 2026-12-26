"""PG1 looks as PG2 packages: a head, clothes and materials PG2 can wear.

PG2 still ships the shader PG1 draws people with (`Standard_Char`, on its
default player and a few legends), so a PG1 player keeps the materials they
have in PG1: the same three textures and the same numbers, in small children of
three materials PG2 ships.

PG2 picks the body itself, by build. Both games use the same bodies but lay the
skin out differently, so PG1's skin is painted onto PG2's layout. PG2's bodies
also leave out what its own heads and shirts cover, the neck and the chest, which
PG1's lower collars show; those parts of PG1's body go into the head mesh.
"""

from __future__ import annotations

import copy
import struct
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from . import crosslook, pg1look, pg2, pg2look, pg2pkg, pg2port, pg2skel, pg2tex, roster, skelmesh
from .pg2look import Look, LookError, Piece

PLAYERS = "Characters/Models/Players/"
CURRY = PLAYERS + "120_Stephen_Curry/120_Stephen_Curry"
IVERSON = PLAYERS + "001_Allen_Iverson/001_Allen_Iverson"
# PG1's three material set-ups, as PG2 ships them.
PARENTS = {"skin": CURRY + "_Mat", "cloth": IVERSON + "_Cloth_White_Mat",
           "shoes": CURRY + "_Shoes_Mat"}
# The one material PG2 has whose picture cuts holes, for hair; and its clear lens.
SLITS = "Characters/Player/Vanity_Items_DLC_01/Materials/DeAndre_Jordan_01/"
PARENTS["cut"] = SLITS + "M_Van_DeAndre_Jordan_01_Glasses_Inst"
CUT_SLOTS = {"Diffuse": "Difusse / Opacity", "Normal": "Normals", "MARS_Mask": "MARS_Mask"}
CUT_TEXTURE = SLITS + "Vanity_DeAndre_Jordan_outfit_1_D"
CUT_LOOK = {"Opacity Contrast": 0.0, "Roughness": 0.7, "Specular": 0.3}
LENS = PLAYERS + "026_James_Worthy/M_Glasses_026_James_Worthy_Inst"
TEXTURES = {"Diffuse": CURRY + "_D", "Normal": CURRY + "_N", "MARS_Mask": CURRY + "_Mars"}
SUFFIX = {"Diffuse": "D", "Normal": "N", "MARS_Mask": "MARS"}
SHEET = 1024                                    # both games' character sheets
# Small packages used as containers.
CHILD = PLAYERS + "052_Spudd_Webb/052_Spudd_Webb_Head_Mat"
MESH = PLAYERS + "264_Wilson_Chandler/264_Wilson_Chandler_Head"
CONFIG = "Characters/Player/Outfits/Torso/2017_2018/neck_03/2017-18_Shirt_Vneck"
WEARER = "Characters/Blueprints/Parameters/104_LeBron_James"     # stores every part
UNCOVERED = 0.35                                # skin this far (cm) from PG2's body is missing there
CARD_ART = {"card": "UI/Textures/Character_Cards/Cards_104_Lebron_James",
            "card_on": "UI/Textures/Character_Cards/Cards_104_Lebron_James_On",
            "icon": "UI/Textures/Lobby/CharacterIcons/NameChar_104_Lebron_James_Off",
            "icon_on": "UI/Textures/Lobby/CharacterIcons/NameChar_104_Lebron_James_On"}
CARD_SLOTS = {"CardWidgetImageUnselected": "card", "CardWidgetImageSelected": "card_on",
              "LobbyIconOff": "icon", "LobbyIconOn": "icon_on", "LevelupIcon": "icon"}
CARD_ORDER = tuple(CARD_SLOTS)


@dataclass
class Files:
    """New packages by content path ({extension: bytes}), and what to wear."""
    files: dict[str, dict[str, bytes]] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)
    slots: dict[str, str] = field(default_factory=dict)     # blueprint property -> asset

    def add(self, asset: str, parts: tuple, kind: str) -> str:
        self.files[asset] = {ext: data for ext, data in
                             zip((".uasset", ".uexp", ".ubulk"), parts) if data}
        self.kinds[asset] = kind
        return asset


# --------------------------------------------------------------------------
# skin on PG2's layout
# --------------------------------------------------------------------------

_LAYOUTS: dict[tuple, tuple] = {}


def _frames(piece: Piece) -> np.ndarray:
    """(V, 9): tangent, bitangent and normal of each vertex."""
    n = piece.normals / np.maximum(np.linalg.norm(piece.normals, axis=1, keepdims=True), 1e-6)
    t = piece.tangents - n * (piece.tangents * n).sum(1, keepdims=True)
    t = t / np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-6)
    return np.concatenate([t, np.cross(n, t) * piece.sign[:, None], n], 1)


def body_layout(source: Piece, target: Piece, key: str, size: int = SHEET) -> tuple:
    """For each texel of the target's sheet: where the same skin is on the
    source's, and how to turn a normal from one to the other.

    Returns (mask, uv (N, 2), turn (N, 2, 2)). The bodies never change, so the
    answer is kept.
    """
    if (key, size) in _LAYOUTS:
        return _LAYOUTS[key, size]
    values = np.concatenate([target.positions, _frames(target)], 1)
    image = pg2look.uv_map(target.uvs, np.concatenate(
        [values, np.ones((len(values), 1))], 1).astype(np.float32), target.tris, size)
    mask = image[..., -1] > 0.5
    points, wanted = image[mask][:, :3], image[mask][:, 3:12].reshape(-1, 3, 3)
    surface = pg2port.Surface(source.positions, source.tris, source.uvs)
    chunks = np.array_split(points, 8)
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(surface.closest, chunks))
    tri, bary = (np.concatenate([f[k] for f in found]) for k in (0, 1))
    uv = surface.uv(tri, bary)
    frames = _frames(source)[source.tris[tri]]
    have = (frames * bary[..., None]).sum(1).reshape(-1, 3, 3)
    turn = np.einsum("nik,njk->nij", wanted[:, :2], have[:, :2]).astype(np.float32)
    _LAYOUTS[key, size] = mask, uv, turn
    return _LAYOUTS[key, size]


def relay(image: np.ndarray, layout: tuple, normal: bool = False) -> np.ndarray:
    """A skin sheet (H, W, C) moved to the target's layout."""
    mask, uv, turn = layout
    out = np.zeros((*mask.shape, image.shape[2]), np.float32)
    texels = pg2look._bilinear(image, uv)
    if normal:
        xy = np.einsum("nij,nj->ni", turn, texels[:, :2] * 2 - 1)
        texels = texels.copy()
        texels[:, :2] = xy / 2 + 0.5
    out[mask] = texels
    out[~mask] = (0.5, 0.5, 1.0, 1.0)[:image.shape[2]] if normal else texels.mean(0)
    return out


# --------------------------------------------------------------------------
# packages
# --------------------------------------------------------------------------

def _game(asset: str) -> str:
    return "/Game/" + asset


class PG2Writer:
    """Writes one player's PG2 packages under `folder` + `stem`."""

    def __init__(self, archive, folder: str, stem: str, read=None, body: str = "",
                 build: str = "MediumStrong"):
        """`build` is a key of `pg2look.BUILDS`; `body` is the PG1 body whose
        skeleton the meshes were modelled on, read with `read`."""
        self.archive, self.out = archive, Files()
        self.body = pg2look.BODIES.format(pg2look.BUILDS[build][0])
        self.modelled = None
        if body:
            package, _, skel = skelmesh.read_package_mesh(read(pg1look.asset_of(body)))
            self.modelled = crosslook.Skeleton(skel.refskel_raw, package.name_list())
        self.base = f"{folder}{stem}"
        self.pool, self.jobs = ThreadPoolExecutor(crosslook.WORKERS), []

    def clone(self, source: str, name: str) -> tuple[str, pg2pkg.Package]:
        """A renamed copy of a shipped package, not yet stored."""
        asset = f"{self.base}_{name}"
        pkg = pg2look.package(self.archive, source)
        pkg.rename_package(_game(source), _game(asset))
        return asset, pkg

    def texture(self, name: str, source: str, image: Image.Image, asset: str = "") -> str:
        """A copy of shipped texture `source` showing `image`."""
        asset = asset or f"{self.base}_{name}"
        pkg = pg2look.package(self.archive, source)
        pkg.rename_package(_game(source), _game(asset))
        bulk = self.archive.read_file(source + ".ubulk") \
            if source + ".ubulk" in self.archive.files else b""

        def fill():
            done = pg2tex.replace_in(pkg, bulk, image)
            return (*pkg.to_parts(), done)

        self.out.add(asset, (), "texture")
        self.jobs.append((asset, self.pool.submit(fill)))
        return asset

    def finish(self) -> Files:
        try:
            for asset, job in self.jobs:
                self.out.add(asset, job.result(), "texture")
        finally:
            self.pool.shutdown()
        return self.out

    def material(self, name: str, role: str, textures: dict[str, str], params: dict) -> str:
        """A child of PG2's `role` material with other textures and numbers."""
        asset, pkg = self.clone(CHILD, name)
        props = pkg.properties(0)
        old = {}
        for item in props.find("TextureParameterValues").value.items:
            fields = {p.name: p for p in item}
            info = next(p for p in fields["ParameterInfo"].value if p.name == "Name")
            slot = next(k for k in textures if k not in old)
            old[slot] = pg2look.content(pkg.object_path(fields["ParameterValue"].value.index))
            info.value = slot
        known, _ = pg2look._settings(pg2look.package(self.archive, PARENTS[role]))
        for kind, wanted in (("ScalarParameterValues", (int, float)),
                             ("VectorParameterValues", tuple)):
            rows = props.find(kind).value.items
            sample, rows[:] = rows[0], []
            for key, value in params.items():
                if key not in known or not isinstance(value, wanted) \
                        or isinstance(known[key], tuple) != isinstance(value, tuple):
                    continue
                row = copy.deepcopy(sample)
                for p in row:
                    if p.name == "ParameterInfo":
                        next(q for q in p.value if q.name == "Name").value = key
                    elif p.name == "ParameterValue":
                        p.value = pg2pkg.Native(p.value.struct, list(value)) \
                            if isinstance(value, tuple) else float(value)
                rows.append(row)
        props.remove("BasePropertyOverrides")
        props.remove("TextureStreamingData")
        parent = pg2look.content(props.get("Parent"))
        props.commit()
        for before, after in ((parent, PARENTS[role]), *((old[k], textures[k]) for k in old)):
            if not pkg.replace_path(_game(before), _game(after)):
                raise LookError(f"the material container does not name {before}")
        return self.out.add(asset, pkg.to_parts(), "material")

    def mesh(self, name: str, parts: list[tuple[Piece, str]], kind: str) -> str:
        """A skeletal mesh of (piece, material) parts, one slot each."""
        asset, pkg = self.clone(MESH, name)
        export, skel = pg2skel.find(pkg)
        other = pg2look.package(self.archive, self.body)
        _, body = pg2skel.find(other)
        skel.refskel = crosslook.Skeleton(body.refskel, other.name_list()).fitted(
            pkg.add_name, self.modelled)
        skel.bone_names, skel.bone_parents = body.bone_names, body.bone_parents
        lod = skel.lods[0]
        lod.active_bones = np.zeros(0, np.uint16)
        lod.required_bones = np.arange(len(body.bone_names), dtype=np.uint16)
        size = len(skel.materials) // 2
        row = skel.materials[:size]
        old = [struct.unpack_from("<i", skel.materials, k * size)[0] for k in range(2)]
        paths = [pg2look.content(pkg.object_path(i)) for i in old]
        refs: dict[str, int] = {}
        for _, material in parts:
            if material in refs:
                continue
            if paths:                           # rename the container's own first
                pkg.replace_path(_game(paths.pop(0)), _game(material))
                refs[material] = old[len(refs)]
            else:
                refs[material] = pkg.import_object(_game(material), "MaterialInstanceConstant")
                pkg.add_dependency(export, refs[material])
        skel.materials = b"".join(struct.pack("<i", refs[m]) + row[4:] for _, m in parts)
        sections = []
        for slot, (piece, _) in enumerate(parts):
            section = crosslook.to_section(piece, skel.bone_names)
            section.material_index = slot
            sections.append(section)
        new = pg2skel.replace_lod0(skel, sections)
        pkg.set_raw_payload(export, new.to_bytes())
        return self.out.add(asset, pkg.to_parts(), kind)

    def config(self, name: str, mesh: str) -> str:
        """The class PG2 reads a garment's six builds from; all are this mesh."""
        asset, pkg = self.clone(CONFIG, name)
        props = pkg.properties(pkg.default_object())
        for p in props.items:
            if p.name == "MeshesAP":
                p.value = pg2pkg.SoftPath(_soft(mesh))
        props.commit()
        return self.out.add(asset, pkg.to_parts(), "config")


def _soft(asset: str) -> str:
    return f"/Game/{asset}.{asset.rsplit('/', 1)[-1]}"


# --------------------------------------------------------------------------
# whole looks
# --------------------------------------------------------------------------

def _picture(image: np.ndarray) -> Image.Image:
    return Image.fromarray(crosslook._byte(image))


class Dresser:
    """Turns one PG1 look into PG2 packages."""

    def __init__(self, archive, painter: pg1look.Painter, folder: str, stem: str, look: Look):
        self.archive, self.painter = archive, painter
        self.writer = PG2Writer(archive, folder, stem, painter.read, look.shape, look.build)
        self._made: dict[str, str] = {}
        self._body: Piece | None = None

    def material(self, name: str, source: str, layout: tuple | None = None,
                 cut: bool = False) -> str:
        """PG2's version of a PG1 material, made once. `layout` moves the skin; `cut`
        keeps the holes its picture cuts."""
        key = f"{source}|{layout is not None}|{cut}"
        if key in self._made:
            return self._made[key]
        m = self.painter.material(source)
        role = m.role if m.role in PARENTS else "skin"
        images = {k: self.painter.image(m.textures.get(k, "")) for k in TEXTURES}
        params = dict(m.params)
        if m.role == "other" or images["Diffuse"] is None:
            paint = self.painter.surface(source)        # eyes and the odd accessory
            sheet = crosslook.pack([paint], [[crosslook._whole()]], paint.rgb.shape[0])
            art = crosslook.images(sheet)
            images = {k: np.asarray(art[SUFFIX[k]].convert("RGBA"), np.float32) / 255
                      for k in TEXTURES}
            params = dict(crosslook.PLAIN_LIMITS)
        if cut:
            role, params = "cut", dict(CUT_LOOK)
            tint = m.params.get("Diffuse Tint")
            if tint:
                paint = pg2look.to_linear(images["Diffuse"][..., :3]) * np.float32(tint[:3])
                images["Diffuse"] = np.dstack([pg2look.to_srgb(paint), images["Diffuse"][..., 3]])
        plain = {"Normal": (0.5, 0.5, 1.0, 1.0), "MARS_Mask": (0.0, 1.0, 0.5, 0.5)}
        textures = {}
        for slot, image in images.items():
            if image is None:
                image = np.broadcast_to(np.array(plain[slot], np.float32), (8, 8, 4))
            if layout is not None:
                image = relay(image, layout, slot == "Normal")
            donor = CUT_TEXTURE if cut and slot == "Diffuse" else TEXTURES[slot]
            textures[CUT_SLOTS[slot] if cut else slot] = self.writer.texture(
                f"{name}_{SUFFIX[slot]}", donor, _picture(image))
        self._made[key] = self.writer.material(f"{name}_Mat", role, textures, params)
        return self._made[key]

    def head(self, look: Look) -> str:
        parts = []
        for piece in look.head:
            m = self.painter.material(piece.material)
            if not piece.material:
                continue
            if m.family == "testTrans":
                parts.append((piece, LENS))
                continue
            holes = pg2look.holed(piece, self.painter.surface(piece.material).alpha)
            for mask, cut in ((~holes, False), (holes, True)):
                if mask.any():
                    parts.append((piece.keep(mask), self.material(
                        f"Head{len(parts)}", piece.material, cut=cut)))
        if not parts:
            raise LookError(f"{look.name}'s head has no skin")
        skin = next((k for k, (p, _) in enumerate(parts) if p.material == look.skin), None)
        body = pg2port.Surface(self.body(look).positions, self.body(look).tris)
        neck = []
        for p in look.body:
            middles = p.positions[p.tris].mean(1)
            missing = body.closest(middles)[2] > UNCOVERED
            if missing.any():
                neck.append(p.keep(missing))
        if neck and skin is not None:
            parts[skin] = crosslook.join([parts[skin][0], *neck]), parts[skin][1]
        elif neck:
            parts.append((crosslook.join(neck), self.material("Neck", look.skin)))
        return self.writer.mesh("Head", parts, "head")

    def body(self, look: Look) -> Piece:
        """PG2's body of the same build."""
        if self._body is None:
            self._body = pg2look.read_pieces(self.archive, pg2look.BODIES.format(
                pg2look.BUILDS[look.build][0]), ["-"])[0]
        return self._body

    def skin(self, look: Look) -> str:
        body, target = crosslook.join(look.body), self.body(look)
        layout = body_layout(body, target, f"{look.build} {len(body.positions)}")
        return self.material("Body", look.skin, layout)

    def garment(self, part: str, home: list[Piece], away: list[Piece], slots: int = 1) -> None:
        """A garment: its meshes, and its materials for each kit."""
        worn = crosslook.join(home)
        material = self.material(part, home[0].material)
        parts = [(p, material) for p in crosslook._split(worn, slots)]
        out = self.writer.out.slots
        out[f"DefaultOutfit{part}Mesh"] = self.writer.config(
            f"{part}_Set", self.writer.mesh(part, parts, "garment"))
        other = self.material(f"{part}Away", away[0].material)
        for name in (part, "Socks") if part == "Shoes" else (part,):
            out[f"DefaultOutfit{name}Material.HomeMaterialInstanceAP"] = material
            out[f"DefaultOutfit{name}Material.AwayMaterialInstanceAP"] = other

    def dress(self, look: Look, away: Look) -> Files:
        out = self.writer.out.slots
        out["HeadMeshAP"] = self.head(look)
        out["SkinMaterialInstanceAP"] = self.skin(look)
        out["BodyType"] = look.build

        def part(of: Look, slot: int) -> list[Piece]:
            return [p for p in of.cloth + of.shoes if p.slot == slot]

        shoes = [part(k, pg1look.SHOES) for k in (look, away)]
        shorts = [part(k, pg1look.SHORTS) for k in (look, away)]
        if not shoes[0]:                                # a suit is two pieces, shoes included
            halves = [crosslook._split(crosslook.join(k), 2) for k in shorts]
            shorts, shoes = [[h[0]] for h in halves], [[h[1]] for h in halves]
        self.garment("Chest", part(look, pg1look.SHIRT), part(away, pg1look.SHIRT))
        self.garment("Thighs", *shorts)
        self.garment("Shoes", *shoes, slots=2)
        return self.writer.finish()


def convert(archive, painter: pg1look.Painter, parameters: str, folder: str, stem: str) -> Files:
    """A PG1 player's whole look as PG2 packages in `folder`, named from `stem`."""
    look = pg1look.player_look(painter.read, parameters)
    away = pg1look.player_look(painter.read, parameters, True)
    return Dresser(archive, painter, folder, stem, look).dress(look, away)


# --------------------------------------------------------------------------
# card pictures
# --------------------------------------------------------------------------

def leaning_card(card: Image.Image, frame: Image.Image) -> Image.Image:
    """PG1's upright card in the leaning shape of PG2's card `frame`."""
    w, h = frame.size
    lean = crosslook.CARD_LEAN * w
    left, right = (round(crosslook.CARD_INNER[k] * w) for k in (0, 2))
    inner = right - left
    card = card.convert("RGBA")
    scale = max(inner / card.width, h / card.height)
    big = card.resize((max(inner, round(card.width * scale)), max(h, round(card.height * scale))),
                      Image.LANCZOS)
    x, y = (big.width - inner) // 2, (big.height - h) // 8       # the head is near the top
    flat = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    flat.paste(big.crop((x, y, x + inner, y + h)), (left, 0))
    out = np.asarray(flat.transform((w, h), Image.AFFINE, (1, lean / h, -lean, 0, 1, 0),
                                    Image.BICUBIC)).copy()
    out[..., 3] = np.minimum(out[..., 3], np.asarray(frame.convert("RGBA"))[..., 3])
    return Image.fromarray(out)


def write_cards(archive, painter: pg1look.Painter, parameters: str, stem: str) -> Files:
    """A PG1 player's card pictures as PG2 textures named for `stem`."""
    blueprint = pg1look.Blueprint(painter.read, parameters)
    art = {}
    lobby, level = blueprint.get(roster.LOBBY_ICON), blueprint.get(roster.LEVELUP_ICON)
    for key, path in (("card", lobby), ("card_on", lobby), ("icon", level), ("icon_on", level)):
        try:
            art[key] = painter.picture(path) if path else None
        except (KeyError, ValueError):
            art[key] = None
    if level and art["icon_on"] is not None:
        twin = pg1look.asset_of(level).removesuffix(".uasset")
        off, on = "_Off", "_On"
        for name in (twin.removesuffix(off) + on, twin + on):
            try:
                art["icon_on"] = painter.picture(name + ".uasset")
                break
            except (KeyError, ValueError):
                continue
    writer = PG2Writer(archive, "", stem)
    made = {}
    for key, image in art.items():
        if image is None:
            continue
        source = CARD_ART[key]
        frame = archive.texture(source)
        image = leaning_card(image, frame) if key.startswith("card") else \
            crosslook._contain(image, frame.size)
        folder, name = source.rsplit("/", 1)
        prefix = "Cards" if key.startswith("card") else "NameChar"
        suffix = {"card": "", "card_on": "_On", "icon": "_Off", "icon_on": "_On"}[key]
        made[key] = writer.texture("", source, image, f"{folder}/{prefix}_{stem}{suffix}")
    out = writer.finish()
    out.slots = {slot: made[key] for slot, key in CARD_SLOTS.items() if key in made}
    return out


# --------------------------------------------------------------------------
# the player's blueprint
# --------------------------------------------------------------------------

# PG2's ratings and the PG1 ones that mean the same. PG1 has no gameplay speed or
# stamina rating, only the 0-10 on the card.
RATINGS = {"DNK": "DunkStat", "PT2": "TwoPointShotStat", "PT3": "ThreePointContest",
           "STL": "StealStat", "BLK": "BlockStat", "RBD": "ReboundStat", "STM": ""}
SPEEDS = ((4, 42), (7, 62), (10, 91))           # PG2 only ever ships these three


def ratings(blueprint: pg1look.Blueprint) -> dict[str, float]:
    """PG2 field values for a PG1 player: ratings, build and season figures."""
    out = {}
    for card, gameplay in RATINGS.items():
        value = blueprint.get(gameplay) if gameplay else None
        if not isinstance(value, (int, float)):
            value = blueprint.get(card)
            value = value * 10 if isinstance(value, (int, float)) else None
        if value is not None:
            out[card] = int(max(25, min(75, value)))
    speed = blueprint.get("SPD")
    if isinstance(speed, (int, float)):
        out["SPD"] = next((v for top, v in SPEEDS if speed <= top), 91)
    for ours, theirs in pg2.DIRECT_FIELDS.items():
        value = blueprint.get(theirs)
        if isinstance(value, (int, float)):
            out[ours] = value
    return out


def wear(archive, parts: tuple[bytes, bytes], slots: dict[str, str]) -> tuple[bytes, bytes]:
    """A PG2 player's blueprint naming other parts. Parts the player inherits
    are stored first, shaped as LeBron James's blueprint stores them."""
    pkg = pg2pkg.Package.from_parts(*parts)
    props = pkg.properties(pkg.default_object())
    shape = pg2look.package(archive, WEARER)
    model = shape.properties(shape.default_object())
    for slot, value in sorted(slots.items()):  # the same bytes however it was stored
        group = slot.split(".")[0]
        if props.find(group) is None:
            found = model.find(group)
            if found is None:                           # every garment is stored alike
                found = model.find("DefaultOutfitChestMesh")
            fresh = copy.deepcopy(found)
            fresh.name = group
            props.items.append(fresh)
        if slot == "BodyType":
            props.set(slot, f"ENB2CharacterBody::{value}")
        elif group.endswith("Mesh"):
            path = f"/Game/{value}"
            stem = value.rsplit("/", 1)[-1]
            index = pkg.import_object(f"{path}.{stem}_C", "BlueprintGeneratedClass")
            outer = pkg.imports[-index - 1].outer_index
            pkg.add_import(path, f"{stem}_C", outer, f"Default__{stem}_C")
            props.find(slot).value = pg2pkg.ObjectRef(index)
        else:
            props.find(slot).value = pg2pkg.SoftPath(_soft(value))
    props.commit()
    return pkg.to_parts()
