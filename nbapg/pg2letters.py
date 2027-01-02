"""The names and numbers on PG2's jerseys: found, lifted out, and set anew.

A PG2 jersey is the team's cloth with a picture laid over it that belongs to one
player: his name and number on the back, the team's name and his number on the
front, a few small marks, and nothing (alpha 0) everywhere else. Another name is
therefore another picture, and the cloth is never touched.

Nothing in the game says which marks are letters. They are found by where the
mesh puts them (the picture has UVs of its own, so each texel is on the front or
the back) and by size: the number is the tallest thing on the back, the name is
the row above it, and it has as many letters as the player's name.

Letters are borrowed from team-mates in the same uniform. What none of them has is
taken from the uniform whose letters look most like these, as a shape, and
painted in this one's colours: a fill, and what surrounds it at each distance in
each direction, which covers outlines and drop shadows alike.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from .jersey import components

FINE = 3                                    # shapes are cut at this many times the size
SOLID = 0.35                                # alpha from which a texel is lettering
INKED = 0.6                                 # and from which its colour can be trusted
CAP = 96                                    # height of a shape in the library
REACH = {"name": 9, "number": 18}           # texels of outline looked for around a fill
WAYS = 16                                   # directions a surround is measured in
SUFFIXES = {"JR", "SR", "II", "III", "IV"}


class LetterError(ValueError):
    """A jersey whose lettering cannot be read or set."""


def plain(name: str) -> str:
    """A name as a jersey spells it: capitals and digits, no accents, no spaces."""
    text = unicodedata.normalize("NFKD", name)
    return re.sub(r"[^A-Z0-9]", "", text.encode("ascii", "ignore").decode().upper())


def printed(name: str) -> str:
    """`plain`, with the hyphens between its letters."""
    return "-".join(p for p in map(plain, re.split("[-\u2010-\u2013]", name)) if p)


def dash() -> np.ndarray:
    """A hyphen as a shape: a bar half way up a box as tall as a letter."""
    out = np.zeros((CAP, round(0.3 * CAP)), bool)
    out[round(0.44 * CAP):round(0.59 * CAP)] = True
    return out


def last_name(name: str) -> str:
    """"LeBron James" -> "James", "Otto Porter Jr." -> "Porter"."""
    words = name.split()
    while len(words) > 2 and plain(words[-1]) in SUFFIXES:
        words.pop()
    return " ".join(words[1:]) if len(words) > 1 else name


def spellings(name: str) -> list[str]:
    """What may stand on the back of a player's jersey, likeliest first."""
    words = name.split()
    tries = [last_name(name), " ".join(words[1:]), words[-1] if words else "", name,
             " ".join(words[-2:]), words[0] if words else ""]
    return list(dict.fromkeys(t for t in map(plain, tries) if t))


@dataclass
class Glyph:
    """A letter or digit where it stands on a sheet."""
    char: str
    box: tuple[float, float, float, float]  # of its fill, x0 y0 x1 y1, in texels
    cut: np.ndarray                         # its fill as it stands, FINE times as large

    @property
    def middle(self) -> tuple[float, float]:
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


@dataclass
class Line:
    """A name or number on a sheet."""
    glyphs: list[Glyph]
    mask: np.ndarray                        # every texel that belongs to it
    fill: np.ndarray
    kind: str                               # "name" or "number"
    shared: bool = False                    # other marks are under `mask` too
    slope: float = 0.0                      # of a number that is printed aslant, radians

    @property
    def text(self) -> str:
        return "".join(g.char for g in self.glyphs)

    @property
    def height(self) -> float:
        return float(np.median([g.height for g in self.glyphs]))

    @property
    def box(self) -> tuple[float, float, float, float]:
        each = np.array([g.box for g in self.glyphs])
        return (*each[:, :2].min(0), *each[:, 2:].max(0))


@dataclass
class Sheet:
    """A lettering picture taken apart."""
    image: np.ndarray                       # premultiplied RGBA, 0..1
    number: Line
    name: Line | None = None
    front: Line | None = None
    unread: bool = False                    # there is something above the number, but what?
    above: list = field(default_factory=list)   # the marks there
    bare: np.ndarray | None = None          # the picture without its front number, if known
    trims: np.ndarray | None = None         # what else is on the shirt, if known
    stripes: np.ndarray | None = None


def premultiplied(image: Image.Image) -> np.ndarray:
    out = np.asarray(image.convert("RGBA"), np.float32) / 255
    return np.concatenate([out[..., :3] * out[..., 3:], out[..., 3:]], -1)


def picture(values: np.ndarray) -> Image.Image:
    """Back to a picture. Clear texels take the colour beside them, so no dark
    edge appears when the game shrinks it."""
    alpha = values[..., 3:]
    spread, weight = values[..., :3].copy(), alpha[..., 0].copy()
    for radius in (1, 2, 4):
        for axis in (0, 1):
            spread = sum(np.roll(spread, s, axis) for s in (-radius, 0, radius))
            weight = sum(np.roll(weight, s, axis) for s in (-radius, 0, radius))
    near = spread / np.maximum(weight[..., None], 1e-6)
    rgb = np.where(alpha > 1 / 255, values[..., :3] / np.maximum(alpha, 1e-6), near)
    return Image.fromarray((np.concatenate([rgb, alpha], -1).clip(0, 1) * 255).round()
                           .astype(np.uint8))


