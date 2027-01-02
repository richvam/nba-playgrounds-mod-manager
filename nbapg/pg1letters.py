"""The names and numbers on PG1's jerseys, lifted off the cloth they are painted on.

A PG1 jersey is three pictures per player and side: colour, normal and MARS (shine).
The name and number are painted into all three. MARS says in its blue how rough a
texel is: one flat value all over the cloth, another for each kind of print,
whatever pattern the cloth has. That cuts the letters out cleanly. Its alpha is how
far they shine, folds and all.

`lift` gives the lettering as a clear picture, the form `pg2letters` reads and
writes, and the cloth without it. `Cloth.printed` puts a lettering picture back:
colour as it is, shine by its colours, and its edges embossed as on the original.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

from . import pg2letters
from .jersey import components
from .pg2letters import LetterError, grown

SIZE = 1024
SHIRT = 600                                 # rows of a sheet the shirt is in
MIDDLE = np.s_[60:420, 640:960]             # the back, where there is mostly cloth
STRIPE = 18                                 # as wide as a stripe in the cloth gets
LONG = 72                                   # taller than the letters of a name


def mode(values: np.ndarray, step: float) -> np.ndarray:
    """The commonest of (n, k) values, as the median of those near it."""
    keys, count = np.unique((values / step).round().astype(int), axis=0, return_counts=True)
    near = (np.abs(keys[:, None] - keys[None]).max(-1) <= 1) @ count
    best = keys[near.argmax()] * step
    return np.median(values[np.abs(values - best).max(-1) < 1.5 * step], 0)


def smooth(values: np.ndarray, hole: np.ndarray) -> np.ndarray:
    """(h, w, k) with `hole` filled by what lies around it, without a seam."""
    def fill(v, w):
        if min(w.shape) < 3 or (w > 0).all():
            return v / np.maximum(w, 1e-6)[..., None]
        h, n = w.shape
        big_v = np.pad(v, ((0, h % 2), (0, n % 2), (0, 0)))
        big_w = np.pad(w, ((0, h % 2), (0, n % 2)))
        shape = (big_w.shape[0] // 2, 2, big_w.shape[1] // 2, 2)
        less_w = big_w.reshape(shape).sum((1, 3))
        less_v = big_v.reshape(*shape, -1).sum((1, 3))
        scale = 1 / np.maximum(less_w, 1)
        below = fill(less_v * scale[..., None], less_w * scale)
        up = pg2letters.resized(below.astype(np.float32), big_w.shape[1], big_w.shape[0])[:h, :n]
        own = np.minimum(w, 1)[..., None]
        out = up * (1 - own) + v
        for _ in range(12):                 # settle what was filled
            near = sum(np.roll(out, s, a) for s in (-1, 1) for a in (0, 1)) / 4
            out = np.where(own > 0, out, near)
        return out
    clear = (~hole).astype(np.float32)
    return fill(values.astype(np.float32) * clear[..., None], clear)


def patterned(values: np.ndarray, hole: np.ndarray, allowed: np.ndarray, beside: np.ndarray,
              tile: int = 24) -> np.ndarray:
    """`hole` filled piece by piece with the cloth elsewhere that fits best there:
    stripes go on, and a weave repeats. `beside` is no cloth but a trim or a panel: a
    piece neither comes from there nor is matched to it."""
    out, todo = values.astype(np.float32).copy(), hole.copy()
    edge, half = 8, tile // 2 + 8
    h, w = hole.shape
    good = allowed & ~hole & ~beside
    # A patch may be taken from where all of it is good.
    clear = ~grown(~good, 1)
    sums = np.pad(clear, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    side = 2 * half
    full = (sums[side:, side:] - sums[:-side, side:] - sums[side:, :-side]
            + sums[:-side, :-side]) == side * side
    ys, xs = np.nonzero(full)
    if len(ys) < 50:
        return smooth(values, hole)
    while todo.any():
        known = ~todo
        rim = todo & grown(known, 1)
        ry, rx = np.nonzero(rim)
        # the rim texel with the most known around it
        k = np.pad(known, half).astype(np.int32).cumsum(0).cumsum(1)
        k = np.pad(k, ((1, 0), (1, 0)))
        around = (k[ry + side, rx + side] - k[ry, rx + side] - k[ry + side, rx] + k[ry, rx])
        at = around.argmax()
        y = int(np.clip(ry[at] - half, 0, h - side))
        x = int(np.clip(rx[at] - half, 0, w - side))
        want, have = out[y:y + side, x:x + side], known[y:y + side, x:x + side]
        cloth = have & ~beside[y:y + side, x:x + side]
        alone = cloth.sum() < 30            # nothing here to match
        py, px = np.nonzero(have if alone else cloth)
        pick = np.linspace(0, len(py) - 1, min(160, len(py))).astype(int)
        py, px = py[pick], px[pick]
        near = np.nonzero(np.abs(xs - x) < 130)[0]
        near = near if len(near) > 50 else np.arange(len(xs))
        near = near[::max(1, len(near) // 2500)]
        cost = np.zeros(len(near))
        for a in range(0, len(near), 500):
            n = near[a:a + 500]
            cost[a:a + 500] = np.abs(out[ys[n][:, None] + py, xs[n][:, None] + px, :3]
                                     - want[py, px, :3]).sum(-1).mean(1)
        cost += 0.02 * np.abs(xs[near] - x)
        n = near[cost.argmin()]
        sy, sx = ys[n], xs[n]
        for dy in range(-2, 3):             # and a little beside it
            for dx in range(-3, 4):
                ty, tx = ys[n] + dy, xs[n] + dx
                if 0 <= ty < full.shape[0] and 0 <= tx < full.shape[1] and full[ty, tx]:
                    c = np.abs(out[ty + py, tx + px, :3] - want[py, px, :3]).sum(-1).mean()
                    if c < cost.min() - 1e-6:
                        cost[cost.argmin()], sy, sx = c, ty, tx
        patch = out[sy:sy + side, sx:sx + side]
        shift = 0.0 if alone else np.median((want - patch)[cloth], 0)
        take = ~have
        take[:edge // 2], take[-edge // 2:], take[:, :edge // 2], take[:, -edge // 2:] = (
            False, False, False, False)
        if not take.any():
            take = ~have
        want[take] = (patch + shift)[take]
        todo[y:y + side, x:x + side] &= ~take
    return out.clip(0, 255)


@dataclass
class Cloth:
    """One side of a jersey taken apart."""
    full: dict[str, np.ndarray]             # the pictures as they are, the shirt's rows
    letters: Image.Image                    # the lettering alone
    marks: np.ndarray                       # where it is
    on: np.ndarray                          # where the shirt is
    trims: np.ndarray                       # its trims and bands
    stripes: np.ndarray                     # the upright stripes in the cloth

    def under(self, hole: np.ndarray) -> np.ndarray:
        """(rows, width, 7): colour, normal XY and the MARS blue and alpha, with the
        cloth going on where `hole` is."""
        out = self._layers()
        whole, colour = out.copy(), self.full["D"][..., :3]
        letters = np.asarray(self.letters)[..., 3] > 0
        bare = self.on & ~grown(letters, 2) & ~hole
        quiet = ~grown(self.trims, 14) & ~grown(self.stripes, 4)
        edges = grown(self.trims, 8)
        for piece in components(grown(hole, 6), 1):     # a name, a number
            mine = hole & piece[4]
            beside = grown(mine, 14) & bare & quiet
            if not beside.any():
                beside = grown(mine, 30) & bare
            base = mode(colour[beside], 10.0) if beside.any() else colour[mine].mean(0)
            odd = np.abs(colour - base).sum(-1) > 60
            # A wide field of another colour is a panel or the lining, not a pattern.
            panel = grown(~grown(~(odd & ~letters), STRIPE // 2 + 1), STRIPE // 2 + 5)
            beside &= ~panel
            striped = bool((self.stripes & grown(mine, 3)).any())
            if striped or self._all_round(beside, odd):
                made = patterned(whole, mine, bare, edges | panel)
                fill = smooth(whole, hole | grown(letters | self.trims, 2))
                fill[..., :3] = made[..., :3]
                if striped:
                    fill[..., 5:] = made[..., 5:]
            else:                           # nor does a panel beside it run into it
                fill = smooth(whole, hole | grown(letters | self.trims | odd, 2))
            out[mine] = fill[mine]
        return out

    @staticmethod
    def _all_round(beside: np.ndarray, odd: np.ndarray, block: int = 24) -> bool:
        """Whether the cloth has a pattern on most sides, not one drawing at one end."""
        ys, xs = np.nonzero(beside)
        where = ys // block * 1000 + xs // block
        _, index, count = np.unique(where, return_inverse=True, return_counts=True)
        share = np.bincount(index.ravel(), odd[ys, xs]) / np.maximum(count, 1)
        return len(count) > 0 and float((share[count > 20] > 0.03).mean() if (count > 20).any()
                                        else 0) > 0.4

    def printed(self, new: np.ndarray) -> dict[str, Image.Image]:
        """The shirt's rows of the three pictures, with other lettering in place of the old.
        `new` is as `pg2letters.premultiplied` gives a picture."""
        old = pg2letters.premultiplied(self.letters)
        changed = np.abs(new - old).max(-1) > 3 / 255
        gone = np.zeros(changed.shape, bool)
        for c in components(old[..., 3] > 0, 1):    # all of a mark goes, or none of it
            if (c[4] & changed).sum() > 0.25 * c[4].sum():
                gone |= c[4]
            else:                           # only brushed by what stands beside it
                gone |= c[4] & changed & (new[..., 3] < old[..., 3])
        hole = grown(gone, 3)
        changed |= gone
        out = {k: v.copy() for k, v in self.full.items()}
        bare = self._layers()
        if gone.any():
            bare = np.where(hole[..., None], self.under(hole), bare)
        cover, near = new[..., 3:], grown(changed, 3)[..., None]
        # Where a mark stays beside the change its texels are in `bare` already.
        cover = cover * (grown(changed, 1) | hole)[..., None]
        tone = new[..., :3] * 255 * (cover > 0)
        out["D"][..., :3] = np.where(near, bare[..., :3] * (1 - cover) + tone, out["D"][..., :3])
        slope, ink = _slope(new[..., 3]), self._ink(old, new)
        strength = self._emboss(_slope(old[..., 3]))
        out["N"][..., :2] = np.where(near, bare[..., 3:5] + slope * strength, out["N"][..., :2])
        out["M"][..., 2:] = np.where(near, bare[..., 5:] * (1 - cover) + ink * cover,
                                     out["M"][..., 2:])
        return {k: Image.fromarray(v.clip(0, 255).round().astype(np.uint8), "RGBA")
                for k, v in out.items()}

    def _layers(self) -> np.ndarray:
        return np.concatenate([self.full["D"][..., :3], self.full["N"][..., :2],
                               self.full["M"][..., 2:]], -1)

    def _emboss(self, slope: np.ndarray) -> float:
        """How strongly the original's edges stand out in its normal map."""
        at = np.abs(slope).max(-1) > 0.05
        if at.sum() < 100:
            return 0.0
        off = (self.full["N"][..., :2] - 127.5)[at]
        return float(np.clip((off * slope[at]).sum() / (slope[at] ** 2).sum(), -300, 300))

    def _ink(self, old: np.ndarray, new: np.ndarray) -> np.ndarray:
        """The MARS blue and alpha of each lettering texel, by what its colour had."""
        out = np.zeros((*new.shape[:2], 2), np.float32)
        ink, drawn = old[..., 3] > 0.9, new[..., 3] > 0.05
        out[drawn] = np.median(self.full["M"][ink][:, 2:], 0) if ink.any() else (90, 210)
        if not ink.any() or not drawn.any():
            return out
        keys = (old[ink][:, :3] * 10).round().astype(int)
        seen, index, count = np.unique(keys, axis=0, return_inverse=True, return_counts=True)
        mars, index = self.full["M"][ink][:, 2:], index.ravel()
        big = np.nonzero(count > max(20, 0.004 * len(keys)))[0]
        if not len(big):
            return out
        values = np.array([np.median(mars[index == k], 0) for k in big])
        tone = new[drawn][:, :3] / new[drawn][:, 3:] * 10
        nearest = np.concatenate([np.abs(tone[a:a + 50000, None] - seen[big][None]).sum(-1).argmin(1)
                                  for a in range(0, len(tone), 50000)])
        out[drawn] = values[nearest]
        return out


