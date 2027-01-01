"""Clothes of the user's own, added to PG2's closet beside the ones it ships.

PG2 finds clothes through a plain list: `Data/DefaultContentInstallable` holds a
`VanityItems` array of 495 soft class paths, the same way it holds the players. A
new item is a renamed copy of a shipped one's small blueprint, with its own
`ItemID`, pictures and material, plus a line in that list. The shape is the
shipped mesh, or one made elsewhere and given for each build (`make`'s `meshes`);
no shipped file but the list is changed.

`Data/DefaultContentVanityItems` is a second list, of the 15 items a new game
starts from. The game's own error text warns against changing how many it holds,
so it is left alone.

What a player owns is in the save, by `ItemID` (`UnlockedVanityItems`), and so is
what each character wears (`VanityItemsConfigured`). A new item therefore has to
be put in the save once (`owned`), and its number must never change.

Most of PG2's clothes have one full colour sheet, which is what the user paints.
The ones the shader colours from a mask are not offered.
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from . import crosslook, pg2, pg2dress, pg2look, pg2pkg, pg2save, pg2skel, render3d
from .pg2look import Item, LookError, Piece

LIST = "Data/DefaultContentInstallable"
ITEMS_SHIPPED = "VanityItems/"
ITEMS, ART = "VanityItems/Custom/", "Characters/Player/Vanity_Items/Custom/"
CARDS = "UI/Textures/CardsCollection/Vanity_Items/"
CARD = CARDS + "VI_TShirts_Curry_02_Off"        # the package new card pictures go in
CODES = {"Shirt": "S", "Jacket": "J", "Trousers": "T", "Shorts": "P", "Shoes": "B",
         "Outfit": "O"}
FIRST = 500                                     # PG2's own numbers stop at 91
FREE = "EItemBloodline::CoreGame"
SHEETS = ("Diffuse", "Normals", "Mars")         # colour; bumps; metal, AO, roughness, specular
CARD_PICTURES = ("VanityCardWidgetImageUnselected", "VanityCardWidgetImageSelected")
BUILD = "MediumSlim"                            # whose size pictures and logos are made on


@dataclass
class Base:
    """A shipped item a new one can be made from."""
    asset: str
    kind: str
    name: str
    material: str
    picture: str
    sheets: dict[str, str]                      # SHEETS -> texture


@dataclass
class Record:
    """What has to be kept about an added item; JSON-friendly through `asdict`."""
    asset: str
    item_id: str
    kind: str
    number: int
    name: str
    base: str

    to_dict = asdict


# --------------------------------------------------------------------------
# what can be started from
# --------------------------------------------------------------------------

def _refusal(archive, asset: str) -> str:
    """Why an item cannot be started from, or nothing."""
    bp = pg2look.Blueprint(archive, asset)
    bloodlines = [str(b).rsplit("::", 1)[-1] for b in bp.get("Bloodlines") or []]
    if not bloodlines or not all(map(pg2save.is_free, bloodlines)):
        return "it is not part of the free game"
    if str(bp.get("Rarity")).endswith("::VIP"):
        return "it is a VIP item"
    if bp.get("InClosetsAvailable") != ["ENB2VanityCloset::Common"]:
        return "it belongs to one player"
    if len([m for m in bp.get("MaterialsInstanceHomeAP") or [] if m]) != 1:
        return "it is made of several materials"
    return ""


def _shape_name(archive, item: Item) -> str:
    """"Shirt C, short sleeves": PG2 names no shapes, but files them by letter."""
    *_, folder, shape = item.config.split("/")
    shape = shape.removesuffix("_MeshConfig")
    letter = re.fullmatch(r"category[_-]([A-Z])", folder, re.I)
    if letter:                                  # two of the shirts are both "Shirt_B"
        shape = re.sub(r"_[A-Z](?=_|$)", f"_{letter[1]}", shape, count=1)
    name = shape.replace("wHead", "with head").replace("_", " ")
    if item.kind in ("Shirt", "Jacket"):        # arms are held out, so sleeves show as width
        across = np.ptp(pg2look.item_pieces(archive, item, BUILD)[0].positions[:, 0])
        name += ", no sleeves" if across < 65 else ", short sleeves" if across < 110 \
            else ", long sleeves"
    return name


def as_base(archive, asset: str) -> Base:
    """A shipped item as something to start from; LookError if it cannot be."""
    asset = pg2look.content(asset)
    if asset.startswith(ITEMS):
        raise LookError("start from one of the game's own items")
    why = _refusal(archive, asset)
    item = pg2look.read_item(archive, asset)
    material = pg2look.read_material(archive, item.home[0]) if item.home else None
    if not why and (not material.on("Use Diffuse Map", True) or material.on("Use Tint", False)
                    or material.on("Use Color Mask", False)
                    or not all(material.params.get(s) for s in SHEETS)):
        why = "the game colours it without a full picture"
    # A name ending in a number is stored in a way that cannot be pointed elsewhere.
    if not why and any(pg2pkg.split_name(path)[1] for path in
                       (item.home[0], *(material.params[s] for s in SHEETS))):
        why = "its files cannot be copied"
    if why:
        raise LookError(f"{pg2look.item_name(item)} cannot be used: {why}")
    return Base(asset, item.kind, _shape_name(archive, item), item.home[0], item.picture,
                {s: material.params[s] for s in SHEETS})


def bases(archive) -> list[Base]:
    """One item of every shape that can be painted, by kind."""
    out: list[Base] = []
    seen: set[str] = set()
    for asset in pg2look.item_assets(archive):
        try:
            shape = pg2look.read_item(archive, asset).config
            if shape not in seen:
                out.append(as_base(archive, asset))
                seen.add(shape)
        except LookError:
            continue
    return sorted(out, key=lambda b: (pg2look.KINDS.index(b.kind), b.name))


# --------------------------------------------------------------------------
# painting
# --------------------------------------------------------------------------

def _piece(archive, asset: str) -> Piece:
    return pg2look.item_pieces(archive, pg2look.read_item(archive, asset), BUILD)[0]


def template(archive, base: Base) -> dict[str, Image.Image]:
    """The base's sheets, to paint over, and "Guide": where the cloth is on them."""
    out = {s: archive.texture(path).convert("RGBA") for s, path in base.sheets.items()}
    guide = out["Diffuse"].convert("RGB")
    draw = ImageDraw.Draw(guide)
    piece = _piece(archive, base.asset)
    for corners in piece.uvs[piece.tris] * guide.size:
        draw.polygon([tuple(c) for c in corners], outline=(255, 0, 255))
    return {**out, "Guide": guide}