def resized(values: np.ndarray, width: int, height: int) -> np.ndarray:
    return np.stack([np.asarray(Image.fromarray(values[..., k]).resize(
        (max(1, width), max(1, height)), Image.BICUBIC)) for k in range(values.shape[2])], -1)


def nearest(mask: np.ndarray, reach: int = 64) -> tuple[np.ndarray, np.ndarray]:
    """For every texel: the distance to the nearest set one, and its flat index.
    Right for texels within about twice `reach`; those beyond are only "far"."""
    h, w = mask.shape
    yy, xx = np.mgrid[:h, :w].astype(np.int32)
    sy, sx = np.where(mask, yy, -20000), np.where(mask, xx, -20000)
    best = (yy - sy) ** 2 + (xx - sx) ** 2
    first = max(1, min(reach, max(h, w) - 1)).bit_length() - 1
    for step in [1 << k for k in range(first, -1, -1)] + [1]:
        for dy in (-step, 0, step):
            for dx in (-step, 0, step):
                if not dy and not dx or abs(dy) >= h or abs(dx) >= w:
                    continue
                to = np.s_[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)]
                of = np.s_[max(-dy, 0):h - max(dy, 0), max(-dx, 0):w - max(dx, 0)]
                far = (yy[to] - sy[of]) ** 2 + (xx[to] - sx[of]) ** 2
                near = far < best[to]
                if near.any():
                    np.copyto(best[to], far, where=near)
                    np.copyto(sy[to], sy[of].copy(), where=near)
                    np.copyto(sx[to], sx[of].copy(), where=near)
    return np.sqrt(best), sy.clip(0) * w + sx.clip(0)


# --------------------------------------------------------------------------
# taking a sheet apart
# --------------------------------------------------------------------------

CUTS = ((1.0, 0.5), (0.7, 0.6), (0.5, 0.7), (0.5, 0.85), (0.3, 0.93), (1.5, 0.5))


def _fills(values: np.ndarray, mask: np.ndarray, least: int, cut=CUTS[0],
           fill=None) -> tuple[list, np.ndarray]:
    """The separate fills under a mask, cut finely: (box on the sheet, mask) each.
    `cut` is how far from the fill's colour still counts, and how solid."""
    ys, xs = np.nonzero(mask)
    pad = 3
    x0, y0 = max(0, xs.min() - pad), max(0, ys.min() - pad)
    x1, y1 = min(mask.shape[1], xs.max() + pad), min(mask.shape[0], ys.max() + pad)
    part = values[y0:y1, x0:x1] * mask[y0:y1, x0:x1, None]
    fine = resized(part, (x1 - x0) * FINE, (y1 - y0) * FINE)
    fill = _colours(values, mask, 1)[0] if fill is None else fill
    rgb = fine[..., :3]
    off = np.abs(rgb - fill).max(-1)
    others = part[(part[..., 3] > INKED) & (np.abs(part[..., :3] - fill).max(-1) > 0.15)]
    reach = 0.5
    if len(others) > 0.06 * mask.sum():
        reach = min(0.5, float(np.median(np.abs(others[:, :3] - fill).max(-1))) / 2)
    core = (fine[..., 3] > cut[1]) & (off < max(reach * cut[0], 0.08))
    found = [(c[0] / FINE + x0, c[1] / FINE + y0, c[2] / FINE + x0, c[3] / FINE + y0,
              c[4][c[1]:c[3], c[0]:c[2]])
             for c in components(core, least * FINE * FINE)]
    # An outer ring may have the fill's colour: it is what goes round another mark.
    found = [f for f in found if not any(
        g is not f and g[0] > f[0] and g[1] > f[1] and g[2] < f[2] and g[3] < f[3]
        and g[3] - g[1] > 0.6 * (f[3] - f[1]) for g in found)]
    return found, fill


def _colours(values: np.ndarray, mask: np.ndarray, most: int) -> list[np.ndarray]:
    """The colours under a mask, the one that covers most first."""
    pixels = values[mask & (values[..., 3] > INKED)][:, :3]
    out = []
    while len(out) < most and len(pixels) > 0.03 * mask.sum() + 8:
        keys, index, count = np.unique((pixels * 12).round().astype(int), axis=0,
                                       return_inverse=True, return_counts=True)
        near = (np.abs(keys[:, None] - keys[None]).max(-1) <= 1) @ count
        out.append(np.median(pixels[index.ravel() == near.argmax()], 0))
        pixels = pixels[np.abs(pixels - out[-1]).max(-1) > 0.2]
    if not out:
        raise LetterError("the lettering is see-through")
    return out


def grown(mask: np.ndarray, radius: int) -> np.ndarray:
    for axis in (0, 1):
        mask = np.logical_or.reduce([np.roll(mask, s, axis) for s in range(-radius, radius + 1)])
    return mask


