"""Draw a player card the way the game's character select screen does.

The game's card is the player's card art (`UI/Textures/Character_Cards/
Cards_<name>`, 400x778: background, team logo and figure) with a tilted white
info panel drawn over its lower part - name, "Weight: ... / Height: ..." and
the eight 0-10 card stats in two columns, each value coloured by how good it
is - plus the rank ball (bronze, silver or gold) and, for Epic and Legendary
players, the rarity badge at the top left. Layout and colours are measured
from the game's own select screen (2026-11-27).

Only the art, the ball and the badge are the game's images, read from the
user's paks; the panel and its text are drawn here, in the app's bundled
squared italic font, because the game draws them at run time too.

`render` returns the image and the box of every value on it, so an editor can
put an input where the user clicks.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ART_SIZE = (400, 778)

# Two columns of four, in the game's order.
LEFT_STATS = (("DNK", "DNK"), ("PT3", "3PT"), ("PT2", "2PT"), ("STL", "STL"))
RIGHT_STATS = (("BLK", "BLK"), ("SPD", "SPD"), ("STM", "STM"), ("RBD", "RBD"))
STAT_KEYS = tuple(k for k, _ in LEFT_STATS + RIGHT_STATS)

# Fractions of the card, measured on the game's select screen.
PANEL = (0.020, 0.695, 0.965, 0.975)       # left, top, right, bottom
PANEL_TILT = -1.9                          # degrees, rising to the right
NAME_AT = (0.075, 0.708)
BIO_AT = (0.075, 0.748)
ROWS_Y = (0.787, 0.822, 0.857, 0.892)
LABEL_X = (0.110, 0.520)
VALUE_X = (0.400, 0.805)                   # right edge of each value column
BALL_BOX = (0.770, 0.596, 0.975, 0.704)
BADGE_BOX = (0.035, 0.006, 0.500, 0.100)
BORDER = 0.012                             # the white rim round the whole card

NAME_BLUE = (24, 86, 196)
BIO_BLUE = (33, 104, 214)
INK = (26, 26, 30)
RED = (226, 52, 40)
ORANGE = (246, 140, 30)
GREEN = (88, 186, 72)


def value_colour(value: int | None) -> tuple[int, int, int]:
    """The game's colour for a card stat: red 1-3, orange 4-6, green 7-10."""
    if value is None:
        return (150, 150, 150)
    return RED if value <= 3 else ORANGE if value <= 6 else GREEN


@dataclass
class CardData:
    name: str = ""
    weight: int | None = None           # lbs, as the card prints it
    height_ft: int | None = None
    height_in: int | None = None
    stats: dict[str, int | None] = field(default_factory=dict)
    rarity: str = ""                    # "Common", "Rare", "Epic", "Legendary"
    rank: int | None = None             # 0 bronze, 1 silver, 2 gold; None: no ball


@dataclass
class CardParts:
    """The game's own images a card needs."""
    art: Image.Image
    balls: tuple[Image.Image | None, Image.Image | None, Image.Image | None] = (None, None, None)
    badges: dict[str, Image.Image] = field(default_factory=dict)   # rarity -> badge