_WHERE: dict[tuple, np.ndarray] = {}
PLACES = {"front": (1, 1), "back": (1, -1), "side": (0, 1)}


def stamp(archive, base: Base, sheet: Image.Image, logo: Image.Image, place: str = "front",
          x: float = 0.5, y: float = 0.35, size: float = 0.35) -> Image.Image:
    """`sheet` with a logo printed on the garment as seen from `place`.

    `x`, `y` is the logo's middle across and down the garment (0..1) as someone
    facing it sees it, `size` its width as a share of the garment's height. It is
    printed onto the shape, so it lands right whatever the sheet's layout.
    Both shoes share one sheet: "side" reads the right way on one and mirrored on
    the other.
    """
    side = sheet.width
    if sheet.size != (side, side):
        raise LookError("the sheet has to be square")
    key = (base.asset, side)
    piece = _piece(archive, base.asset)
    if base.kind == "Shoes":                    # one foot is enough, and unambiguous
        piece = piece.keep(piece.positions[piece.tris][..., 0].mean(1) > 0)
    if key not in _WHERE:
        values = np.concatenate([piece.positions, piece.normals,
                                 np.ones((len(piece.positions), 1))], 1)
        _WHERE[key] = pg2look.uv_map(piece.uvs, values, piece.tris, side)
    where = _WHERE[key]
    axis, sign = PLACES[place]
    low, high = piece.positions.min(0), piece.positions.max(0)
    height = high[2] - low[2]
    # Unreal is left-handed: facing someone who looks along +Y, +X is on the right.
    across, flip = (0, sign) if axis == 1 else (1, -sign)
    half = size * height / 2
    middle = (low[across] + high[across]) / 2 + flip * (x - 0.5) * (high[across] - low[across])
    u = (where[..., across] - middle) * flip / (2 * half) + 0.5
    v = (high[2] - y * height - where[..., 2]) / (2 * half * logo.height / logo.width) + 0.5
    texels = pg2look._bilinear(np.asarray(logo.convert("RGBA"), np.float32), np.stack([u, v], -1))
    on = (where[..., 6] > 0.5) & (where[..., 3 + axis] * sign > 0.2) \
        & (u >= 0) & (u <= 1) & (v >= 0) & (v <= 1)
    texels[~on] = 0
    print_ = Image.fromarray(texels.round().clip(0, 255).astype(np.uint8))
    return Image.alpha_composite(sheet.convert("RGBA"), print_)


