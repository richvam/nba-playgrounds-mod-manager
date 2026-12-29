"""The court editor: PG2's eight choices, on any court and in either game.

PG2 builds an edited court while the match loads. Here the floor is painted
into one picture instead (floor, key, three-point area, lines and logo) and laid
over the court's own as a thin sheet, so it looks the same in both games and in
the preview. The shapes are those of PG2's own floor pieces.

An edit is {choice: pick}. A pick is one of
  {"piece": "Courts/012"}    one of PG2's own (needs PG2 installed)
  {"colour": "#rrggbb"}
  {"picture": "<sha1>"}      the user's own, handed over in `pictures`
and a choice left out keeps what the court has.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import courtkit, pg2look, pg2pkg
from .courtkit import CUTOUT, SOLID, UNLIT, Material, Thing

FLOOR, KEY, THREE, LINES, LOGO, HOOP, CROWD, WALLS = CHOICES = (
    "floor", "key", "three", "lines", "logo", "hoop", "crowd", "walls")
LABELS = {FLOOR: "Floor", KEY: "Key", THREE: "Three-point area", LINES: "Lines",
          LOGO: "Centre logo", HOOP: "Hoop", CROWD: "Crowd", WALLS: "LED walls"}
PG2_ONLY = (HOOP, CROWD)            # they live in files PG1 has no counterpart of
_KINDS = {FLOOR: "Courts", KEY: "FreeThrowAreas", THREE: "ThreePointAreas", LINES: "Lines",
          LOGO: "Stickers", HOOP: "Baskets", CROWD: "Audiences", WALLS: "LEDs"}
_AREAS = {FLOOR: "CourtFloor", KEY: "CourtFreeThrowZone", THREE: "CourtTripleZone"}
_SHOWN = {**{c: stem + "Diffuse" for c, stem in _AREAS.items()},
          LINES: "CourtLinesMeshMaterial", LOGO: "CourtStickerDiffuse", HOOP: "BasketMesh",
          CROWD: "PublicLevel", WALLS: "LEDScreenTexture"}
_LINES_MESH = ("/Game/_DLC1/Maps/Playgrounds_Editor/Playgrounds_Editor_Baking_Tool/"
               "PEBT_Default_Meshes/PE_Lines")

# Half sizes in cm.
HALF_X, HALF_Y = 1224.3, 705.05     # all of the painted floor
KEY_X, KEY_Y, CIRCLE = 615.0, 234.0, 178.0
ARC_X, ARC_RX, ARC_Y = 839.0, 500.0, 505.0
LOGO_R = 182.0
BASE_X, SIDE_Y = 1186.0, 674.0
_U, _V = 0.000401, 0.000741         # PG2's texture steps per cm
SHEET_Z = 1.0
SHAPE = "EditFloor"


class CourtEditError(ValueError):
    pass


PLAIN_LINES = {"colour": "#ffffff"}


def hides_lines(edit: dict) -> bool:
    """Whether new paint covers the court's own lines, so that it needs new ones.
    A picture for the whole floor is left alone: it may have its own."""
    return any(edit.get(c) for c in (FLOOR, KEY, THREE)) and "picture" not in (edit.get(FLOOR) or {})


@dataclass(frozen=True)
class Piece:
    id: str                         # "Courts/012"
    name: str
    icon: str                       # content path of its card
    fields: dict


def _spaced(text: str) -> str:
    text = re.sub(r"^(PEM|PE|M|T|MI)_", "", text)
    text = re.sub(r"_(D|Inst|Mat|E|Skeletal.*|PE)(-\d+)?$", "", text)
    text = re.sub(r"(?<=[a-z])(?=[A-Z0-9])|_", " ", text)
    return " ".join(text.split())


def _fields(archive, asset: str) -> dict:
    pkg = pg2look.package(archive, asset)
    out = {}
    for p in pkg.properties(pkg.default_object()).items:
        value = p.value
        if isinstance(value, pg2pkg.SoftPath):
            value = value.path.split(".")[0]
        elif isinstance(value, pg2pkg.ObjectRef):
            value = (pkg.object_path(value.index) or "").split(".")[0]
        out[p.name] = value
    return out


def pieces(archive, choice: str) -> list[Piece]:
    """PG2's own pieces for a choice, in the game's order."""
    kind = _KINDS[choice]
    folder = f"ArenaItems/Parameters/{kind}/"
    out = []
    for file in archive.files:
        if not (file.startswith(folder) and file.endswith(".uasset")):
            continue
        card = _fields(archive, file[:-7])
        action = card.get("ArenaEditAction", "")
        if not action:
            continue
        fields = _fields(archive, action.removeprefix("/Game/"))
        named = fields.get(_SHOWN[choice])
        if not named:
            continue                # an empty slot in the game's own list
        number = file[len(folder):].split("_")[0]
        out.append((card.get("SortingTag", number), Piece(
            f"{kind}/{number}", _spaced(named.rsplit("/", 1)[-1]),
            card.get("ArenaCardWidgetImageUnselected", ""), fields)))
    return [p for _tag, p in sorted(out, key=lambda row: (row[0], row[1].id))]


# ------------------------------------------------------------------ painting

def _grid(size: int):
    x = (np.arange(size) + 0.5) / size * 2 * HALF_X - HALF_X
    y = (np.arange(size) + 0.5) / size * 2 * HALF_Y - HALF_Y
    return np.meshgrid(x.astype(np.float32), y.astype(np.float32))


def areas(x, y) -> dict[str, np.ndarray]:
    ax, ay = np.abs(x), np.abs(y)
    key = ((ax >= KEY_X) & (ay <= KEY_Y)) | (np.hypot(ax - KEY_X, y) <= CIRCLE)
    arc = ((ax - ARC_X) / ARC_RX) ** 2 + (y / ARC_Y) ** 2 <= 1
    key &= ax <= BASE_X
    three = (((ax >= ARC_X) & (ay <= ARC_Y)) | arc) & ~key & (ax <= BASE_X)
    return {FLOOR: ~(key | three), KEY: key, THREE: three,
            LOGO: np.hypot(x, y) <= LOGO_R}


def line_mask(x, y, width: float = 9.0) -> np.ndarray:
    ax, ay, w = np.abs(x), np.abs(y), width / 2
    inside = (ax <= BASE_X + w) & (ay <= SIDE_Y + w)
    out = inside & ((np.abs(ax - BASE_X) <= w) | (np.abs(ay - SIDE_Y) <= w) | (ax <= w))
    ring = np.hypot(x, y)
    out &= ~((ax <= w) & (ring < LOGO_R - w))       # the logo has the middle to itself
    out |= np.abs(ring - LOGO_R + w) <= w
    out |= inside & (ax >= ARC_X) & (np.abs(ay - ARC_Y) <= w)
    away = np.hypot((ax - ARC_X) * ARC_Y / ARC_RX, y)
    out |= (ax < ARC_X) & (np.abs(away - ARC_Y) <= w)
    lane = inside & (ax >= KEY_X - w)
    out |= lane & ((np.abs(ay - CIRCLE) <= w) | (np.abs(ay - KEY_Y) <= w))
    out |= (np.abs(ax - KEY_X) <= w) & (ay <= KEY_Y + w)
    top = np.abs(np.hypot(ax - KEY_X, y) - CIRCLE + w) <= w
    dashes = (np.degrees(np.arctan2(ay, ax - KEY_X)) // 12) % 2 == 0
    return out | (top & ((ax < KEY_X) | dashes))


class Painter:
    """`source`: a PG2Source, or None without PG2. `pictures`: sha1 -> image."""

    def __init__(self, source=None, pictures=None):
        self.source, self.pictures = source, pictures or {}
        self._pieces: dict[str, dict[str, Piece]] = {}

    def piece(self, choice: str, wanted: str) -> Piece:
        if self.source is None:
            raise CourtEditError("PG2's court pieces need NBA 2K Playgrounds 2 installed.")
        if choice not in self._pieces:
            self._pieces[choice] = {p.id: p for p in pieces(self.source.archive, choice)}
        try:
            return self._pieces[choice][wanted]
        except KeyError:
            raise CourtEditError(f"PG2 has no piece {wanted}") from None

    def picture(self, digest: str) -> Image.Image:
        try:
            return self.pictures[digest]
        except KeyError:
            raise CourtEditError("a picture this court uses is missing") from None

    def _texture(self, path) -> Image.Image | None:
        return self.source.picture(path) if isinstance(path, str) and path else None

    def _tiled(self, image, x, y, tiling: float, mirrored: bool, size: int) -> np.ndarray:
        u = 0.5 - np.abs(x) * _U if mirrored else 0.5 + x * _U
        v = 0.5 - np.abs(y) * _V if mirrored else 0.5 + y * _V
        # About one texel to a pixel, or small tiles would shimmer.
        w = int(np.clip(size / (2 * HALF_X * _U * tiling), 8, 2048))
        h = int(np.clip(size / (2 * HALF_Y * _V * tiling), 8, 2048))
        table = np.asarray(image.convert("RGB").resize((w, h), Image.LANCZOS))
        if mirrored:                # past its edge the picture ends, it does not start again
            u, v = np.maximum(u, 0.002), np.maximum(v, 0.002)
        return table[(np.floor(v * tiling * h).astype(int) % h),
                     (np.floor(u * tiling * w).astype(int) % w)]

    def floor(self, edit: dict, size: int) -> Material | None:
        """The painted floor, or None if the edit leaves the floor alone."""
        picks = {c: edit[c] for c in (FLOOR, KEY, THREE, LINES, LOGO) if edit.get(c)}
        if not picks:
            return None
        x, y = _grid(size)
        colour = np.zeros((size, size, 3), np.uint8)
        alpha = np.zeros((size, size), bool)
        normal = np.full((size, size, 3), (128, 128, 255), np.uint8)
        mars = np.full((size, size, 3), (0, 255, 165), np.uint8)
        glow = None
        zones = areas(x, y)
        for choice in (FLOOR, THREE, KEY):
            pick, where = picks.get(choice), zones[choice]
            if not pick:
                continue
            if choice == FLOOR and "picture" in pick:
                where = np.ones_like(where)         # over the key and all, unless they are set
            alpha |= where
            if "colour" in pick:
                colour[where] = _rgb(pick["colour"])
            elif "picture" in pick:
                image = np.asarray(self.picture(pick["picture"]).convert("RGB")
                                   .resize((size, size), Image.LANCZOS)) if choice == FLOOR \
                    else self._fitted(pick["picture"], x, y, choice)
                colour[where] = image[where]
            else:
                fields = self.piece(choice, pick["piece"]).fields
                stem = _AREAS[choice]
                rule = (float(fields.get(stem + "Tilling") or 2.0), bool(fields.get("bSymmetry")))
                for part, target in (("Diffuse", colour), ("Normal", normal), ("MARS", mars)):
                    image = self._texture(fields.get(stem + part))
                    if image is not None:
                        target[where] = self._tiled(image, x[where], y[where], *rule, size)
                image = self._texture(fields.get(stem + "Emissive"))
                if image is not None:
                    glow = np.zeros_like(colour) if glow is None else glow
                    glow[where] = self._tiled(image, x[where], y[where], *rule, size)
        if picks.get(LOGO):
            self._logo(picks[LOGO], x, y, zones[LOGO], colour, alpha, normal, glow)
        if not picks.get(LINES) and hides_lines(edit):
            picks[LINES] = PLAIN_LINES
        if picks.get(LINES):
            self._lines(picks[LINES], x, y, size, colour, alpha, normal, glow)
        image = Image.fromarray(colour)
        solid = bool(alpha.all())
        if not solid:
            image.putalpha(Image.fromarray(alpha.astype(np.uint8) * 255))
        return Material(SOLID if solid else CUTOUT, image, Image.fromarray(normal),
                        Image.fromarray(mars), None if glow is None else Image.fromarray(glow))

    def _fitted(self, digest: str, x, y, choice: str) -> np.ndarray:
        """A picture stretched over the area at each end, upright at both."""
        inner = KEY_X - CIRCLE if choice == KEY else ARC_X - ARC_RX
        reach = KEY_Y if choice == KEY else ARC_Y
        image = np.asarray(self.picture(digest).convert("RGB").resize((1024, 512), Image.LANCZOS))
        across = np.clip((np.abs(x) - inner) / (HALF_X - inner), 0, 0.9999)
        across = np.where(x < 0, 0.9999 - across, across)
        down = np.clip((y + reach) / (2 * reach), 0, 0.9999)
        return image[(down * 512).astype(int), (across * 1024).astype(int)]

    def _logo(self, pick, x, y, where, colour, alpha, normal, glow) -> None:
        if "colour" in pick:
            colour[where], alpha[where] = _rgb(pick["colour"]), True
            return
        image = self.picture(pick["picture"]) if "picture" in pick else self._texture(
            self.piece(LOGO, pick["piece"]).fields.get("CourtStickerDiffuse"))
        if image is None:
            return
        image = image.convert("RGBA")
        side = max(image.size)
        square = Image.new("RGBA", (side, side))
        square.paste(image, ((side - image.width) // 2, (side - image.height) // 2))
        table = np.asarray(square.resize((768, 768), Image.LANCZOS)).astype(np.float32)
        u = np.clip((x[where] / LOGO_R + 1) * 384, 0, 767).astype(int)
        v = np.clip((y[where] / LOGO_R + 1) * 384, 0, 767).astype(int)
        texel = table[v, u]
        cover = texel[:, 3:] / 255
        old = alpha[where]
        colour[where] = np.where(old[:, None], colour[where] * (1 - cover) + texel[:, :3] * cover,
                                 texel[:, :3])
        alpha[where] = old | (texel[:, 3] > 100)

    def _lines(self, pick, x, y, size, colour, alpha, normal, glow) -> None:
        if "picture" in pick:
            raise CourtEditError("lines take a colour or one of PG2's own")
        if "colour" in pick:
            where = line_mask(x, y)
            colour[where], alpha[where] = _rgb(pick["colour"]), True
            normal[where] = (128, 128, 255)
            return
        path = self.piece(LINES, pick["piece"]).fields.get("CourtLinesMeshMaterial")
        found = self.source.material(path, 512) if path else None
        if found is None:
            return
        lod = self.source.mesh(_LINES_MESH).lods[0]
        table = np.asarray(found.colour.convert("RGBA")).astype(np.float32)
        h, w = table.shape[:2]
        spots = np.stack([(lod.positions[:, 0] + HALF_X) / (2 * HALF_X) * size,
                          (lod.positions[:, 1] + HALF_Y) / (2 * HALF_Y) * size], 1)
        for tri in np.asarray(lod.indices).reshape(-1, 3):
            p, uv = spots[tri], lod.uvs[0][tri]
            low = np.clip(np.floor(p.min(0)).astype(int), 0, size)
            high = np.clip(np.ceil(p.max(0)).astype(int) + 1, 0, size)
            e1, e2 = p[1] - p[0], p[2] - p[0]
            det = e1[0] * e2[1] - e1[1] * e2[0]
            if abs(det) < 1e-6 or (high <= low).any():
                continue
            gx, gy = np.meshgrid(np.arange(low[0], high[0]) + 0.5 - p[0, 0],
                                 np.arange(low[1], high[1]) + 0.5 - p[0, 1])
            b = (gx * e2[1] - gy * e2[0]) / det
            c = (gy * e1[0] - gx * e1[1]) / det
            hit = (b >= -1e-4) & (c >= -1e-4) & (b + c <= 1.0001)
            spot = uv[0] + b[hit][:, None] * (uv[1] - uv[0]) + c[hit][:, None] * (uv[2] - uv[0])
            texel = table[np.floor(spot[:, 1] * h).astype(int) % h,
                          np.floor(spot[:, 0] * w).astype(int) % w]
            rows, cols = np.nonzero(hit)
            drawn = texel[:, 3] > 110
            rows, cols = rows[drawn] + low[1], cols[drawn] + low[0]
            colour[rows, cols], alpha[rows, cols] = texel[drawn, :3], True
            normal[rows, cols] = (128, 128, 255)

    def wall(self, pick: dict) -> Image.Image:
        if "colour" in pick:
            return courtkit.flat_picture(np.array(_rgb(pick["colour"])) / 255)
        if "picture" in pick:
            return self.picture(pick["picture"]).convert("RGB")
        image = self._texture(self.piece(WALLS, pick["piece"]).fields.get("LEDScreenTexture"))
        if image is None:
            raise CourtEditError("this LED wall has no picture")
        return image.convert("RGB").crop((0, 0, image.width, image.height // 2))


def _rgb(text: str) -> tuple[int, int, int]:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", text or ""):
        raise CourtEditError(f"not a colour: {text}")
    return tuple(int(text[i:i + 2], 16) for i in (1, 3, 5))


def _sheet(z: float, material: str) -> courtkit.Part:
    return courtkit.quad(material, [(-HALF_X, -HALF_Y, z), (-HALF_X, HALF_Y, z),
                                    (HALF_X, HALF_Y, z), (HALF_X, -HALF_Y, z)],
                         ((0, 0), (0, 1), (1, 1), (1, 0)))


WALL_SPOTS = (((0, -1336, 0), 0), ((-1391, 0, 0), -90), ((1391, 0, 0), 90))
WALL_SIZE = (2806.0, 105.0, 30.0)   # wide, tall, off the ground


def apply(design: courtkit.Design, edit: dict, painter: Painter, size: int = 4096) -> None:
    """Put the floor and the LED walls of an edit into a design."""
    painted = painter.floor(edit, size)
    if painted is not None:
        design.materials[SHAPE] = painted
        design.shapes[SHAPE] = [_sheet(SHEET_Z, SHAPE)]
        design.things.append(Thing(SHAPE, shadow=False))
    if edit.get(WALLS):
        wide, tall, up = WALL_SIZE
        image = painter.wall(edit[WALLS])
        repeat = max(1, round(wide / tall * image.height / image.width))
        design.materials["EditWall"] = Material(UNLIT, image)
        design.materials["EditWallFrame"] = Material(SOLID, courtkit.flat_picture((.03, .03, .04)))
        front = courtkit.quad("EditWall", [(-wide / 2, 6, up + tall), (-wide / 2, 6, up),
                                           (wide / 2, 6, up), (wide / 2, 6, up + tall)],
                              ((0, 0), (0, 1), (repeat, 1), (repeat, 0)))
        back = courtkit.box("EditWallFrame", (wide + 8, 10, tall + up + 6),
                            (0, 0, (tall + up + 6) / 2))
        design.shapes["EditWall"] = [front, back]
        for spot, yaw in WALL_SPOTS:
            design.things.append(Thing("EditWall", spot, (0, yaw, 0)))


# PG2's crowds all sit in the same rows round the editor's street, on nothing.
ROWS, FIRST_ROW, ROW_DEEP, FIRST_STEP, STEP = 23, 1577.0, 93.5, 20.0, 30.0
STAND_END = 660.0                   # how far the side stands come forward


def add_stands(design: courtkit.Design) -> None:
    """Steps under the rows PG2's crowds sit in: behind the court and at its ends."""
    design.materials["EditStand"] = Material(SOLID, courtkit.flat_picture((.20, .22, .26)))
    design.materials["EditStandEdge"] = Material(SOLID, courtkit.flat_picture((.55, .58, .62)))
    parts = []
    for row in range(ROWS):
        near = FIRST_ROW + ROW_DEEP * (row - 0.5)
        top = FIRST_STEP + STEP * row - 1
        for name, low, high, lip in (("EditStand", max(0.0, top - 2 * STEP), top, 0.0),
                                     ("EditStandEdge", top - 5, top + .5, 1.0)):
            deep = ROW_DEEP if not lip else 8.0
            tall, middle, inner = high - low, (low + high) / 2, near - lip
            parts.append(courtkit.box(name, (2 * (inner + deep), deep, tall), (0, -inner - deep / 2, middle)))
            long = STAND_END + inner
            for side in (-1, 1):
                parts.append(courtkit.box(name, (deep, long, tall),
                                          (side * (inner + deep / 2), STAND_END - long / 2, middle)))
    design.shapes["EditStands"] = parts
    design.things.append(Thing("EditStands"))


def hoop_of(edit: dict, painter: Painter) -> dict[str, str]:
    """{arena property: mesh} for PG2's hoop choice."""
    pick = edit.get(HOOP)
    if not pick:
        return {}
    fields = painter.piece(HOOP, pick["piece"]).fields
    return {k: fields[k] for k in ("BasketMesh", "BasketMeshOptimized") if fields.get(k)}


def crowd_of(edit: dict, painter: Painter) -> str:
    """The map PG2 streams for a crowd choice."""
    pick = edit.get(CROWD)
    return (painter.piece(CROWD, pick["piece"]).fields.get("PublicLevel") or "") if pick else ""