def _slope(alpha: np.ndarray) -> np.ndarray:
    """How steep the edge of the print is, across and down."""
    soft = (alpha + sum(np.roll(alpha, s, a) for s in (-1, 1) for a in (0, 1))) / 5
    return np.stack([np.roll(soft, -1, 1) - np.roll(soft, 1, 1),
                     np.roll(soft, -1, 0) - np.roll(soft, 1, 0)], -1)


def _runs(mask: np.ndarray) -> np.ndarray:
    """How wide the mark is at each texel, along its row."""
    edge = np.diff(np.pad(mask, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    (y, start), (_, end) = np.nonzero(edge == 1), np.nonzero(edge == -1)
    out = np.zeros(mask.shape[0] * (mask.shape[1] + 1) + 1, np.int64)
    wide, across = end - start, mask.shape[1] + 1
    np.add.at(out, y * across + start, wide)
    np.add.at(out, y * across + end, -wide)
    return out[:-1].cumsum().reshape(mask.shape[0], across)[:, :-1]


def stripes(mask: np.ndarray, colour: np.ndarray, rim: np.ndarray) -> np.ndarray:
    """The upright stripes among the marks, between the letters as well. They start
    or end at the `rim` of the shirt."""
    runs = _runs(mask)
    thin = mask & (runs <= STRIPE)
    out = np.zeros(mask.shape, bool)
    for c in components(thin, 40):
        if c[3] - c[1] < LONG or c[2] - c[0] > 0.5 * (c[3] - c[1]) or not (c[4] & rim).any():
            continue
        ys, xs = np.nonzero(c[4])
        wide, line = np.median(runs[c[4]]), np.polyfit(ys, xs, 2)
        if np.abs(np.polyval(line, ys) - xs).mean() > 0.6 * wide:
            continue
        out |= c[4] & (runs <= 1.6 * wide + 1)     # not the stem of a letter it runs into
        if (c[4] & rim).sum() > 0.6 * c[4].sum():
            continue                        # the edge of an armhole, which ends there
        ends = np.polyfit(ys, xs, 1)        # it goes on past a letter
        yy = np.arange(mask.shape[0])
        at = np.where((yy < c[1]) | (yy >= c[3]), np.polyval(ends, yy), np.polyval(line, yy))
        near = np.abs(np.arange(mask.shape[1])[None] - at[:, None]) < wide / 2 + 14
        mine = np.abs(colour - np.median(colour[c[4]], 0)).sum(-1) < 70
        out |= grown(thin & near & mine & (runs <= wide + 2), 2) & thin & (runs <= wide + 2)
    return out


def lift(images: dict[str, Image.Image], back: np.ndarray, front: np.ndarray,
         by_colour: bool = False, marks: np.ndarray | None = None) -> Cloth:
    """Take one side of a jersey apart. `images` are its "D", "N" and "M" ("N" may be
    left out to only read it); `back` and `front` are where those halves of the shirt
    are on a sheet.

    What shines otherwise than the cloth is lettering; `by_colour`, what has another
    colour, for a shirt whose MARS is poor. `marks` is where the lettering is, if known
    from the other side of the same jersey.
    """
    full = {k: np.asarray(i.convert("RGBA").resize((SIZE, SIZE)), np.float32)[:SHIRT]
            for k, i in images.items()}
    colour, rough = full["D"][..., :3], full["M"][..., 2]
    cloth = mode(rough[MIDDLE].reshape(-1, 1), 6.0)[0]
    ink = np.abs(rough - cloth) > 9
    if by_colour:
        ink = np.abs(colour - mode(colour[MIDDLE].reshape(-1, 3), 10.0)).sum(-1) > 70
    given, lines = marks, np.zeros(ink.shape, bool)
    marks = np.zeros(ink.shape, bool)
    for half in (back, front):
        part = ink & half
        rim = half & grown(~half, 3)
        drawn = stripes(part, colour, half & grown(~half, 20))
        for c in components(part & ~drawn, 12):
            if not (c[4] & rim).any():      # else it is a trim or a seam
                marks |= c[4]
        lines |= drawn
    if given is not None:
        marks = given
    if not marks.any():
        raise LetterError("there is nothing on the jersey")
    hole = grown(marks, 3)
    under = smooth(colour, grown(marks, 5))
    print_ = max(10.0, float(np.median(np.abs(rough - cloth)[marks])))
    off = np.maximum(np.abs(colour - under).sum(-1) / 90, np.abs(rough - cloth) / print_)
    alpha = np.where(~grown(~marks, 1), 1.0, off.clip(0, 1)) * hole
    alpha[alpha < 0.12] = 0
    a = alpha[..., None]
    tone = np.where(a > 0, (colour - under * (1 - a)) / np.maximum(a, 1e-3), 0)
    letters = np.concatenate([tone.clip(0, 255), a * 255], -1).round().astype(np.uint8)
    return Cloth(full, Image.fromarray(letters, "RGBA"), marks, back | front,
                 ink & ~marks & ~lines, lines)
