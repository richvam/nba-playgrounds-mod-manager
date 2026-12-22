"""PG2's clothes on a player who is going to PG1.

A PG2 garment is a shirt, a jacket, trousers, shorts, shoes, or an outfit that is
all of them and often a hat or a whole head as well. PG1 draws one outfit mesh,
so the garment takes the place of what it covers and the rest of the player's own
clothes stay. PG1's bodies carry a chest PG2 leaves out, which would show through
a snug shirt; body skin well under a garment is dropped.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import crosslook, pg1look, pg2look, pg2port
from .pg2look import SHIRT, SHOES, SHORTS, Look, LookError, Piece

TAKES = {"Shirt": {SHIRT}, "Jacket": {SHIRT}, "Trousers": {SHORTS}, "Shorts": {SHORTS},
         "Shoes": {SHOES}, "Outfit": {SHIRT, SHORTS, SHOES}}
HEAD_BONES = ("Bone__Head", "Bone__Neck")
# How deep under a garment skin may be hidden, how far outside it may have poked,
# and how near a hem or collar it is left alone (cm).
DEEP, POKED, HEM = 4.0, 1.2, 2.5


class Painter:
    """Paints materials of either game, told apart by how their paths begin."""

    def __init__(self, archive, read):
        self.archive = archive
        self.two, self.one = pg2look.Painter(archive), pg1look.Painter(read)

    def _for(self, asset: str):
        return self.one if asset.startswith(crosslook.ROOT) else self.two

    def surface(self, asset: str, piece: Piece | None = None):
        return self._for(asset).surface(asset, piece)

    def material(self, asset: str):
        return self._for(asset).material(asset)

    def image(self, path):
        return self.two.image(path)


def conflicts(items: list[pg2look.Item]) -> list[str]:
    """Names of items that would sit on a part another already takes."""
    taken: set[int] = set()
    out = []
    for item in items:
        if TAKES[item.kind] & taken:
            out.append(pg2look.item_name(item))
        taken |= TAKES[item.kind]
    return out


def trimmed(body: Piece, garments: list[Piece]) -> Piece:
    """A body without the skin that is well inside `garments`."""
    cover = crosslook.join(garments)
    surface = pg2port.Surface(cover.positions, cover.tris)
    tri, bary, distance = surface.closest(body.positions)
    points = surface.point(tri, bary)
    facing = (cover.normals[cover.tris[tri]] * bary[..., None]).sum(1)
    outside = ((body.positions - points) * facing).sum(1)
    hidden = (distance < DEEP) & (outside < POKED) & ((facing * body.normals).sum(1) > 0.2)
    # Hems: edges only one triangle has, once coincident vertices are joined.
    weld, where = pg2port.weld(cover.positions)
    ends = np.sort(weld[cover.tris][:, [[0, 1], [1, 2], [2, 0]]].reshape(-1, 2), 1)
    edges, count = np.unique(ends, axis=0, return_counts=True)
    rim = where[np.unique(edges[count == 1])]
    if len(rim):
        near = np.full(len(points), np.inf)
        for k in range(0, len(points), 1024):
            gap = points[k:k + 1024, None] - rim[None]
            near[k:k + 1024] = np.sqrt((gap ** 2).sum(-1)).min(1)
        hidden &= near > HEM
    keep = ~hidden[body.tris].all(1)
    return body.keep(keep) if keep.any() else body


def _of_head(piece: Piece) -> np.ndarray:
    """Which triangles move with the head or neck."""
    bones = np.isin(np.array(piece.bone_names)[piece.bones], HEAD_BONES)
    share = (piece.weights * bones).sum(1) / 255
    return share[piece.tris].mean(1) > 0.5


def wear(archive, look: Look, away: Look, items: list[pg2look.Item]) -> tuple[Look, Look]:
    """`look` and its away kit with PG2 garments put on."""
    clash = conflicts(items)
    if clash:
        raise LookError(f"{clash[0]} goes where another chosen item already is")
    taken = set().union(*(TAKES[i.kind] for i in items))
    out, new = [], []
    for side, of in enumerate((look, away)):
        pieces = [p for p in of.cloth + of.shoes if p.slot not in taken]
        worn = []
        for item in items:
            slot = min(TAKES[item.kind])
            for piece in pg2look.item_pieces(archive, item, look.build, bool(side)):
                worn.append(replace(piece, slot=slot))
        dressed = replace(of, cloth=[p for p in pieces + worn if p.slot != SHOES],
                          shoes=[p for p in pieces + worn if p.slot == SHOES])
        if any(item.hides_head for item in items):
            whole, dressed.cloth = dressed.cloth, []
            dressed.head = []
            for piece in whole:
                up = _of_head(piece)
                for mask, into in ((up, dressed.head), (~up, dressed.cloth)):
                    if mask.any():
                        into.append(piece.keep(mask))
        out.append(dressed)
        new.append(worn)
    out[0].body = [trimmed(crosslook.join(look.body), new[0])]
    return out[0], out[1]


def convert(read, archive, look: Look, away: Look, folder: str, stem: str,
            items: list[pg2look.Item], own_head: bool) -> crosslook.Files:
    """A player in PG2 garments as PG1 packages.

    `own_head`: the look is a PG1 player's, whose head stays the one PG1 ships.
    """
    painter = Painter(archive, read)
    look, away = wear(archive, look, away, items)
    writer = crosslook.PG1Writer(read, folder, stem, archive, look.build,
                                 look.shape if own_head else "")
    if not own_head or any(i.hides_head for i in items):
        crosslook.write_head(writer, painter, look)
    crosslook.write_body(writer, painter, look)
    crosslook.write_outfit(writer, painter, look, away)
    return writer.finish()