def compared(sheets: list[Sheet], front: np.ndarray) -> list[tuple[Line, np.ndarray]]:
    """Chest numbers that run into the drawing behind them, found as what differs
    between team-mates: (number, the chest without one) for each sheet."""
    stack = np.stack([s.image for s in sheets])
    bare = np.median(stack, 0)
    differs = (np.abs(stack - bare).max(-1) > 0.25) & front
    spots = components(grown(differs.sum(0) >= max(2, len(sheets) // 4), 3), 200)
    if not spots:
        return []
    x0, y0, x1, y1, _ = max(spots, key=lambda c: c[4].sum())
    inside = np.zeros(front.shape, bool)
    inside[y0 - 2:y1 + 2, x0 - 2:x1 + 2] = True
    # The ink is the colour the numbers have and the drawing behind them does not.
    ground = np.median(bare[inside], 0)
    inks = [s.image[d & inside] for s, d in zip(sheets, differs)]
    inks = np.concatenate([i[np.abs(i - ground).max(-1) > 0.3] for i in inks])
    if len(inks) < 50:
        return []
    fill, out = np.median(inks, 0)[:3], []
    for sheet in sheets:
        found, _ = _fills(sheet.image, inside, 40, CUTS[0], fill)
        low, high = y0 + 3, y1 - 3
        glyphs = []
        for k, g in enumerate(sheet.number.glyphs):
            wide = (high - low) * g.cut.shape[1] / g.cut.shape[0]
            at = (x0 + x1) / 2 + (k - (len(sheet.number.glyphs) - 1) / 2) * wide * 1.1
            same = max(found, key=lambda f: likeness(f[4], g.cut), default=None)
            box = same[:4] if same and likeness(same[4], g.cut) > 0.8 else \
                (at - wide / 2, low, at + wide / 2, high)
            size = round((box[3] - box[1]) * FINE), round((box[2] - box[0]) * FINE)
            glyphs.append(Glyph(g.char, box, scaled(g.cut, *size)))
        line = Line(glyphs, inside & front, fill, "number", True)
        out.append((line, np.where(inside[..., None], bare, sheet.image)))
    return out


def scaled(shape: np.ndarray, height: int, width: int) -> np.ndarray:
    return np.asarray(Image.fromarray((shape * 255).astype(np.uint8)).resize(
        (max(1, width), max(1, height)), Image.BILINEAR)) > 127


def _stands(a, b) -> float:
    """How much of the shorter of two boxes is level with the other."""
    shared = min(a[3], b[3]) - max(a[1], b[1])
    return shared / max(1, min(a[3] - a[1], b[3] - b[1]))


def _of_height(found: list, count: int) -> list | None:
    """The `count` marks that are of one height, leaving out badges and specks."""
    for low in (0.72, 0.6, 0.5, 0.35):
        for lead in sorted(found, key=lambda f: f[1] - f[3]):
            tall = lead[3] - lead[1]
            kept = [f for f in found if low * tall <= f[3] - f[1] <= tall + 0.5]
            if len(kept) == count:
                return kept
            kept.sort(key=lambda f: f[3])           # a badge above them is as tall
            if len(kept) == count + 1 and kept[0][3] < kept[1][1] + 2:
                return kept[1:]
    return None


def _parted(found: list, count: int) -> list | None:
    """Letters that touch, cut where they are thinnest."""
    tall = max((f[3] - f[1] for f in found), default=0)
    found = [f for f in found if f[3] - f[1] > 0.6 * tall]
    if not found or not 0 < count - len(found) <= 3:
        return None
    while len(found) < count:
        wide = max(found, key=lambda f: f[2] - f[0])
        shape = wide[4]
        n = shape.shape[1]
        if n < 0.9 * shape.shape[0]:
            return None
        parts = max(2, round(n / (0.8 * shape.shape[0])))
        near = round(n / parts)
        low, high = max(1, int(near * 0.6)), min(n - 1, int(near * 1.4))
        at = low + int(shape[:, low:high].sum(0).argmin())
        found.remove(wide)
        for a, b in ((0, at), (at, n)):
            piece = shape[:, a:b]
            rows = np.nonzero(piece.any(1))[0]
            found.append((wide[0] + a / FINE, wide[1] + rows[0] / FINE, wide[0] + b / FINE,
                          wide[1] + (rows[-1] + 1) / FINE, piece[rows[0]:rows[-1] + 1]))
    return found


def _line(text: str, found: list, mask: np.ndarray, fill, kind: str) -> Line:
    found = sorted(found, key=lambda c: c[0] + c[2])
    return Line([Glyph(char, c[:4], c[4])
                 for char, c in zip(text, found)], mask, fill, kind)


def read(image: Image.Image, back: np.ndarray, front: np.ndarray, name: str,
         number: str = "", chest: bool = True) -> Sheet:
    """Find the lettering on a sheet. `back` and `front` are where those sides of the
    shirt are on it. `number` is what is printed, if known. Without `chest` the front is not looked at."""
    values = premultiplied(image)
    panel = max(components(back, 2000), key=lambda c: c[4].sum())[4]
    marks = [m for m in components(values[..., 3] > SOLID, 30) if panel[m[4]].mean() > 0.6]
    if not marks:
        raise LetterError("there is nothing on the back")
    lead = max(marks, key=lambda m: m[3] - m[1])
    tall = lead[3] - lead[1]
    digits = [m for m in marks if m[3] - m[1] > 0.7 * tall and _stands(m, lead) > 0.6]
    digits = sorted(digits, key=lambda m: abs(m[0] + m[2] - lead[0] - lead[2]))[:2]
    mask = np.logical_or.reduce([m[4] for m in digits])
    for fill, cut in ((c, k) for c in _colours(values, mask, 3) for k in CUTS):
        found, fill = _fills(values, mask, 60, cut, fill)
        found = [f for f in found if f[3] - f[1] > 0.55 * tall and f[4].mean() > 0.25]
        if len(found) == (len(number) or len(digits)):
            break
    whole = bool(number) and len(found) != len(number)
    if whole:                               # drawn in, or its edge runs into it
        found, fill = _whole(values, mask)
    if not 1 <= len(found) <= 2 or number and len(found) != len(number):
        raise LetterError("the number could not be read")
    sheet = Sheet(values, _line(number or "?" * len(found), found, mask, fill, "number"))

    top, middle = min(m[1] for m in digits), (min(m[0] for m in digits)
                                              + max(m[2] for m in digits)) / 2
    above = [m for m in marks if not any(m is d for d in digits)
             and (m[1] + m[3]) / 2 < top + 0.35 * tall and m[3] > top - 0.95 * tall - 20
             and abs((m[0] + m[2]) / 2 - middle) < 0.3 * values.shape[1]]
    for m in above:                         # and what stands beside those: a slanted row
        above += [n for n in marks if not any(n is o for o in (*digits, *above))
                  and max(n[0] - m[2], m[0] - n[2]) < 0.4 * (m[3] - m[1]) and _stands(m, n) > 0.3
                  and 0.6 < (n[3] - n[1]) / (m[3] - m[1]) < 1.6]
    if above:
        sheet.name = _read_name(values, above, name)
        sheet.unread, sheet.above = sheet.name is None, above
    if chest:
        sheet.front = _read_front(values, front, sheet.number, whole)
    return sheet


def _trails(mark, boxes: np.ndarray) -> bool:
    """Whether a small mark is level with the letter nearest to it: an apostrophe or
    a full stop."""
    near = boxes[np.abs(boxes[:, 0] + boxes[:, 2] - mark[0] - mark[2]).argmin()]
    tall = near[3] - near[1]
    return (mark[3] - mark[1] < 0.5 * tall and near[1] - 0.1 * tall < (mark[1] + mark[3]) / 2
            < near[3] + 0.1 * tall)


def _whole(values: np.ndarray, mask: np.ndarray, edge: int = 2) -> tuple[list, np.ndarray]:
    """Each mark less its edge, whatever is drawn inside: letters with a line in them."""
    out = []
    for x0, y0, x1, y1, part in components(mask, 20):
        solid = ~grown(~np.pad(part[y0:y1, x0:x1], 1), edge)[1:-1, 1:-1]
        if solid.any():
            ys, xs = np.nonzero(solid)
            cut = solid[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
            out.append((x0 + xs.min(), y0 + ys.min(), x0 + xs.max() + 1, y0 + ys.max() + 1,
                        scaled(cut, cut.shape[0] * FINE, cut.shape[1] * FINE)))
    return out, _colours(values, mask, 1)[0]


def _read_name(values: np.ndarray, marks: list, name: str, known: dict | None = None
               ) -> Line | None:
    """The name in the row above the number: the first reading with as many letters
    as the name has or, if it is `known` what letters look like, the likeliest."""
    mask = np.logical_or.reduce([m[4] for m in marks])
    ways = [(fill, cut) for fill in _colours(values, mask, 3 if known else 2) for cut in CUTS]
    cuts: list = []
    best = 0.0, None
    last = len(ways) + (known is not None)
    for text, part, k in [(t, _of_height, k) for t in spellings(name) for k in range(last)] \
            + [(t, _parted, k) for t in spellings(name)[:1] for k in range(len(ways))]:
        if k == len(cuts):
            cuts.append(_fills(values, mask, 20, ways[k][1], ways[k][0]) if k < len(ways)
                        else _whole(values, mask))
        kept = part(cuts[k][0], len(text))
        if not kept:
            continue
        boxes = np.array([f[:4] for f in kept])
        mine = [m for m in marks if (       # not the badge above it
            (boxes[:, 0] < m[2]) & (boxes[:, 2] > m[0])
            & (boxes[:, 1] < m[3]) & (boxes[:, 3] > m[1])).any() or _trails(m, boxes)]
        line = _line(text, kept, np.logical_or.reduce([m[4] for m in mine]), cuts[k][1], "name")
        if known is None:
            return line
        score = float(np.mean([looks_like(cut, char, known, 1.0)
                               for char, cut in upright(line, arc_of(line)).items()]))
        if score > best[0]:
            best = score, line
    return best[1]


def mend_number(sheet: Sheet, front: np.ndarray, known: dict) -> None:
    """Take digits with lines or shading drawn in them by their outlines instead."""
    def score(line: Line) -> float:
        return float(np.mean([looks_like(g.cut, g.char, known, 1.0) for g in line.glyphs]))
    line = sheet.number
    if "?" in line.text or score(line) > 0.55:
        return
    found, fill = _whole(sheet.image, line.mask)
    found = [f for f in found if f[3] - f[1] > 0.7 * line.height]
    if len(found) != len(line.glyphs):
        return
    whole = _line(line.text, found, line.mask, fill, "number")
    if score(whole) < score(line) + 0.1:
        return
    sheet.number = whole
    chest = _read_front(sheet.image, front, whole, True)
    sheet.front = chest or sheet.front


def best_number(sheet: Sheet, known: dict) -> None:
    """Read the number again, now that it is known what digits look like: a shadow
    can be larger than the digits that throw it."""
    def score(line: Line) -> float:
        return float(np.mean([looks_like(g.cut, g.char, known, 1.0) for g in line.glyphs]))
    line = sheet.number
    if "?" in line.text:
        return
    best = score(line) + 0.04, line
    for fill in _colours(sheet.image, line.mask, 4):
        for cut in CUTS:
            found, fill = _fills(sheet.image, line.mask, 60, cut, fill)
            found = [f for f in found if f[3] - f[1] > 0.6 * line.height]
            if len(found) == len(line.glyphs):
                new = _line(line.text, found, line.mask, fill, "number")
                if score(new) > best[0]:
                    best = score(new), new
    sheet.number = best[1]


def moved_over(sheet: Sheet, other: Sheet) -> Line | None:
    """The name of a sheet, taken to stand as on the same player's `other` one."""
    if not sheet.above or other.name is None:
        return None
    boxes = np.array([g.box for g in other.name.glyphs])
    mask = np.logical_or.reduce([m[4] for m in sheet.above if (
        (boxes[:, 0] < m[2]) & (boxes[:, 2] > m[0])
        & (boxes[:, 1] < m[3]) & (boxes[:, 3] > m[1])).any()] or [np.zeros_like(other.name.mask)])
    fills = np.zeros(mask.shape, bool)
    for g in other.name.glyphs:
        y, x = round(g.box[1]), round(g.box[0])
        part = fills[y:y + g.cut.shape[0] // FINE, x:x + g.cut.shape[1] // FINE]
        part |= g.cut[FINE // 2::FINE, FINE // 2::FINE][:part.shape[0], :part.shape[1]]
    if (fills & mask).sum() < 0.8 * fills.sum():
        return None
    return Line(other.name.glyphs, mask, _colours(sheet.image, fills & mask, 1)[0], "name")


def read_again(sheet: Sheet, name: str, known: dict) -> None:
    """Look for the name once more, now that it is known what letters look like."""
    if sheet.above:
        sheet.name = _read_name(sheet.image, sheet.above, name, known)


def likeness(a: np.ndarray, b: np.ndarray) -> float:
    """How alike two shapes are, 0..1, whatever their size."""
    wide, other = a.shape[1] / a.shape[0], b.shape[1] / b.shape[0]
    a, b = small(a), small(b)
    return float((a & b).sum() / max(1, (a | b).sum())) * (min(wide, other) / max(wide, other)) ** 0.5


def usual(groups: dict[str, list[np.ndarray]]) -> dict[str, tuple[np.ndarray, float]]:
    """{character: (its average shape, its usual width for its height)}."""
    return {char: (np.mean([small(s) for s in group], 0),
                   float(np.median([s.shape[1] / s.shape[0] for s in group])))
            for char, group in groups.items()}


def looks_like(shape: np.ndarray, char: str, known: dict, slack: float = 0.06) -> float:
    """How well a shape does as `char`, 0..1; 0 if it is more like another one, by
    more than `slack`."""
    if char not in known:
        return 0.0
    flat, wide = small(shape), shape.shape[1] / shape.shape[0]

    def score(mean, usual_width):
        ratio = min(wide, usual_width) / max(wide, usual_width)
        return float(np.minimum(flat, mean).sum() / np.maximum(flat, mean).sum()) * ratio ** 0.5
    mine = score(*known[char])
    return mine if mine > max(score(*k) for k in known.values()) - slack else 0.0


def has_hole(shape: np.ndarray) -> bool:
    return len(components(~np.pad(shape, 1), 20)) > 1


def whole(shape: np.ndarray, char: str) -> bool:
    """Whether a letter that has a hole in it came out with one, and none is riddled."""
    holes = len(components(~np.pad(shape, 1), 20)) - 1
    return holes <= 3 and (char not in "ABDOPQR" or holes > 0)


def small(shape: np.ndarray, side: int = 40) -> np.ndarray:
    """A shape on a little square, to compare it."""
    return shape[((np.arange(side) + 0.5) * shape.shape[0] / side).astype(int)][
        :, ((np.arange(side) + 0.5) * shape.shape[1] / side).astype(int)]


def _read_front(values: np.ndarray, front: np.ndarray, number: Line, whole: bool = False
                ) -> Line | None:
    """The number on the chest: the marks there that look like those on the back."""
    solid = (values[..., 3] > SOLID) & front
    if solid.sum() < 100:
        return None
    count, best = len(number.glyphs), (0.0, None)
    try:
        colours = [number.fill, *_colours(values, solid, 4)]
    except LetterError:
        return None
    for fill in colours:
        for cut in CUTS[:3]:
            found = _whole(values, solid)[0] if whole else _fills(values, solid, 40, cut, fill)[0]
            found = [f for f in found if 0.2 * number.height < f[3] - f[1] < 1.1 * number.height]
            like = [[likeness(f[4], g.cut) for f in found]
                    for g in number.glyphs]
            for i, a in enumerate(found):
                if count == 1:
                    tries = [((a,), like[0][i])]
                else:
                    tries = [((a, b), min(like[0][i], like[1][j])) for j, b in enumerate(found)
                             if 0.25 * (a[3] - a[1]) < (b[0] + b[2] - a[0] - a[2]) / 2 < 1.6 * (a[3] - a[1])
                             and _stands(a, b) > 0.75]
                for marks, score in tries:
                    score *= 1 + 0.1 * (a[3] - a[1]) / number.height    # of two, the larger
                    if score > best[0]:
                        best = score, (marks, fill)
        if best[0] > 0.8 or whole:
            break
    if best[0] < 0.62:
        return None
    marks, fill = best[1]
    out = _line(number.text, list(marks), solid, fill, "number")
    # A number that stands clear of the team's name is a mark of its own, all of it.
    x0, y0, x1, y1 = out.box
    edge = 0.4 * out.height

    def belongs(mark: tuple, g: Glyph) -> bool:
        if not (mark[0] < g.box[2] and mark[2] > g.box[0]
                and mark[1] < g.box[3] and mark[3] > g.box[1]):
            return False
        inside = mark[4][int(g.box[1]):int(g.box[3]) + 1, int(g.box[0]):int(g.box[2]) + 1]
        # A letter of the team's name may reach into the corner of a digit's box.
        return bool(inside.any()) and (inside.mean() > 0.25
                                       or inside.sum() > 0.5 * mark[4].sum())
    own = [m for m in components(solid, 8) if any(belongs(m, g) for g in out.glyphs)]
    if own and all(m[0] > x0 - edge and m[1] > y0 - edge and m[2] < x1 + edge
                   and m[3] < y1 + edge for m in own):
        out.mask = np.logical_or.reduce([m[4] for m in own])
    else:
        out.shared = True
    return out


# --------------------------------------------------------------------------
# what surrounds a fill
# --------------------------------------------------------------------------

@dataclass
class Style:
    """A line's colours: premultiplied RGBA by direction and by distance in steps of
    1 / FINE texel. Step 0 is the fill."""
    ink: np.ndarray                         # (WAYS, steps, 4)
    backing: np.ndarray | None = None       # what it is printed on, if not the cloth

    @property
    def spread(self) -> float:
        """How many texels it goes past the fill, at most."""
        return float(np.nonzero((self.ink[..., 3] > 0.1).any(0))[0].max()) / FINE


def _ways(index: np.ndarray, width: int) -> np.ndarray:
    """The direction each texel is seen in from its nearest fill texel."""
    h, w = index.shape
    yy, xx = np.mgrid[:h, :w]
    angle = np.arctan2(yy - index // width, xx - index % width)
    return np.round(angle / (2 * np.pi) * WAYS).astype(int) % WAYS


def _around(line: Line, shape: tuple, reach: int) -> tuple:
    """(slice of the sheet, union of the fills there, FINE times as large)."""
    x0, y0, x1, y1 = line.box
    x0, y0 = max(0, int(x0) - reach - 3), max(0, int(y0) - reach - 3)
    x1, y1 = min(shape[1], int(x1) + reach + 4), min(shape[0], int(y1) + reach + 4)
    fills = np.zeros(((y1 - y0) * FINE, (x1 - x0) * FINE), bool)
    for g in line.glyphs:
        at = round((g.box[1] - y0) * FINE), round((g.box[0] - x0) * FINE)
        part = fills[at[0]:at[0] + g.cut.shape[0], at[1]:at[1] + g.cut.shape[1]]
        part |= g.cut[:part.shape[0], :part.shape[1]]
    return np.s_[y0:y1, x0:x1], fills


def style_of(sheet: Sheet, line: Line) -> tuple[Style, np.ndarray]:
    """A line's colours, and the texels of the sheet it covers."""
    reach = REACH[line.kind]
    where, fills = _around(line, line.mask.shape, reach)
    part = sheet.image[where] * grown(line.mask, 2)[where][..., None]
    fine = resized(part, fills.shape[1], fills.shape[0])
    distance, index = nearest(fills, reach * FINE)
    ways = _ways(index, fills.shape[1])
    steps = np.minimum(np.ceil(distance), reach * FINE + 1).astype(int)
    last = reach * FINE
    ink = np.zeros((WAYS, last + 1, 4), np.float32)
    for d in range(1, last + 1):
        at = steps == d
        if not at.any():
            break
        colours, way = fine[at], ways[at]
        every = np.median(colours, 0)
        for k in range(WAYS):
            mine = colours[way == k]
            ink[k, d] = np.median(mine, 0) if len(mine) >= 6 else every
        if ink[:, d, 3].max() < 0.04:
            ink[:, d] = 0
            break
    backing = None
    calm = ink[:, 9:27].reshape(-1, 4)          # one solid colour from 3 to 9 texels away
    if line.shared and ink.shape[1] > 27 and np.median(np.abs(
            calm - np.median(calm, 0)).max(1)) < 0.05 and np.median(calm[:, 3]) > 0.95:
        backing = np.median(calm, 0)
        ink[:, 7:] = 0
    inside = fine[fills & (fine[..., 3] > INKED)]
    ink[:, 0] = np.median(inside, 0) if len(inside) else (*line.fill, 1)
    if not line.shared:
        covered = grown(line.mask, 3)
        for other in components((sheet.image[..., 3] > SOLID) & ~line.mask, 60):
            covered &= ~other[4]            # what stands close beside it stays whole
        return Style(ink), covered
    close = distance[FINE // 2::FINE, FINE // 2::FINE] <= (Style(ink).spread + 1.5) * FINE
    covered = np.zeros(line.mask.shape, bool)
    covered[where] = close[:part.shape[0], :part.shape[1]]
    return Style(ink, backing), covered & grown(line.mask, 2)


def paint(values: np.ndarray, placed: list, style: Style) -> np.ndarray:
    """`values` with shapes drawn on it. Each of `placed` is (shape, middle x,
    middle y, width, height, angle), in texels and radians."""
    if not placed:
        return values
    h, w = values.shape[:2]
    reach = int(style.spread) + 3
    far = [np.hypot(p[3], p[4]) / 2 + reach for p in placed]
    x0 = max(0, int(min(p[1] - r for p, r in zip(placed, far))))
    y0 = max(0, int(min(p[2] - r for p, r in zip(placed, far))))
    x1 = min(w, int(max(p[1] + r for p, r in zip(placed, far))) + 1)
    y1 = min(h, int(max(p[2] + r for p, r in zip(placed, far))) + 1)
    fills = np.zeros(((y1 - y0) * FINE, (x1 - x0) * FINE), bool)
    for (shape, mx, my, wide, tall, angle), r in zip(placed, far):
        ya, yb = (int(np.clip((my + s * r - y0) * FINE, 0, fills.shape[0])) for s in (-1, 1))
        xa, xb = (int(np.clip((mx + s * r - x0) * FINE, 0, fills.shape[1])) for s in (-1, 1))
        yy, xx = np.mgrid[ya:yb, xa:xb]
        dx, dy = (xx + 0.5) / FINE + x0 - mx, (yy + 0.5) / FINE + y0 - my
        c, s = np.cos(angle), np.sin(angle)
        u = ((dx * c + dy * s) / wide + 0.5) * shape.shape[1]
        v = ((dy * c - dx * s) / tall + 0.5) * shape.shape[0]
        on = (u >= 0) & (v >= 0) & (u < shape.shape[1]) & (v < shape.shape[0])
        hit = np.zeros(on.shape, bool)
        hit[on] = shape[v[on].astype(int), u[on].astype(int)]
        fills[ya:yb, xa:xb] |= hit
    distance, index = nearest(fills, reach * FINE)
    last = style.ink.shape[1] - 1
    steps = np.ceil(distance).astype(int)
    ink = style.ink[_ways(index, fills.shape[1]), np.minimum(steps, last)]
    ink = np.where((steps <= last)[..., None], ink, 0)
    small = ink.reshape(y1 - y0, FINE, x1 - x0, FINE, 4).mean((1, 3))
    out = values.copy()
    out[y0:y1, x0:x1] = small + out[y0:y1, x0:x1] * (1 - small[..., 3:])
    return out


# --------------------------------------------------------------------------
# the line letters stand on
# --------------------------------------------------------------------------

@dataclass
class Arc:
    """Where a line's letters stand: a circle, or a straight line if `radius` is 0.
    `turns` tells whether the letters lean with it."""
    x: float                                # middle of the line
    y: float
    slope: float                            # its direction there, radians
    radius: float                           # > 0 bulges up, < 0 down
    turns: bool

    def at(self, along: float) -> tuple[float, float, float]:
        """(x, y, angle) at a distance from the middle."""
        if not self.radius:
            return (self.x + along * np.cos(self.slope), self.y + along * np.sin(self.slope),
                    self.slope if self.turns else 0.0)
        turn = self.slope + along / self.radius
        cx, cy = (self.x - self.radius * np.sin(self.slope),
                  self.y + self.radius * np.cos(self.slope))
        return (cx + self.radius * np.sin(turn), cy - self.radius * np.cos(turn),
                turn if self.turns else 0.0)

    def along(self, x: float, y: float) -> float:
        if not self.radius:
            return (x - self.x) * np.cos(self.slope) + (y - self.y) * np.sin(self.slope)
        cx, cy = (self.x - self.radius * np.sin(self.slope),
                  self.y + self.radius * np.cos(self.slope))
        side = 1 if self.radius > 0 else -1
        turn = np.arctan2(side * (x - cx), side * (cy - y)) - self.slope
        return float((turn + np.pi) % (2 * np.pi) - np.pi) * self.radius


def turned(shape: np.ndarray, angle: float) -> np.ndarray:
    """A shape turned back by `angle`, cut to its size."""
    if abs(angle) > 0.01:
        big = np.pad(shape, int(0.25 * max(shape.shape)) + 2)
        turned_ = Image.fromarray((big * 255).astype(np.uint8)).rotate(
            np.degrees(angle), Image.BICUBIC, expand=True)
        shape = np.asarray(turned_) > 127
    return shape[np.ix_(shape.any(1), shape.any(0))]


def arc_of(line: Line) -> Arc:
    """The line a name stands on, from where its letters are."""
    points = np.array([g.middle for g in line.glyphs])
    x, y = points.T
    if len(points) < 3:
        slope = float(np.arctan2(y[-1] - y[0], x[-1] - x[0])) if len(points) > 1 else 0.0
        flat = abs(slope) < 0.08
        return Arc(float(x.mean()), float(y.mean()), 0.0 if flat else slope, 0.0, True)
    bend, tilt, _ = np.polyfit(x - x.mean(), y, 2)
    wide = np.ptp(x)
    if abs(bend) * wide ** 2 / 4 < 0.06 * line.height:      # as good as straight
        slope = float(np.arctan(np.polyfit(x, y, 1)[0]))
        arc = Arc(float(x.mean()), float(y.mean()), slope if abs(slope) > 0.03 else 0.0, 0.0, True)
    else:
        a = np.c_[x, y, np.ones(len(x))]
        cx, cy, c = np.linalg.lstsq(a, x ** 2 + y ** 2, rcond=None)[0]
        cx, cy = cx / 2, cy / 2
        radius = float(np.sqrt(c + cx ** 2 + cy ** 2)) * (1 if bend > 0 else -1)
        arc = Arc(cx, cy - radius, 0.0, radius, True)
        ends = [arc.along(*points[k]) for k in (0, -1)]
        mx, my, slope = arc.at(sum(ends) / 2)
        arc = Arc(mx, my, slope, radius, True)
    # Upright letters fill the least room when they are turned back the right way.
    room = [0.0, 0.0]
    for g in line.glyphs:
        angle = arc.at(arc.along(*g.middle))[2]
        for k, turn in enumerate((0.0, angle)):
            room[k] += np.prod(turned(g.cut, turn).shape) ** 0.5
    arc.turns = room[1] <= room[0]
    return arc


def upright(line: Line, arc: Arc | None) -> dict[str, np.ndarray]:
    """{letter: shape} of a line, each turned back to stand straight."""
    return {g.char: turned(g.cut, arc.at(arc.along(*g.middle))[2] if arc else 0.0)
            for g in line.glyphs if g.char != "?"}


def _sizes(line: Line, arc: Arc) -> np.ndarray:
    """(n, 2): width and height of each letter, standing straight."""
    return np.array([turned(g.cut, arc.at(arc.along(*g.middle))[2]).shape[::-1]
                     for g in line.glyphs]) / FINE


def cap_height(line: Line, arc: Arc) -> float:
    return float(np.median(_sizes(line, arc)[:, 1]))


def gap_of(line: Line) -> float:
    """The usual space between two letters or digits of a line."""
    if line.kind == "number":
        a, b = line.glyphs[0].box, line.glyphs[-1].box
        return b[0] - a[2]
    arc = arc_of(line)
    wide, at = _sizes(line, arc)[:, 0], [arc.along(*g.middle) for g in line.glyphs]
    return float(np.median(np.diff(at) - (wide[1:] + wide[:-1]) / 2))


def length_of(line: Line) -> float:
    arc = arc_of(line)
    wide, at = _sizes(line, arc)[:, 0], [arc.along(*g.middle) for g in line.glyphs]
    return float(at[-1] - at[0] + (wide[0] + wide[-1]) / 2)


def along(arc: Arc, cuts: list[np.ndarray], tall: float, gap: float, room: float) -> list:
    """Where `paint` puts a name's letters. One too long for `room` is narrowed."""
    wide = np.array([c.shape[1] * tall / c.shape[0] for c in cuts])
    if arc.radius:
        room = min(room, 2.2 * abs(arc.radius))     # no more than about a third of a circle
    full = wide.sum() + gap * (len(cuts) - 1)
    if full > room:
        wide, gap = wide * room / full, gap * room / full
        if room / full < 0.6:                       # and a very long one lowered as well
            tall *= (room / full / 0.6) ** 0.5
        full = room
    at, out = -full / 2, []
    for cut, w in zip(cuts, wide):
        x, y, angle = arc.at(at + w / 2)
        out.append((cut, x, y, w, tall, angle))
        at += w + gap
    return out


def in_row(line: Line, cuts: list[np.ndarray], gap: float, slope: float = 0.0) -> list:
    """Where `paint` puts a number, in place of the one `line` is. `gap` is a share
    of its height."""
    x0, y0, x1, y1 = line.box
    tall = line.height
    wide = [c.shape[1] * tall / c.shape[0] for c in cuts]
    full = sum(wide) + gap * tall * (len(cuts) - 1)
    at, out = -full / 2, []
    for cut, w in zip(cuts, wide):
        middle = at + w / 2
        out.append((cut, (x0 + x1) / 2 + middle * np.cos(slope),
                    (y0 + y1) / 2 + middle * np.sin(slope), w, tall, 0.0))
        at += w + gap * tall
    return out