def _font(path: Path | None, px: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if path is not None and path.exists():
        return ImageFont.truetype(str(path), px)
    try:
        return ImageFont.truetype("segoeuib.ttf", px)
    except OSError:
        return ImageFont.load_default()


def _fit(box_w: int, box_h: int, img: Image.Image) -> Image.Image:
    im = img.copy()
    im.thumbnail((box_w, box_h), Image.LANCZOS)
    return im


def bio_text(d: CardData) -> str:
    w = "?" if d.weight is None else str(d.weight)
    ft = "?" if d.height_ft is None else str(d.height_ft)
    inch = "?" if d.height_in is None else str(d.height_in)
    return f"Weight: {w} lbs / Height: {ft} ft {inch} in"


def render(parts: CardParts, d: CardData, width: int = 300,
           font_path: Path | None = None) -> tuple[Image.Image, dict[str, tuple[int, int, int, int]]]:
    """The card at `width` pixels wide, and {field: (x0, y0, x1, y1)}.

    Fields: "name", "weight", "height", and each stat key.
    """
    W = width
    H = round(width * ART_SIZE[1] / ART_SIZE[0])
    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card.alpha_composite(parts.art.convert("RGBA").resize((W, H), Image.LANCZOS))
    rim = max(2, round(W * BORDER))
    ImageDraw.Draw(card).rectangle((0, 0, W - 1, H - 1), outline=(255, 255, 255, 255),
                                   width=rim)

    # Rarity badge, top left, over the team logo.
    badge = parts.badges.get(d.rarity)
    if badge is not None:
        bx0, by0, bx1, by1 = (round(v * s) for v, s in zip(BADGE_BOX, (W, H, W, H)))
        b = _fit(bx1 - bx0, by1 - by0, badge.convert("RGBA"))
        card.alpha_composite(b, (bx0, by0))

    # The info panel: drawn flat on its own layer, then tilted into place.
    px0, py0, px1, py1 = (round(v * s) for v, s in zip(PANEL, (W, H, W, H)))
    pw, ph = px1 - px0, py1 - py0
    pad = max(6, W // 40)
    layer = Image.new("RGBA", (pw + 2 * pad, ph + 2 * pad), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    outline = max(2, W // 110)
    ld.rectangle((pad + 3, pad + 4, pad + pw + 3, pad + ph + 4), fill=(0, 0, 0, 90))  # shadow
    ld.rectangle((pad, pad, pad + pw, pad + ph), fill=(250, 250, 250, 255),
                 outline=INK, width=outline)
    # The faint halftone the game's panel carries, densest at the top right.
    step = max(5, W // 50)
    for yy in range(pad + outline + 2, pad + ph - outline, step):
        for xx in range(pad + outline + 2, pad + pw - outline, step):
            t = (xx - pad) / pw * 0.6 + (1 - (yy - pad) / ph) * 0.4
            r = max(0.0, t - 0.35) * step * 0.55
            if r > 0.4:
                ld.ellipse((xx - r, yy - r, xx + r, yy + r), fill=(226, 226, 230, 255))
    rot = layer.rotate(-PANEL_TILT, resample=Image.BICUBIC, expand=False)
    card.alpha_composite(rot, (px0 - pad, py0 - pad))

    draw = ImageDraw.Draw(card)
    boxes: dict[str, tuple[int, int, int, int]] = {}
    cx, cy = (px0 + px1) / 2, (py0 + py1) / 2
    slope = math.tan(math.radians(PANEL_TILT))

    def lift(x: float, y: float) -> float:
        """y on the tilted panel at x (the panel rises to the right)."""
        return y + (x - cx) * slope

    # The game's face (TT Squares Black) is heavier than the bundled one, so
    # every line is drawn with a hairline stroke in its own colour.
    f_name = _font(font_path, round(H * 0.034))
    f_bio = _font(font_path, round(H * 0.0215))
    f_stat = _font(font_path, round(H * 0.033))
    heavy = round(W / 520)                 # none on small cards, 1px from ~520px

    # Name and the weight / height line.
    nx, ny = NAME_AT[0] * W, lift(NAME_AT[0] * W, NAME_AT[1] * H)
    draw.text((nx, ny), d.name or "?", font=f_name, fill=NAME_BLUE,
              stroke_width=heavy, stroke_fill=NAME_BLUE)
    boxes["name"] = tuple(round(v) for v in draw.textbbox((nx, ny), d.name or "?", font=f_name))
    bx, by = BIO_AT[0] * W, lift(BIO_AT[0] * W, BIO_AT[1] * H)
    w_part = f"Weight: {'?' if d.weight is None else d.weight} lbs"
    h_part = (f" / Height: {'?' if d.height_ft is None else d.height_ft} ft "
              f"{'?' if d.height_in is None else d.height_in} in")
    draw.text((bx, by), w_part, font=f_bio, fill=BIO_BLUE)
    boxes["weight"] = tuple(round(v) for v in draw.textbbox((bx, by), w_part, font=f_bio))
    hx = boxes["weight"][2]
    draw.text((hx, by), h_part, font=f_bio, fill=BIO_BLUE)
    boxes["height"] = tuple(round(v) for v in draw.textbbox((hx, by), h_part, font=f_bio))

    # The eight stats: label left, value right-aligned in its column.
    for col, stats in enumerate((LEFT_STATS, RIGHT_STATS)):
        for row, (key, label) in enumerate(stats):
            lx = LABEL_X[col] * W
            y = lift(lx, ROWS_Y[row] * H)
            draw.text((lx, y), f"{label}:", font=f_stat, fill=INK,
                      stroke_width=heavy, stroke_fill=INK)
            value = d.stats.get(key)
            text = "?" if value is None else str(value)
            vx = VALUE_X[col] * W
            vw = draw.textlength(text, font=f_stat)
            draw.text((vx - vw, lift(vx, ROWS_Y[row] * H)), text, font=f_stat,
                      fill=value_colour(value), stroke_width=heavy,
                      stroke_fill=value_colour(value))
            x0, y0, x1, y1 = draw.textbbox((vx - vw, lift(vx, ROWS_Y[row] * H)), text, font=f_stat)
            # A comfortable click target: the whole value cell.
            boxes[key] = (round(vx - W * 0.12), round(y0 - 2), round(vx + 3), round(y1 + 2))

    # The rank ball sits on the panel's top right edge.
    ball = parts.balls[d.rank] if d.rank is not None and 0 <= d.rank < 3 else None
    if ball is not None:
        x0, y0, x1, y1 = (round(v * s) for v, s in zip(BALL_BOX, (W, H, W, H)))
        card.alpha_composite(_fit(x1 - x0, y1 - y0, ball.convert("RGBA")), (x0, y0))
    return card, boxes