# --------------------------------------------------------------------------
# the card picture
# --------------------------------------------------------------------------

_BLANKS: dict[str, tuple] = {}


def _blank(archive) -> tuple[Image.Image, Image.Image]:
    """The game's card for a common item with nothing on it, plain and chosen.

    Taken from many shipped cards: what most agree on is background. The middle,
    which every item covers, is filled from the repeating pattern beside it.
    """
    if str(archive.root) in _BLANKS:
        return _BLANKS[str(archive.root)]
    pictures: dict[str, list] = {}
    for asset in pg2look.item_assets(archive):
        kind = next((k for k in ("Shirt", "Shoes", "Trousers") if f"_{k}" in asset), "")
        bp = pg2look.Blueprint(archive, asset) if kind and not asset.startswith(ITEMS) else None
        if bp and bp.get("Rarity") is None and len(pictures.setdefault(kind, [])) < 7:
            pictures[kind].append([bp.get(p) for p in CARD_PICTURES])
    out = []
    for side in range(2):
        stack = [archive.texture(p[side]).convert("RGBA") for k in pictures.values() for p in k]
        size = max({i.size for i in stack}, key=[i.size for i in stack].count)
        art = np.stack([np.asarray(i, np.float32) for i in stack if i.size == size])
        # Where shirts cover the card shoes may not: take the value most cards
        # share, of those as red as a common card.
        votes = (np.abs(art[:, None] - art[None]).max(-1) < 14).sum(1)
        votes[art[..., 0] - art[..., 2] < 50] = 0
        best = votes.argmax(0)
        blank = np.take_along_axis(art, best[None, ..., None], 0)[0]
        known = votes.max(0) >= 5
        h, w = known.shape
        inner = np.zeros((h, w), bool)
        inner[h // 8:-h // 8, w // 4:-w // 4] = True
        known |= ~inner
        if not out:                             # both cards have the same pattern
            shift = _repeat(blank, known)
        for step in (1, -1, 2, -2):
            moved = np.roll(blank, (shift[0] * step, shift[1] * step), (0, 1))
            fits = np.roll(known, (shift[0] * step, shift[1] * step), (0, 1)) & ~known & inner
            blank[fits] = moved[fits]
            known |= fits
        if not known.all():
            blank[~known] = np.median(blank[known & inner], 0)
        out.append(Image.fromarray(blank.astype(np.uint8)))
    _BLANKS[str(archive.root)] = tuple(out)
    return _BLANKS[str(archive.root)]


def _repeat(art: np.ndarray, known: np.ndarray) -> tuple[int, int]:
    """How far down and across the card's pattern comes round again."""
    h, w = known.shape
    found = []
    for dy in range(40, 130):
        for dx in range(-60, 61):
            here = np.s_[dy::4, max(dx, 0):w + min(dx, 0):4]
            there = np.s_[:h - dy:4, max(-dx, 0):w - max(dx, 0):4]
            both = known[here] & known[there]
            found.append((np.abs(art[here] - art[there]).mean(-1)[both].mean(), dy, dx))
    return min(found)[1:]


def cutout(archive, item: Item, width: int, height: int, painter=None,
           turn: float = 0) -> Image.Image:
    """The garment by itself on nothing, as large as fits the size given, turned
    by `turn` degrees."""
    from . import lookview
    look = pg2look.Look("", BUILD, cloth=pg2look.item_pieces(archive, item, BUILD))
    scene = lookview.scene(look, painter or pg2look.Painter(archive, 1024))
    camera = render3d.Camera()
    camera.yaw = np.radians((35 if item.kind == "Shoes" else 90) + turn)
    camera.frame_box(scene.positions.min(0), scene.positions.max(0))
    dark, light = (np.asarray(render3d.render(
        scene, camera, 480, 480, render3d.RenderOptions(background=(c,) * 3)),
        np.float32)[..., :3] for c in (0, 255))
    alpha = 1 - np.clip((light - dark).mean(-1, keepdims=True) / 255, 0, 1)
    rgb = np.clip(dark * 1.25 / np.maximum(alpha, 0.05), 0, 255)
    out = Image.fromarray(np.concatenate([rgb, alpha * 255], -1).astype(np.uint8))
    out = out.crop(out.getchannel("A").getbbox())
    scale = min(width / out.width, height / out.height)
    return out.resize((max(1, round(out.width * scale)), max(1, round(out.height * scale))),
                      Image.LANCZOS)


def previews(archive, base: Base, sheet: Image.Image, width: int, height: int
             ) -> list[Image.Image]:
    """The garment with another colour sheet, from the front and the back."""
    painter = pg2look.Painter(archive, 1024)
    small = sheet.convert("RGBA")
    if small.width > 1024:
        small = small.resize((1024, 1024), Image.BILINEAR)
    painter._images[pg2look.content(base.sheets["Diffuse"])] = \
        np.asarray(small, np.float32) / 255
    item = pg2look.read_item(archive, base.asset)
    return [cutout(archive, item, width, height, painter, turn) for turn in (0, 180)]


def cards(archive, item: Item) -> list[Image.Image]:
    """The item's two card pictures, in the style of the game's."""
    out = []
    for blank in _blank(archive):
        w, h = blank.size
        size = {"Shoes": 0.4, "Shorts": 0.42, "Shirt": 0.5}.get(item.kind, 0.7)
        art = Image.new("RGBA", blank.size)
        cut = cutout(archive, item, round(w * 0.6), round(h * size))
        art.paste(cut, ((w - cut.width) // 2, round(h * 0.51) - cut.height // 2))
        shape = art.getchannel("A")
        rim = shape.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(0.6))
        shadow = ImageChops.offset(rim, 5, 7).filter(ImageFilter.GaussianBlur(5))
        card = blank.copy()
        for colour, mask in (((0, 0, 0, 255), shadow.point(lambda v: v // 2)),
                             ((255, 255, 255, 255), rim)):
            layer = Image.new("RGBA", blank.size, colour)
            layer.putalpha(mask)
            card = Image.alpha_composite(card, layer)
        out.append(Image.alpha_composite(card, art))
    return out


# --------------------------------------------------------------------------
# making an item
# --------------------------------------------------------------------------

class Wardrobe(pg2.PG2Archive):
    """The game's files with added items in front, for everything that reads an
    archive: pictures, and putting PG2 clothes on a PG1 player."""

    def __init__(self, archive: pg2.PG2Archive, files: dict[str, bytes]):
        self.__dict__.update(archive.__dict__)
        self.archive, self.extra = archive, dict(files)
        self.files = {**archive.files, **dict.fromkeys(files)}

    def read_file(self, rel: str) -> bytes:
        return self.extra[rel] if rel in self.extra else self.archive.read_file(rel)


def pak_files(files: pg2dress.Files) -> dict[str, bytes]:
    """The packages by file name, as `pg2pkg.write_pak` takes them."""
    return {asset + ext: data for asset, parts in files.files.items()
            for ext, data in parts.items()}


def free_number(records, kind: str, save: bytes = b"") -> int:
    """The next number for an item of this kind. Numbers above the highest are
    used, never a gap, and none the save still names."""
    number = max([FIRST - 1] + [r.number for r in records if r.kind == kind]) + 1
    while in_save(save, item_id(kind, number)):
        number += 1
    return number


def item_id(kind: str, number: int) -> str:
    return f"01V{CODES[kind]}{number:04d}"


def _sheet(image: Image.Image, under: Image.Image) -> Image.Image:
    """A painted sheet at the texture's size; clear parts show the shipped one."""
    if max(image.size) > 8192:
        raise LookError("the picture is larger than 8192 pixels")
    image = image.convert("RGBA")
    if image.size != under.size:
        image = image.resize(under.size, Image.LANCZOS)
    return Image.alpha_composite(under.convert("RGBA"), image)


def _material(writer: pg2dress.PG2Writer, name: str, parent: str, sheets: dict[str, str]) -> str:
    """A child of the shipped material with other sheets, as `PG2Writer.material`
    makes them: no shader map of its own, so the parent's is used."""
    asset, pkg = writer.clone(pg2dress.CHILD, name)
    props = pkg.properties(0)
    old = {}
    for row, slot in zip(props.find("TextureParameterValues").value.items, sheets, strict=True):
        fields = {p.name: p for p in row}
        next(p for p in fields["ParameterInfo"].value if p.name == "Name").value = slot
        old[slot] = pg2look.content(pkg.object_path(fields["ParameterValue"].value.index))
    for kind in ("ScalarParameterValues", "VectorParameterValues"):
        props.find(kind).value.items[:] = []
    props.remove("BasePropertyOverrides")
    props.remove("TextureStreamingData")
    before = pg2look.content(props.get("Parent"))
    props.commit()
    for a, b in ((before, parent), *((old[s], sheets[s]) for s in sheets)):
        if not pkg.replace_path("/Game/" + a, "/Game/" + b):
            raise LookError(f"the material container does not name {a}")
    return writer.out.add(asset, pkg.to_parts(), "material")


def _inside_out(piece: Piece) -> bool:
    """Whether the game would hide a mesh's front and show the inside of its back."""
    a, b, c = (piece.positions[piece.tris[:, k]] for k in range(3))
    out = (np.cross(b - a, c - a) * piece.normals[piece.tris[:, 0]]).sum(1)
    return bool((out > 0).mean() > .5)


def _own_shape(archive, writer: pg2dress.PG2Writer, config: str, material: str,
               meshes: dict[str, Piece]) -> str:
    """The class naming an item's mesh for each build, with meshes of its own."""
    if set(meshes) != set(pg2look.BUILDS):
        raise LookError("a new shape needs a mesh for every build")
    if any(_inside_out(p) for p in meshes.values()):
        raise LookError("the new shape is inside out: its triangles run the wrong way round")
    asset, pkg = writer.clone(config, "Shape")
    props = pkg.properties(pkg.default_object())
    slots = {p.index: p for p in props.items if p.name == "MeshesAP"}
    for k, (build, (suffix, _)) in enumerate(pg2look.BUILDS.items()):
        if k not in slots:
            raise LookError("the item to start from has no mesh for every build")
        writer.body = pg2look.BODIES.format(suffix)
        body = pg2look.package(archive, writer.body)
        writer.modelled = crosslook.Skeleton(pg2skel.find(body)[1].refskel, body.name_list())
        mesh = writer.mesh(suffix, [(meshes[build], material)], "mesh")
        slots[k].value = pg2pkg.SoftPath(pg2dress._soft(mesh))
    props.commit()
    return writer.out.add(asset, pkg.to_parts(), "config")


def make(archive, read, base: Base | str, name: str, images: dict[str, Image.Image],
         away_images: dict[str, Image.Image] | None = None, number: int = FIRST,
         meshes: dict[str, Piece] | None = None) -> tuple[pg2dress.Files, Record]:
    """A new item's packages and its record.

    `images` holds the painted "Diffuse" sheet and, if wanted, "Normals" and
    "Mars"; `away_images` the ones that differ in the away kit. `read` gives an
    asset's (.uasset, .uexp), as `pg2gameplay.archive_reader` does.

    `meshes` gives it a shape of its own, {build: Piece} for all of `pg2look.BUILDS`.
    Its pictures are then used as they are, all three are needed, and "Mars" keeps
    its fourth channel, which is specular.
    """
    base = as_base(archive, base if isinstance(base, str) else base.asset)
    if not FIRST <= number <= 999:
        raise LookError(f"added clothes are numbered {FIRST} to 999")
    if "Diffuse" not in images or {*images, *(away_images or {})} - set(SHEETS):
        raise LookError(f"the pictures are {', '.join(SHEETS)}, and Diffuse is needed")
    if meshes and set(images) != set(SHEETS):
        raise LookError(f"a new shape needs its own {', '.join(SHEETS)}")
    writer, asset = writer_for(archive, base.kind, number)
    shipped = {s: archive.texture(p) for s, p in base.sheets.items()}

    def dressed(suffix: str, own: dict, sheets: dict) -> tuple[str, dict]:
        sheets = {**sheets, **{s: writer.texture(f"{s}{suffix}", base.sheets[s],
                                                 image.convert("RGBA").resize(
                                                     shipped[s].size, Image.LANCZOS)
                                                 if meshes else _sheet(image, shipped[s]))
                               for s, image in own.items()}}
        return _material(writer, f"Mat{suffix}", base.material, sheets), sheets

    home, sheets = dressed("", images, base.sheets)
    away = dressed("_Away", away_images, sheets)[0] if away_images else home
    config = pg2look.read_item(archive, base.asset).config
    shape = _own_shape(archive, writer, config, home, meshes) if meshes else config
    return as_item(archive, read, writer.finish(), base.asset, asset, number,
                   name.strip() or base.name, shape, home, away)


def item_asset(kind: str, number: int) -> str:
    return f"{ITEMS}{number:03d}_{kind}"


def writer_for(archive, kind: str, number: int) -> tuple[pg2dress.PG2Writer, str]:
    """What writes an item's textures and materials, and the item's own path."""
    if not FIRST <= number <= 999:
        raise LookError(f"added clothes are numbered {FIRST} to 999")
    stem = f"{number:03d}_{kind}"
    return pg2dress.PG2Writer(archive, f"{ART}{stem}/", stem), item_asset(kind, number)


def as_item(archive, read, files: pg2dress.Files, base: str, asset: str, number: int, name: str,
            shape: str, home: str, away: str) -> tuple[pg2dress.Files, Record]:
    """The closet item itself: a copy of shipped item `base` with another shape
    (the class naming its meshes) and materials, and card pictures of its own.
    `files` holds what was made for it so far."""
    stem = asset.rsplit("/", 1)[-1]
    kind, config = stem[4:], pg2look.read_item(archive, base).config
    pkg = pg2pkg.Package.from_parts(*read(base))
    pkg.rename_package(f"/Game/{base}", f"/Game/{asset}")
    if shape != config and not pkg.replace_path(f"/Game/{config}", f"/Game/{shape}"):
        raise LookError("the item to start from does not name its shape")
    props = pkg.properties(pkg.default_object())
    pictures = [f"{CARDS}VI_Custom_{stem}_{k}" for k in ("Off", "On")]
    soft = pg2dress._soft
    for slot, path in (("MaterialsInstanceHomeAP", home), ("MaterialsInstanceAwayAP", away)):
        props.find(slot).value = [pg2pkg.SoftPath(soft(path))]
    for slot, path in (*zip(CARD_PICTURES, pictures), ("ItemIcon", pictures[0])):
        if props.find(slot) is None:            # left to the class above
            fresh = copy.deepcopy(props.find(CARD_PICTURES[0]))
            fresh.name = slot
            props.items.append(fresh)
        props.find(slot).value = pg2pkg.SoftPath(soft(path))
    props.set("ItemID", item_id(kind, number))
    if "Bloodlines" in props:
        props.set("Bloodlines", [FREE])
    props.remove("Rarity")                      # common: anyone may wear it
    props.commit()
    files.add(asset, pkg.to_parts(), "blueprint")

    wardrobe = Wardrobe(archive, pak_files(files))
    painted = pg2dress.PG2Writer(archive, "", stem)
    for path, image in zip(pictures, cards(wardrobe, pg2look.read_item(wardrobe, asset))):
        painted.texture("", CARD, image, path)
    more = painted.finish()
    files.files.update(more.files)
    files.kinds.update(more.kinds)
    return files, Record(asset, item_id(kind, number), kind, number, name, base)


# --------------------------------------------------------------------------
# telling the game
# --------------------------------------------------------------------------

def listed(pair: tuple[bytes, bytes]) -> list[str]:
    """The clothes in the game's list."""
    pkg = pg2pkg.Package.from_parts(*pair)
    rows = pkg.properties(pkg.default_object()).find("VanityItems").value.items
    return [pg2look.content(row[0].value.path) for row in rows]


def build(read, records) -> dict[str, tuple[bytes, bytes]]:
    """The game's list with the added items at its end. A build step: `read` may
    already carry other edits of the same file, such as added players."""
    pair = read(LIST)
    have = set(listed(pair))
    new = [r.asset for r in sorted(records, key=lambda r: r.item_id) if r.asset not in have]
    if not new:
        return {}
    pkg = pg2pkg.Package.from_parts(*pair)
    props = pkg.properties(pkg.default_object())
    rows = props.find("VanityItems").value.items
    for asset in new:
        row = copy.deepcopy(rows[0])
        row[0].value = pg2pkg.SoftPath(pg2dress._soft(asset) + "_C")
        rows.append(row)
    props.commit()
    return {LIST: pkg.to_parts()}


def places(record: Record) -> tuple[str, ...]:
    """How the paths of an item's packages begin."""
    stem = f"{record.number:03d}_{record.kind}"
    return record.asset, f"{ART}{stem}/", f"{CARDS}VI_Custom_{stem}_"


def stored(folder) -> tuple[dict[str, bytes], list[Record]]:
    """The added clothes in the PG2 manager's store, for dressing PG1 players."""
    folder = Path(folder)
    try:
        state = json.loads((folder / "state.json").read_text(encoding="utf-8"))
        rows = json.loads((folder / "files.json").read_text(encoding="utf-8"))
        records = [Record(**r) for r in state.get("made_clothes", ())]
        return ({a + e: (folder / "files" / (a + e)).read_bytes() for a, row in rows.items()
                 if row["kind"] == "clothes" for e in row["exts"]}, records)
    except (OSError, ValueError):
        return {}, []


def owned(records) -> list[tuple[str, str]]:
    """What `PG2Save.unlock_clothes` takes to put these items in the closet."""
    return [(r.item_id, "CoreGame") for r in records]


def in_save(save: bytes, item: str) -> bool:
    """Whether a save names an item: owned, worn, or a daily quest's prize."""
    return item.encode() + b"\0" in save
