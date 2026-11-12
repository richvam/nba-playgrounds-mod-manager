"""Porting a PG2 player's face (and optionally head shape) onto a PG1 head.

PG1 and PG2 heads are different meshes with different UV layouts (checked:
PG1 `_N` against PG2 `_N` for 25 players present in both games correlate at
~0.0 under any fixed scale/offset), so PG2 texture pixels cannot simply be
pasted into a PG1 sheet. Instead the texture is **re-projected through 3D**:

1. Both heads' LOD0 surfaces are read (PG1 through `mesh`, PG2 through
   `pg2.read_skeletal_lod0`). They are bound to the same
   `Body_Type_01_Skeleton` (identical bone list and reference pose in both
   games), so they already share one space, Z up, face toward +Y.
2. Optionally the PG1 head is reshaped first (`morph_head`): its skin
   vertices are pulled onto the PG2 skin surface (closest point, smoothed,
   five passes), blending to zero over ~9 cm toward the neck loop so the seam
   with the body stays exact; eyes, teeth and tongue - separate shells that
   both games ship with the same triangle counts - are moved and scaled onto
   PG2's. Topology, UVs, weights and sections are untouched.
3. Each PG1 head texel is rasterised to its 3D point (on the reshaped head,
   or on the original after a scale + translation ICP of the PG2 face onto
   it), sent to the closest point on the PG2 skin, and given the PG2 UV
   there by barycentric interpolation (`correspond`).
4. The PG2 maps are sampled at those UVs.

**Channel mapping** (inferred from PG2's own material parameter names - the
mask texture parameter is literally called
"Mask Map (R)Red Skin (G)Thin Skin (B)Extra Mask [Beard] (A)Hair" - and from
comparing shipped textures of players in both games):

* PG2 `_A` / `_AO` is *not* colour: it is "AO Linear Grayscale" (R=G=B). PG2
  colours skin in the shader from vector parameters `0-Color1` (base skin),
  `1-Color2` (red skin areas: lips, ears), `0-Hair Color`. So PG1 `_D` is
  synthesised: each colour goes through `pg2_colour_to_pg1` (a per-channel
  power law fitted against PG1 `_D` medians of players in both games), then
  `lerp(Color1, Color2, Mask.R*0.15)`, pulled toward the hair colour by
  `Mask.B*0.8` (beard) and `Mask.A` (hair), times AO normalised to its
  median, and converted to sRGB.
* PG1 `_N` (BC5, RG) <- PG2 `_N` (BC5, RG) directly. The tangent frames of
  the two meshes differ, so fine detail is approximate.
* PG1 `_Mars` is R=0, G~AO, B~roughness, A~specular (shipped means 0 / 209 /
  122 / 11 for Bill Russell). Only G (AO) is replaced, by the PG2 AO rescaled
  to the donor's mean; R/B/A keep the donor's values.

Texels outside the head's UV islands (the PG1 sheet also holds the body) are
recoloured by the ratio of new to old median skin colour so the neck and arms
match the new face.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from . import pg2

# PG2 `0-Color1` (linear) -> PG1 `_D` median skin (linear), per channel
# `exp(b) * c ** a`. Fitted on 41 players present in both games; PG2's
# shader evidently brightens dark tones more than light ones, so a plain gain
# (1x for light skin, 4-12x for dark) does not fit. Approximate.
SKIN_POWER = np.array([0.547, 0.636, 0.574], dtype=np.float32)
SKIN_LOG_SCALE = np.array([-0.353, -0.468, -0.719], dtype=np.float32)
RED_SKIN_MIX = 0.15
BEARD_MIX = 0.8


def pg2_colour_to_pg1(c) -> np.ndarray:
    c = np.maximum(np.asarray(c, np.float32)[..., :3], 1e-4)
    return np.exp(SKIN_LOG_SCALE) * c ** SKIN_POWER


class PortError(ValueError):
    pass


def srgb_to_linear(x: np.ndarray) -> np.ndarray:
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


# --------------------------------------------------------------------------
# PG2-side maps
# --------------------------------------------------------------------------

@dataclass
class PG2Face:
    """A PG2 player's head maps, all in PG2 head UV space, floats 0..1."""
    ao: np.ndarray                    # (H, W)
    mask: np.ndarray                  # (H, W, 4)
    normal: np.ndarray | None         # (H, W, 2) or None
    params: dict = field(default_factory=dict)

    def albedo_linear(self) -> np.ndarray:
        def colour(key, fallback):
            v = self.params.get(key)
            if isinstance(v, tuple) and len(v) >= 3:
                return np.array(v[:3], dtype=np.float32)
            return np.array(fallback, dtype=np.float32)

        c1 = colour("0-Color1", (0.05, 0.03, 0.015))
        c2 = colour("1-Color2", tuple(c1 * np.array([1.6, 0.8, 0.8])))
        # PG2's hair colour maps to an odd hue through the skin fit, so hair is
        # drawn as a darkened skin tone instead.
        hair = c1 * 0.15
        r, _g, b, a = (self.mask[..., i:i + 1] for i in range(4))
        c1, c2, hair = (pg2_colour_to_pg1(c) for c in (c1, c2, hair))
        base = c1 * (1 - RED_SKIN_MIX * r) + c2 * (RED_SKIN_MIX * r)
        base = base * (1 - BEARD_MIX * b) + hair * (BEARD_MIX * b)
        base = base * (1 - a) + hair * a
        # Normalise AO so the typical skin texel lands on the mapped colour.
        ao = self.ao / max(float(np.median(self.ao[self.ao > 0.05])) if (self.ao > 0.05).any()
                           else 1.0, 1e-3)
        return base * np.clip(ao, 0, 1.5)[..., None]

    def skin_linear(self) -> np.ndarray:
        c1 = self.params.get("0-Color1")
        if isinstance(c1, tuple):
            return pg2_colour_to_pg1(c1)
        return np.median(self.albedo_linear().reshape(-1, 3), axis=0)


def _float(img: Image.Image, mode: str) -> np.ndarray:
    return np.asarray(img.convert(mode), dtype=np.float32) / 255.0


def load_face(archive: pg2.PG2Archive, player: pg2.PG2Player,
              size: int = 1024) -> PG2Face:
    """Decode a PG2 player's head maps. Missing maps fall back to neutral."""
    def tex(role):
        path = player.textures.get(role)
        if not path:
            return None
        img = archive.texture(path)
        return img.resize((size, size), Image.BILINEAR) if img.size != (size, size) else img

    shade = tex("albedo") or tex("ao")
    ao = _float(shade, "L") if shade is not None else np.full((size, size), 0.85, np.float32)
    mask_img = tex("mask")
    mask = _float(mask_img, "RGBA") if mask_img is not None \
        else np.zeros((size, size, 4), np.float32)
    normal_img = tex("normal")
    normal = _float(normal_img, "RGB")[..., :2] if normal_img is not None else None
    params = {}
    if player.head_material:
        try:
            params = pg2.resolved_material_parameters(archive, player.head_material)
        except Exception:
            params = {}
    return PG2Face(ao, mask, normal, params)


# --------------------------------------------------------------------------
# rasterising
# --------------------------------------------------------------------------

def _raster(tri_xy: np.ndarray, values: np.ndarray, width: int, height: int,
            depth: np.ndarray | None = None):
    """Rasterise triangles with barycentric interpolation of per-corner values.

    `tri_xy` (T, 3, 2) in pixel coordinates, `values` (T, 3, C). When `depth`
    (T, 3) is given the largest depth wins. Returns (image (H, W, C), mask).
    """
    channels = values.shape[2]
    out = np.zeros((height, width, channels), np.float32)
    best = np.full((height, width), -np.inf, np.float32)
    filled = np.zeros((height, width), bool)
    for t in range(len(tri_xy)):
        (x0, y0), (x1, y1), (x2, y2) = tri_xy[t]
        minx = max(int(math.floor(min(x0, x1, x2))), 0)
        maxx = min(int(math.ceil(max(x0, x1, x2))), width - 1)
        miny = max(int(math.floor(min(y0, y1, y2))), 0)
        maxy = min(int(math.ceil(max(y0, y1, y2))), height - 1)
        if minx > maxx or miny > maxy:
            continue
        det = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(det) < 1e-12:
            continue
        xs, ys = np.meshgrid(np.arange(minx, maxx + 1) + 0.5,
                             np.arange(miny, maxy + 1) + 0.5)
        w0 = ((y1 - y2) * (xs - x2) + (x2 - x1) * (ys - y2)) / det
        w1 = ((y2 - y0) * (xs - x2) + (x0 - x2) * (ys - y2)) / det
        w2 = 1 - w0 - w1
        inside = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not inside.any():
            continue
        v = values[t]
        interp = (w0[..., None] * v[0] + w1[..., None] * v[1] + w2[..., None] * v[2])
        region = (slice(miny, maxy + 1), slice(minx, maxx + 1))
        if depth is not None:
            d = w0 * depth[t, 0] + w1 * depth[t, 1] + w2 * depth[t, 2]
            inside &= d > best[region]
            best[region] = np.where(inside, d, best[region])
        out[region] = np.where(inside[..., None], interp, out[region])
        filled[region] |= inside
    return out, filled


def main_surface(positions: np.ndarray, tris: np.ndarray, min_share: float = 0.4) -> np.ndarray:
    """Triangles of the welded components at least `min_share` the size of the largest.

    Drops eyeballs, teeth and tongue, which are separate shells, while
    keeping skin split only by UV seams. (A share of the whole mesh does not
    work: one row of teeth is over 10% of some heads.)
    """
    keys = np.round(positions / 0.01).astype(np.int64)
    _, weld = np.unique(keys, axis=0, return_inverse=True)
    weld = weld.reshape(-1)
    parent = np.arange(weld.max() + 1)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in weld[tris]:
        ra, rb, rc = find(a), find(b), find(c)
        parent[rb] = ra
        parent[find(rc)] = ra
    roots = np.array([find(i) for i in weld[tris[:, 0]]])
    ids, counts = np.unique(roots, return_counts=True)
    keep = set(ids[counts >= min_share * counts.max()].tolist()) or {ids[np.argmax(counts)]}
    return tris[np.isin(roots, list(keep))]


# --------------------------------------------------------------------------
# 3D surface correspondence
# --------------------------------------------------------------------------

def weld(positions: np.ndarray, tol: float = 0.01) -> tuple[np.ndarray, np.ndarray]:
    """(per-vertex welded id, welded positions): merges UV-seam duplicates."""
    keys = np.round(np.asarray(positions, np.float64) / tol).astype(np.int64)
    _, first, ids = np.unique(keys, axis=0, return_index=True, return_inverse=True)
    ids = ids.reshape(-1)
    return ids, np.asarray(positions, np.float32)[first]


def closest_point_on_triangles(p, a, b, c):
    """Closest point to `p` on triangles (a, b, c), all (..., 3) arrays.

    Returns (barycentric (..., 3), squared distance (...)). Ericson's region
    tests (Real-Time Collision Detection 5.1.5), vectorised.
    """
    ab, ac, ap = b - a, c - a, p - a
    d1 = (ab * ap).sum(-1)
    d2 = (ac * ap).sum(-1)
    bp = p - b
    d3 = (ab * bp).sum(-1)
    d4 = (ac * bp).sum(-1)
    cp = p - c
    d5 = (ab * cp).sum(-1)
    d6 = (ac * cp).sum(-1)
    va = d3 * d6 - d5 * d4
    vb = d5 * d2 - d1 * d6
    vc = d1 * d4 - d3 * d2

    def safe(x):
        return np.where(np.abs(x) < 1e-20, 1e-20, x)

    denom = safe(va + vb + vc)
    v = vb / denom
    w = vc / denom
    bary = np.stack([1 - v - w, v, w], -1)
    zero = np.zeros_like(d1)
    one = np.ones_like(d1)

    def put(mask, uu, vv, ww):
        nonlocal bary
        bary = np.where(mask[..., None], np.stack([uu, vv, ww], -1), bary)

    # Edge regions first; vertex regions (which take priority) last.
    t_bc = np.clip((d4 - d3) / safe((d4 - d3) + (d5 - d6)), 0, 1)
    put((va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0), zero, 1 - t_bc, t_bc)
    t_ac = np.clip(d2 / safe(d2 - d6), 0, 1)
    put((vb <= 0) & (d2 >= 0) & (d6 <= 0), 1 - t_ac, zero, t_ac)
    t_ab = np.clip(d1 / safe(d1 - d3), 0, 1)
    put((vc <= 0) & (d1 >= 0) & (d3 <= 0), 1 - t_ab, t_ab, zero)
    put((d6 >= 0) & (d5 <= d6), zero, zero, one)
    put((d3 >= 0) & (d4 <= d3), zero, one, zero)
    put((d1 <= 0) & (d2 <= 0), one, zero, zero)
    q = bary[..., 0:1] * a + bary[..., 1:2] * b + bary[..., 2:3] * c
    return bary, ((p - q) ** 2).sum(-1)


class Surface:
    """A triangle surface prepared for closest-point queries."""

    def __init__(self, positions, tris, uvs=None):
        self.positions = np.asarray(positions, np.float32)
        self.tris = np.asarray(tris, np.int64).reshape(-1, 3)
        self.uvs = None if uvs is None else np.asarray(uvs, np.float32)
        self._wid, self._wpos = weld(self.positions)
        wt = self._wid[self.tris].ravel()
        n = len(self._wpos)
        order = np.argsort(wt, kind="stable")
        deg = np.bincount(wt, minlength=n)
        width = max(int(deg.max()), 1)
        starts = np.concatenate([[0], np.cumsum(deg)[:-1]])
        slot = np.arange(len(wt)) - np.repeat(starts, deg)
        vt = np.full((n, width), -1, np.int64)
        vt[wt[order], slot] = order // 3
        used = deg > 0                  # welded points no triangle touches
        self._wpos = self._wpos[used]
        self._vt = vt[used]

    def closest(self, points, k: int = 4, chunk: int = 2048):
        """Closest surface point to each of `points` (N, 3).

        Candidates are the triangles around the k nearest (welded) vertices,
        which finds the true closest triangle for points near an even mesh.
        Returns (triangle index (N,), barycentric (N, 3), distance (N,)).
        """
        points = np.asarray(points, np.float32).reshape(-1, 3)
        n = len(points)
        tri_out = np.zeros(n, np.int64)
        bary_out = np.zeros((n, 3), np.float32)
        dist_out = np.zeros(n, np.float32)
        wpos = self._wpos
        w2 = (wpos ** 2).sum(1)
        k = max(1, min(k, len(wpos)))
        P = self.positions
        for s in range(0, n, chunk):
            q = points[s:s + chunk]
            d = (q ** 2).sum(1)[:, None] + w2[None] - 2 * q @ wpos.T
            near = np.argpartition(d, k - 1, axis=1)[:, :k]
            cand = self._vt[near].reshape(len(q), -1)
            valid = cand >= 0
            cand = np.where(valid, cand, 0)
            tri = self.tris[cand]
            bary, dist = closest_point_on_triangles(
                q[:, None, :], P[tri[..., 0]], P[tri[..., 1]], P[tri[..., 2]])
            dist = np.where(valid, dist, np.inf)
            best = np.argmin(dist, axis=1)
            rows = np.arange(len(q))
            tri_out[s:s + chunk] = cand[rows, best]
            bary_out[s:s + chunk] = bary[rows, best]
            dist_out[s:s + chunk] = np.sqrt(np.maximum(dist[rows, best], 0))
        return tri_out, bary_out, dist_out

    def point(self, tri, bary) -> np.ndarray:
        corners = self.positions[self.tris[tri]]
        return (corners * np.asarray(bary)[..., None]).sum(-2)

    def uv(self, tri, bary) -> np.ndarray:
        corners = self.uvs[self.tris[tri]]
        return (corners * np.asarray(bary)[..., None]).sum(-2)


def vertex_normals(positions: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Outward area-weighted normals, shared across welded (seam) duplicates.

    Unreal is left-handed and these meshes wind clockwise seen from outside,
    so the outward normal is (c - a) x (b - a); checked against the packed
    normals both games ship (median dot product 0.999).
    """
    wid, wpos = weld(positions)
    wt = wid[np.asarray(tris, np.int64)]
    fn = np.cross(wpos[wt[:, 2]] - wpos[wt[:, 0]], wpos[wt[:, 1]] - wpos[wt[:, 0]])
    acc = np.zeros_like(wpos)
    for i in range(3):
        np.add.at(acc, wt[:, i], fn)
    acc /= np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)
    return acc[wid]


def fit_scale_translation(src, target: Surface, iterations: int = 12
                          ) -> tuple[float, np.ndarray]:
    """ICP for `s * src + t` onto `target`: uniform scale and translation only.

    Both games bind heads to the same skeleton, so the start (identity) is
    already close; rotation is deliberately left out.
    """
    src = np.asarray(src, np.float64)
    s, t = 1.0, np.zeros(3)
    for _ in range(iterations):
        moved = (s * src + t).astype(np.float32)
        tri, bary, dist = target.closest(moved)
        dst = target.point(tri, bary).astype(np.float64)
        keep = dist <= np.percentile(dist, 90) + 1e-6       # trim outliers
        a, b = src[keep], dst[keep]
        ac, bc = a - a.mean(0), b - b.mean(0)
        s = float(np.clip((ac * bc).sum() / max((ac * ac).sum(), 1e-12), 0.7, 1.4))
        t = b.mean(0) - s * a.mean(0)
    return s, t


def face_region(positions: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Points on the front of the face: above the chin, facing +Y."""
    used = np.unique(tris)
    p = np.asarray(positions)[used]
    n = vertex_normals(positions, tris)[used]
    z0, z1 = p[:, 2].min(), p[:, 2].max()
    keep = (n[:, 1] > 0.35) & (p[:, 2] > z0 + 0.35 * (z1 - z0))
    return p[keep] if keep.sum() > 20 else p


@dataclass
class Correspondence:
    """For each texel of a PG1 head sheet: the PG2 UV it shows, if any."""
    uv: np.ndarray            # (H, W, 2) PG2 UVs
    covered: np.ndarray       # (H, W) bool: inside a PG1 head UV island with a match
    distance: np.ndarray | None = None   # (H, W) cm from the texel to the PG2 surface
    scale: float = 1.0
    offset: np.ndarray | None = None


def pg2_surface(pg2_mesh) -> Surface:
    """The PG2 head's skin, without eyes, teeth and tongue."""
    tris2 = main_surface(pg2_mesh.positions, pg2_mesh.indices)
    return Surface(pg2_mesh.positions, tris2, pg2_mesh.uvs)


def correspond(pg1_positions, pg1_uvs, pg1_tris, pg2_mesh, size: int,
               align: bool = True, max_distance: float = 4.0) -> Correspondence:
    """Map each PG1 head texel to a PG2 head UV by true 3D proximity.

    1. Rasterise the PG1 head in its own UV space, storing each texel's 3D point.
    2. Both heads are bound to `Body_Type_01_Skeleton` and already overlap.
       With `align`, a scale + translation ICP on the front of the face refines
       that so features line up on a different-shaped PG1 head. Pass
       `align=False` for a PG1 head already morphed onto the PG2 surface.
    3. Each point goes to the closest point on the PG2 skin; the PG2 UV there
       (interpolated barycentrically) is what the texel shows.
    """
    surf = pg2_surface(pg2_mesh)
    s, t = 1.0, np.zeros(3)
    if align:
        s, t = fit_scale_translation(face_region(pg2_mesh.positions, surf.tris),
                                     Surface(pg1_positions, pg1_tris))
    tris = np.asarray(pg1_tris, np.int64)
    pos_img, pos_ok = _raster(np.asarray(pg1_uvs)[tris] * size,
                              np.asarray(pg1_positions, np.float32)[tris], size, size)
    query = (pos_img[pos_ok].astype(np.float64) - t) / s          # into PG2 space
    tri, bary, dist = surf.closest(query.astype(np.float32))
    uv = np.zeros((size, size, 2), np.float32)
    uv[pos_ok] = surf.uv(tri, bary)
    d = np.full((size, size), np.inf, np.float32)
    d[pos_ok] = dist * s
    covered = pos_ok & (d <= max_distance)
    return Correspondence(uv, covered, d, s, t)


# --------------------------------------------------------------------------
# head shape: morph a PG1 head onto the PG2 surface
# --------------------------------------------------------------------------

def _edges(wt: np.ndarray) -> np.ndarray:
    e = np.concatenate([wt[:, [0, 1]], wt[:, [1, 2]], wt[:, [2, 0]]])
    e.sort(1)
    return e


def neck_loop(wt: np.ndarray, wpos: np.ndarray) -> np.ndarray:
    """Welded vertices of the lowest open boundary loop (where the body joins)."""
    u, c = np.unique(_edges(wt), axis=0, return_counts=True)
    border = u[c == 1]
    if not len(border):
        return np.zeros(0, np.int64)
    parent: dict[int, int] = {}

    def find(i):
        while parent.setdefault(i, i) != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b in border:
        parent[find(int(a))] = find(int(b))
    loops: dict[int, list[int]] = {}
    for v in np.unique(border):
        loops.setdefault(find(int(v)), []).append(int(v))
    best = min(loops.values(), key=lambda vs: float(wpos[vs, 2].mean()))
    return np.array(best, np.int64)


def _graph_distance(wt, wpos, sources) -> np.ndarray:
    e = np.unique(_edges(wt), axis=0)
    length = np.linalg.norm(wpos[e[:, 0]] - wpos[e[:, 1]], axis=1).astype(np.float64)
    d = np.full(len(wpos), np.inf)
    d[sources] = 0
    for _ in range(1000):
        old = d.copy()
        np.minimum.at(d, e[:, 0], d[e[:, 1]] + length)
        np.minimum.at(d, e[:, 1], d[e[:, 0]] + length)
        if np.array_equal(old, d):
            break
    return d


def _smooth(values: np.ndarray, wt: np.ndarray, steps: int) -> np.ndarray:
    e = np.unique(_edges(wt), axis=0)
    deg = np.bincount(e.ravel(), minlength=len(values)).astype(np.float64)[:, None]
    for _ in range(steps):
        acc = np.zeros_like(values)
        np.add.at(acc, e[:, 0], values[e[:, 1]])
        np.add.at(acc, e[:, 1], values[e[:, 0]])
        values = 0.5 * values + 0.5 * np.where(deg > 0, acc / np.maximum(deg, 1), values)
    return values


def shells(positions: np.ndarray, tris: np.ndarray) -> list[np.ndarray]:
    """Row indices into `tris` of each welded connected component."""
    tris = np.asarray(tris, np.int64)
    wid, _ = weld(positions)
    wt = wid[tris]
    parent = np.arange(wid.max() + 1)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in wt:
        ra = find(a)
        parent[find(b)] = ra
        parent[find(c)] = ra
    roots = np.array([find(a) for a in wt[:, 0]])
    return [np.where(roots == r)[0] for r in np.unique(roots)]


@dataclass
class MorphResult:
    positions: np.ndarray        # (V, 3) new PG1 head positions
    normals: np.ndarray          # (V, 3)
    tangents: np.ndarray         # (V, 3)
    skin_tris: np.ndarray        # the main skin surface's triangles
    moved: float                 # mean displacement of the skin, cm
    residual: float              # mean distance of the face to the PG2 surface, cm
    matched_shells: int = 0      # eyes / teeth / tongue moved onto PG2's
    neck_moved: float = 0.0      # largest move of a neck-loop vertex (should be 0)


def morph_head(positions, normals, tangents, tris, pg2_mesh,
               blend: tuple[float, float] = (1.0, 9.0), iterations: int = 5
               ) -> MorphResult:
    """Pull a PG1 head's skin onto the PG2 head surface; carry the shells along.

    `tris` is every triangle of the head (all sections). The PG1 topology,
    UVs, skin weights and sections are kept, so no buffer changes size. The
    neck loop where the body joins stays exactly put, blending into the PG2
    shape over `blend` cm (graph distance along the surface). Eyeballs, teeth
    and tongue - separate shells, and PG2 ships the same ones - are moved and
    scaled onto the matching PG2 shell (same triangle count, nearest centre).
    """
    positions = np.asarray(positions, np.float32)
    tris = np.asarray(tris, np.int64).reshape(-1, 3)
    skin = main_surface(positions, tris)
    surf = pg2_surface(pg2_mesh)

    wid, wpos = weld(positions)
    wt = wid[skin]
    skin_w = np.unique(wt)
    neck = neck_loop(wt, wpos)
    dist = _graph_distance(wt, wpos, neck) if len(neck) else np.full(len(wpos), np.inf)
    x = np.clip((dist - blend[0]) / max(blend[1] - blend[0], 1e-6), 0, 1)
    weight = (x * x * (3 - 2 * x))[:, None]
    not_skin = np.setdiff1d(np.arange(len(wpos)), skin_w)
    weight[not_skin] = 0

    start = wpos.astype(np.float64)
    cur = start.copy()
    for it in range(iterations):
        tri, bary, _ = surf.closest(cur[skin_w].astype(np.float32))
        disp = np.zeros_like(cur)
        disp[skin_w] = surf.point(tri, bary) - cur[skin_w]
        if it < iterations - 1:
            disp = _smooth(disp, wt, 2 * (iterations - 1 - it))
        cur = cur + weight * disp
    moved_w = cur - start

    new_pos = positions.copy()
    in_skin = np.isin(wid, skin_w)
    new_pos[in_skin] = cur[wid[in_skin]]

    # Shells: every triangle outside the skin surface, in any section.
    pg2_idx = np.asarray(pg2_mesh.indices, np.int64)
    pg2_shells = []
    for sh in shells(pg2_mesh.positions, pg2_idx):
        pts = np.asarray(pg2_mesh.positions)[np.unique(pg2_idx[sh])].astype(np.float64)
        pg2_shells.append((len(sh), (pts.min(0) + pts.max(0)) / 2, pts.max(0) - pts.min(0)))
    skin_keys = set(map(tuple, skin.tolist()))
    rest = np.array([t for t in tris.tolist() if tuple(t) not in skin_keys],
                    np.int64).reshape(-1, 3)
    matched = 0
    used: set[int] = set()
    for sh in (shells(positions, rest) if len(rest) else []):
        verts = np.unique(rest[sh])
        p = positions[verts].astype(np.float64)
        centre = (p.min(0) + p.max(0)) / 2
        options = [i for i, (n, c, _) in enumerate(pg2_shells)
                   if n == len(sh) and i not in used
                   and np.linalg.norm(c - centre) < 8.0]
        if options:
            i = min(options, key=lambda o: np.linalg.norm(pg2_shells[o][1] - centre))
            used.add(i)
            _, c2, ext2 = pg2_shells[i]
            ext1 = np.maximum(p.max(0) - p.min(0), 1e-3)
            scale = float(np.clip(np.mean(ext2 / ext1), 0.7, 1.4))
            new_pos[verts] = (c2 + (p - centre) * scale).astype(np.float32)
            matched += 1
        else:
            # Unmatched: ride along with the nearest skin vertex.
            d = np.linalg.norm(wpos[skin_w] - centre.astype(np.float32), axis=1)
            new_pos[verts] = (p + moved_w[skin_w[np.argmin(d)]]).astype(np.float32)

    # Normals recomputed on the moved skin, blended back to the donor's at the
    # neck so the seam with the body shades the same.
    old_n = np.asarray(normals, np.float32)
    fresh = vertex_normals(new_pos, skin)
    mix = np.clip(weight[wid, 0] * 4, 0, 1)[:, None]
    new_n = np.where(in_skin[:, None], old_n * (1 - mix) + fresh * mix, old_n)
    new_n /= np.maximum(np.linalg.norm(new_n, axis=1, keepdims=True), 1e-8)
    tan = np.asarray(tangents, np.float32)
    tan = tan - new_n * (tan * new_n).sum(1, keepdims=True)
    bad = np.linalg.norm(tan, axis=1) < 1e-4
    if bad.any():
        tan[bad] = np.cross(new_n[bad], np.array([0, 0, 1], np.float32))
    tan /= np.maximum(np.linalg.norm(tan, axis=1, keepdims=True), 1e-8)

    _, _, res = surf.closest(face_region(new_pos, skin))
    neck_moved = float(np.abs(moved_w[neck]).max()) if len(neck) else 0.0
    return MorphResult(new_pos, new_n, tan, skin,
                       float(np.linalg.norm(moved_w[skin_w], axis=1).mean()),
                       float(res.mean()), matched, neck_moved)


def sample(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """Nearest-neighbour sample of an (h, w, C) image at UVs (wrapping)."""
    h, w = image.shape[:2]
    x = (np.mod(uv[..., 0], 1.0) * w).astype(int).clip(0, w - 1)
    y = (np.mod(uv[..., 1], 1.0) * h).astype(int).clip(0, h - 1)
    return image[y, x]


def _dilate(values: np.ndarray, mask: np.ndarray, steps: int = 3):
    """Grow `values` a few pixels outward from `mask` (seam padding)."""
    values = values.copy()
    mask = mask.copy()
    for _ in range(steps):
        acc = np.zeros_like(values)
        cnt = np.zeros(mask.shape, np.float32)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            m = np.roll(mask, (dy, dx), axis=(0, 1))
            acc += np.roll(values, (dy, dx), axis=(0, 1)) * m[..., None]
            cnt += m
        grow = (~mask) & (cnt > 0)
        values[grow] = acc[grow] / cnt[grow][:, None]
        mask = mask | grow
    return values, mask


# --------------------------------------------------------------------------
# composing PG1 textures
# --------------------------------------------------------------------------

@dataclass
class PortedTextures:
    diffuse: Image.Image | None = None
    normal: Image.Image | None = None
    mars: Image.Image | None = None
    coverage: float = 0.0


def port_textures(face: PG2Face, corr: Correspondence,
                  donor_d: Image.Image | None, donor_n: Image.Image | None,
                  donor_mars: Image.Image | None,
                  port_normals: bool = True) -> PortedTextures:
    """Write the PG2 face into copies of the donor's three head maps."""
    out = PortedTextures(coverage=float(corr.covered.mean()))
    size = corr.covered.shape[0]
    covered = corr.covered

    def fit(img: Image.Image | None, mode: str):
        if img is None:
            return None
        img = img.convert(mode)
        return img.resize((size, size), Image.LANCZOS) if img.size != (size, size) else img

    d = fit(donor_d, "RGBA")
    if d is not None:
        old = srgb_to_linear(np.asarray(d, np.float32)[..., :3] / 255.0)
        new_face = sample(face.albedo_linear(), corr.uv)
        old_skin = np.median(old[covered], axis=0) if covered.any() else old.reshape(-1, 3).mean(0)
        new_skin = face.skin_linear()
        ratio = new_skin / np.maximum(old_skin, 1e-4)
        result = old * ratio                            # body and the rest of the sheet
        grown, grown_mask = _dilate(new_face, covered)
        result[grown_mask] = grown[grown_mask]
        rgb = (linear_to_srgb(result) * 255 + 0.5).astype(np.uint8)
        alpha = np.asarray(d, np.uint8)[..., 3:4]
        out.diffuse = Image.fromarray(np.concatenate([rgb, alpha], -1), "RGBA")

    n = fit(donor_n, "RGBA")
    if n is not None and port_normals and face.normal is not None:
        arr = np.asarray(n, np.float32) / 255.0
        new_n = sample(face.normal, corr.uv)
        grown, grown_mask = _dilate(new_n, covered)
        arr[..., :2][grown_mask] = grown[grown_mask]
        out.normal = Image.fromarray((arr * 255 + 0.5).astype(np.uint8), "RGBA")

    m = fit(donor_mars, "RGBA")
    if m is not None:
        arr = np.asarray(m, np.float32) / 255.0
        ao = sample(face.ao[..., None], corr.uv)
        target = arr[..., 1][covered].mean() if covered.any() else 0.8
        ao = ao * (target / max(float(ao[covered].mean()) if covered.any() else 1.0, 1e-3))
        grown, grown_mask = _dilate(np.clip(ao, 0, 1), covered)
        arr[..., 1][grown_mask] = grown[grown_mask][:, 0]
        out.mars = Image.fromarray((arr * 255 + 0.5).astype(np.uint8), "RGBA")
    return out


def preview(face: PG2Face, size: int = 256) -> Image.Image:
    """The synthesised PG2 colour map (in PG2 UV space), for the UI."""
    rgb = (linear_to_srgb(face.albedo_linear()) * 255 + 0.5).astype(np.uint8)
    return Image.fromarray(rgb, "RGB").resize((size, size), Image.BILINEAR)


# --------------------------------------------------------------------------
# head shape, exact: PG2 geometry re-UV'd into the donor's head islands
# --------------------------------------------------------------------------
#
# `morph_head` keeps the donor topology and pulls it onto the PG2 surface by
# closest point. That cannot establish feature correspondence (eyelids, lip
# line, eye corners), so in game the lids were pulled open and the mouth
# gaped. `transplant_head` instead keeps PG2's own skin triangles - exact
# shape, closed lids, PG2's mouth - and only changes what PG1 needs changed:
#
# * UVs: every PG2 skin triangle is assigned one donor UV island (the island
#   of the closest donor triangle, smoothed by majority vote), and each of its
#   corners gets the donor UV at its closest point *within that island*, so a
#   vertex on an island seam is split, one copy per island. All UVs land in
#   the donor's head islands of the shared skin/body sheet; the head region of
#   that sheet is then re-baked from PG2's maps through the PG2 UVs
#   (`bake_transplant`), so texture and geometry agree whatever the UV warp.
# * The neck: PG2's head runs lower than PG1's. It is cut at the plane of the
#   donor's neck ring and the cut loop is moved onto that ring (the move fades
#   out over `fade` cm). Every donor ring vertex is reproduced exactly -
#   position, normal, weights, UV - so the body still welds; PG2's extra ring
#   vertices lie on the ring's edges between them.
# * Skin weights come from the nearest donor skin vertex (the PG1 head is
#   rigid on Bone__Head down to the neck blend; PG1 has no jaw bone).
# * Eyeballs and teeth/tongue are the donor's own shells (their UVs point
#   into the donor's eye texture and skin sheet), moved and scaled into PG2's
#   eye sockets and mouth (matched by triangle count, nearest centre).

@dataclass
class TransplantResult:
    sections: list               # [skelmesh.NewSection], one per donor section
    skin_section: int            # which of them holds the skin
    skin_positions: np.ndarray   # (V, 3) new skin vertices (also in sections)
    skin_tris: np.ndarray        # (T, 3) into skin_positions
    skin_uvs: np.ndarray         # (V, 2) donor-sheet UVs
    skin_pg2_uvs: np.ndarray     # (V, 2) PG2 UVs of the same vertices (for baking)
    donor_skin_tris: np.ndarray  # the donor's skin triangles (its head islands)
    ring_exact: bool             # every donor neck-ring vertex reproduced exactly
    ring_max_move: float         # largest move of a PG2 vertex to meet the ring, cm
    matched_shells: int          # donor eyes / teeth / tongue placed in PG2's spots
    uv_flipped: float            # share of skin triangles with flipped UV winding
    seam_splits: int             # vertices duplicated across donor UV islands
    skin_mean_error: float = 0.0  # cm, new skin to the PG2 skin surface
    skin_p95_error: float = 0.0
    moved: float = 0.0           # mean distance of the new skin to the donor's, cm


def _ordered_loop(edges: np.ndarray) -> np.ndarray:
    """Vertices of a closed edge loop in walking order."""
    adj: dict[int, list[int]] = {}
    for a, b in edges:
        adj.setdefault(int(a), []).append(int(b))
        adj.setdefault(int(b), []).append(int(a))
    start = min(adj)
    order, prev, cur = [start], -1, start
    while len(order) <= len(adj):
        nxt = [n for n in adj[cur] if n != prev]
        if not nxt or nxt[0] == start:
            break
        prev, cur = cur, nxt[0]
        order.append(cur)
    return np.array(order, np.int64)


def _boundary_loop(wt: np.ndarray, wpos: np.ndarray) -> np.ndarray:
    """Lowest boundary loop of welded triangles `wt`, in walking order."""
    ring = neck_loop(wt, wpos)
    u, c = np.unique(_edges(wt), axis=0, return_counts=True)
    border = u[c == 1]
    return _ordered_loop(border[np.isin(border, ring).all(1)])


def _tri_adjacency(wt: np.ndarray) -> list[np.ndarray]:
    e = _edges(wt)
    tri = np.tile(np.arange(len(wt)), 3)
    key = e[:, 0] * (int(e.max()) + 1) + e[:, 1]
    order = np.argsort(key, kind="stable")
    key, tri = key[order], tri[order]
    same = key[1:] == key[:-1]
    nb: list[list[int]] = [[] for _ in range(len(wt))]
    for x, y in zip(tri[:-1][same].tolist(), tri[1:][same].tolist()):
        nb[x].append(y)
        nb[y].append(x)
    return [np.array(n, np.int64) for n in nb]


def uv_islands(tris: np.ndarray) -> np.ndarray:
    """Island id per triangle: components sharing (unwelded) vertex indices."""
    tris = np.asarray(tris, np.int64)
    parent = np.arange(int(tris.max()) + 1)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in tris:
        ra = find(a)
        parent[find(b)] = ra
        parent[find(c)] = ra
    roots = np.array([find(a) for a in tris[:, 0]])
    return np.unique(roots, return_inverse=True)[1].reshape(-1)


def _face_frames(positions, uvs, tris):
    """Per-face orthonormal (T, B, N), T ~ dP/du and B ~ dP/dv.

    That is the convention both games' packed tangents follow (checked on a
    PG1 head: median cosine 0.99 for T, 0.97 for cross(N, T) * sign).
    """
    tris = np.asarray(tris, np.int64)
    p = np.asarray(positions, np.float64)[tris]
    u = np.asarray(uvs, np.float64)[tris]
    e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    d1, d2 = u[:, 1] - u[:, 0], u[:, 2] - u[:, 0]
    det = d1[:, 0] * d2[:, 1] - d2[:, 0] * d1[:, 1]
    det = np.where(np.abs(det) < 1e-14, 1e-14, det)
    tu = (e1 * d2[:, 1:2] - e2 * d1[:, 1:2]) / det[:, None]
    tv = (e2 * d1[:, 0:1] - e1 * d2[:, 0:1]) / det[:, None]
    n = np.cross(e2, e1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    t = tu - n * (tu * n).sum(1, keepdims=True)
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-12)
    b = np.cross(n, t)
    sign = np.where((b * tv).sum(1) < 0, -1.0, 1.0)
    return t, b * sign[:, None], n, sign, tu


def vertex_tangents(positions, normals, uvs, tris):
    """Per-vertex tangent (dP/du, orthogonalised to the normal) and binormal sign."""
    tris = np.asarray(tris, np.int64)
    _t, _b, _n, sign, tu = _face_frames(positions, uvs, tris)
    n_v = len(positions)
    acc = np.zeros((n_v, 3))
    sacc = np.zeros(n_v)
    for i in range(3):
        np.add.at(acc, tris[:, i], tu / np.maximum(np.linalg.norm(tu, axis=1, keepdims=True), 1e-12))
        np.add.at(sacc, tris[:, i], sign)
    nrm = np.asarray(normals, np.float64)
    acc -= nrm * (acc * nrm).sum(1, keepdims=True)
    bad = np.linalg.norm(acc, axis=1) < 1e-9
    acc[bad] = np.cross(nrm[bad], [0, 0, 1])
    acc /= np.maximum(np.linalg.norm(acc, axis=1, keepdims=True), 1e-12)
    return acc.astype(np.float32), np.where(sacc < 0, -1, 1).astype(np.int8)


def _signed_uv_area(uv, tris):
    a, b, c = uv[tris[:, 0]], uv[tris[:, 1]], uv[tris[:, 2]]
    return (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (c[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1])


def _components(tris: np.ndarray, n: int) -> np.ndarray:
    parent = np.arange(n)

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a, b, c in tris:
        ra = find(a)
        parent[find(b)] = ra
        parent[find(c)] = ra
    return np.array([find(i) for i in range(n)])


def _fit_uvs(cp_uv, tris, welded, positions, free_welded, vert_island, island_tris,
             donor_uv, data_weight: float = 0.05, rounds: int = 4):
    """Fold-free UVs near the closest-point ones.

    Closest-point UVs fold where the PG2 and donor surfaces disagree (lips,
    nostrils, ear folds). Each connected UV chart is instead solved as a
    harmonic map (cotangent weights on the PG2 surface, clamped positive, so a
    disc stays one-to-one) with its border pinned to the closest-point UVs and
    a weak pull of every vertex toward its closest-point UV, so features stay
    roughly where the donor has them. Borders on `free_welded` (PG2's own eye
    and mouth openings) are not pinned. Pulls are dropped around any triangle
    still folded and the chart is solved again. Results are clamped inside
    the chart's donor island. Copies of one point with one UV (PG2's own UV
    seams) move together.
    """
    tris = np.asarray(tris, np.int64)
    q = np.round(np.asarray(cp_uv) / 1e-5).astype(np.int64)
    group = np.unique(np.stack([welded, q[:, 0], q[:, 1]], 1), axis=0,
                      return_inverse=True)[1].reshape(-1)
    ng = int(group.max()) + 1
    gt = group[tris]
    count = np.bincount(group, minlength=ng)[:, None]
    g_cp = np.zeros((ng, 2))
    np.add.at(g_cp, group, cp_uv)
    g_cp /= count
    g_pos = np.zeros((ng, 3))
    np.add.at(g_pos, group, positions)
    g_pos /= count
    g_w = np.zeros(ng, np.int64)
    g_w[group] = welded
    g_isl = np.zeros(ng, np.int64)
    g_isl[group] = vert_island
    comp = _components(gt, ng)

    wts: dict[tuple[int, int], float] = {}
    p = g_pos[gt]
    for k in range(3):
        u = p[:, k] - p[:, (k + 2) % 3]
        v = p[:, (k + 1) % 3] - p[:, (k + 2) % 3]
        cot = (u * v).sum(1) / np.maximum(np.linalg.norm(np.cross(u, v), axis=1), 1e-9)
        for a, b, c in zip(gt[:, k].tolist(), gt[:, (k + 1) % 3].tolist(), cot.tolist()):
            key = (a, b) if a < b else (b, a)
            wts[key] = wts.get(key, 0.0) + 0.5 * c
    e = np.array(list(wts), np.int64).reshape(-1, 2)
    w = np.maximum(np.array(list(wts.values())), 0.02)
    ue, uc = np.unique(_edges(gt), axis=0, return_counts=True)
    border = np.unique(ue[uc == 1])
    pinned = np.zeros(ng, bool)
    pinned[border] = ~np.isin(g_w[border], np.asarray(list(free_welded), np.int64))

    flat = np.concatenate([donor_uv, np.zeros((len(donor_uv), 1), np.float32)], 1)
    clamp = {k: Surface(flat, t) for k, t in island_tris.items()}
    ref = -1.0 if np.median(_signed_uv_area(
        donor_uv, np.concatenate(list(island_tris.values())))) < 0 else 1.0
    conf = np.ones(ng)
    guv = g_cp.copy()
    for _ in range(rounds):
        for cid in np.unique(comp):
            sel = np.where(comp == cid)[0]
            n = len(sel)
            if n < 3 or not pinned[sel].any():
                continue
            loc = np.full(ng, -1, np.int64)
            loc[sel] = np.arange(n)
            inside = (loc[e[:, 0]] >= 0) & (loc[e[:, 1]] >= 0)
            a, b, ww = loc[e[inside, 0]], loc[e[inside, 1]], w[inside]
            A = np.zeros((n, n))
            np.add.at(A, (a, b), -ww)
            np.add.at(A, (b, a), -ww)
            diag = np.zeros(n)
            np.add.at(diag, a, ww)
            np.add.at(diag, b, ww)
            lam = data_weight * float(np.median(diag[diag > 0])) * conf[sel]
            A[np.arange(n), np.arange(n)] += diag + lam
            rhs = lam[:, None] * g_cp[sel]
            pin = np.where(pinned[sel])[0]
            A[pin] = 0
            A[pin, pin] = 1
            rhs[pin] = g_cp[sel][pin]
            guv[sel] = np.linalg.solve(A, rhs)
            k = int(np.bincount(g_isl[sel]).argmax())
            pts = np.concatenate([guv[sel], np.zeros((n, 1))], 1).astype(np.float32)
            tri, bary, dist = clamp[k].closest(pts)
            out = dist > 1e-6
            guv[sel[out]] = clamp[k].point(tri, bary)[out, :2]
        bad = _signed_uv_area(guv, gt) * ref <= 1e-10
        if not bad.any():
            break
        drop = np.zeros(ng, bool)
        drop[gt[bad].ravel()] = True
        for _ring in range(2):
            grow = drop.copy()
            grow[e[drop[e[:, 0]], 1]] = True
            grow[e[drop[e[:, 1]], 0]] = True
            drop = grow
        conf[drop] = 0.0
    return guv[group].astype(np.float32)


def transplant_head(donor: dict, donor_sections: list, pg2_mesh,
                    fade: float = 6.0) -> TransplantResult:
    """Build a PG1 head LOD0 from PG2's own geometry (see the notes above).

    `donor` is `skelmesh.decode_lod` of the donor head (plus "sign", the
    binormal sign per vertex); `donor_sections` its `SkelSection`s. Returns
    one `skelmesh.NewSection` per donor section, in order.
    """
    from .skelmesh import NewSection

    D_pos = np.asarray(donor["positions"], np.float32)
    D_uv = np.asarray(donor["uvs"], np.float32)
    D_nrm = np.asarray(donor["normals"], np.float32)
    D_tan = np.asarray(donor["tangents"], np.float32)
    D_bones = np.asarray(donor["bones"], np.int64)
    D_w = np.asarray(donor["weights"], np.int64)
    D_sign = np.asarray(donor.get("sign", np.ones(len(D_pos))), np.int8)
    D_tris = np.asarray(donor["indices"], np.int64).reshape(-1, 3)
    sec_tris = [D_tris[s.base_index // 3:s.base_index // 3 + s.num_triangles]
                for s in donor_sections]
    skin_keys = set(map(tuple, main_surface(D_pos, D_tris).tolist()))
    in_skin = [np.array([tuple(t) in skin_keys for t in st.tolist()], bool) for st in sec_tris]
    has_skin = [bool(m.any()) for m in in_skin]
    if sum(has_skin) != 1:
        raise PortError("the donor head's skin is not in exactly one section")
    skin_sec = has_skin.index(True)
    d_skin = sec_tris[skin_sec][in_skin[skin_sec]]

    # ---- PG2 skin, cut at the donor's neck ring --------------------------
    P2 = np.asarray(pg2_mesh.positions, np.float32)
    T2 = np.asarray(pg2_mesh.indices, np.int64).reshape(-1, 3)
    UV2 = np.asarray(pg2_mesh.uvs, np.float32)
    N2 = np.asarray(pg2_mesh.normals, np.float32) if pg2_mesh.normals is not None \
        else vertex_normals(P2, T2)
    s2 = main_surface(P2, T2)

    dwid, dwpos = weld(D_pos)
    ring = _boundary_loop(dwid[d_skin], dwpos)
    ring_p = dwpos[ring].astype(np.float64)
    c = ring_p.mean(0)
    _, _, vt = np.linalg.svd(ring_p - c)
    axis = vt[2] * (1 if vt[2][2] > 0 else -1)
    e1 = np.cross(axis, [0, 1.0, 0])
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(axis, e1)

    above = ((P2[s2].astype(np.float64) - c) @ axis).mean(1) > 0
    skin2 = main_surface(P2, s2[above])
    wid2, wpos2 = weld(P2)
    wpos2 = wpos2.astype(np.float64)
    wt2 = wid2[skin2]
    loop2 = _boundary_loop(wt2, wpos2)
    if len(loop2) < len(ring):
        raise PortError("the PG2 neck has fewer vertices than the donor's neck ring")

    def angle(p):
        q = p - c
        return np.mod(np.arctan2(q @ e2, q @ e1), 2 * np.pi)

    a_ring = angle(ring_p)
    o = np.argsort(a_ring)
    ring_s, a_ring_s, ring_p_s = ring[o], a_ring[o], ring_p[o]
    a_loop = angle(wpos2[loop2])

    def on_ring(a):
        """Point of the donor ring polyline at angle `a`."""
        k = np.searchsorted(a_ring_s, a) % len(a_ring_s)
        j = (k - 1) % len(a_ring_s)
        a0, a1 = a_ring_s[j], a_ring_s[k]
        span = np.mod(a1 - a0, 2 * np.pi)
        span = np.where(span == 0, 2 * np.pi, span)
        f = (np.mod(a - a0, 2 * np.pi) / span)[:, None]
        return ring_p_s[j] * (1 - f) + ring_p_s[k] * f

    target = on_ring(a_loop)
    # Each donor ring vertex claims the nearest loop vertex (by angle).
    exact: dict[int, int] = {}
    for ri in range(len(ring_s)):
        diff = np.abs(np.angle(np.exp(1j * (a_loop - a_ring_s[ri]))))
        for li in np.argsort(diff):
            if int(li) not in exact:
                exact[int(li)] = int(ring_s[ri])
                target[li] = dwpos[ring_s[ri]]
                break
    disp_loop = target - wpos2[loop2]
    dist = _graph_distance(wt2, wpos2, loop2)
    x = np.clip(dist / fade, 0, 1)
    fall = 1 - x * x * (3 - 2 * x)
    used2 = np.unique(wt2)
    dd = np.linalg.norm(wpos2[used2][:, None] - wpos2[loop2][None], axis=2)
    w = 1.0 / np.maximum(dd, 1e-3) ** 2
    disp = np.zeros_like(wpos2)
    disp[used2] = (w @ disp_loop) / w.sum(1, keepdims=True)
    disp *= fall[:, None]
    disp[loop2] = disp_loop
    new_w = wpos2 + disp
    ring_max_move = float(np.linalg.norm(disp_loop, axis=1).max())

    # ---- UVs ----------------------------------------------------------------
    # Each PG2 point takes the donor UV at its closest donor skin point. A PG2
    # triangle whose corners land on both sides of a donor UV seam (their UVs
    # jump) keeps the side most of its corners chose: the odd corner is
    # projected again onto donor triangles near that side in UV, and gets its
    # own vertex copy there.
    s_, t_ = fit_scale_translation(face_region(P2, skin2), Surface(D_pos, d_skin))
    aligned = (s_ * new_w + t_).astype(np.float32)          # welded PG2 -> donor space
    isl = uv_islands(d_skin)
    d_surf = Surface(D_pos, d_skin, D_uv)
    used_w = np.unique(wt2)
    tri_w, bary_w, _ = d_surf.closest(aligned[used_w])
    w_uv = np.zeros((len(wpos2), 2), np.float32)
    w_tri = np.zeros(len(wpos2), np.int64)
    w_uv[used_w] = d_surf.uv(tri_w, bary_w)
    w_tri[used_w] = tri_w
    corner_uv = w_uv[wt2].copy()                               # (T, 3, 2)
    corner_tri = w_tri[wt2].copy()
    d_uv_centre = D_uv[d_skin].mean(1)
    jump = 0.04
    for t in range(len(wt2)):
        cu = corner_uv[t]
        ci = isl[corner_tri[t]]
        dmat = np.linalg.norm(cu[:, None] - cu[None], axis=2) + jump * (ci[:, None] != ci[None])
        if dmat.max() < jump:
            continue
        ref = int(np.argmin(dmat.sum(1)))
        for k in range(3):
            if dmat[ref, k] < jump:
                continue
            near = np.where((np.linalg.norm(d_uv_centre - cu[ref], axis=1) < 3 * jump)
                            & (isl == ci[ref]))[0]
            local = Surface(D_pos, d_skin[near], D_uv)
            tri, bary, _ = local.closest(aligned[wt2[t, k]][None])
            corner_uv[t, k] = local.uv(tri, bary)[0]
            corner_tri[t, k] = near[tri[0]]

    key_of: dict[tuple, int] = {}
    src_vert, uv_list, isl_list = [], [], []
    out_tris = np.zeros_like(skin2)
    q = np.round(corner_uv / 1e-5).astype(np.int64)
    for t in range(len(skin2)):
        for k in range(3):
            key = (int(skin2[t, k]), int(q[t, k, 0]), int(q[t, k, 1]))
            idx = key_of.get(key)
            if idx is None:
                idx = key_of[key] = len(src_vert)
                src_vert.append(key[0])
                uv_list.append(corner_uv[t, k])
                isl_list.append(isl[corner_tri[t, k]])
            out_tris[t, k] = idx
    src_vert = np.array(src_vert, np.int64)
    uv_out = np.array(uv_list, np.float32)
    src_isl = np.array(isl_list, np.int64)
    n_out = len(src_vert)
    pos_out = new_w[wid2[src_vert]].astype(np.float32)
    seam_splits = int(n_out - len(np.unique(np.stack([src_vert], 1), axis=0)))
    tri_n, bary_n, _ = d_surf.closest(aligned[wid2[src_vert]])
    near_d = d_surf.tris[tri_n][np.arange(n_out), np.argmax(bary_n, 1)]

    u2, c2 = np.unique(_edges(wt2), axis=0, return_counts=True)
    holes = np.setdiff1d(np.unique(u2[c2 == 1]), loop2)     # eye / mouth openings
    uv_out = _fit_uvs(uv_out, out_tris, wid2[src_vert], new_w[wid2[src_vert]], holes,
                      src_isl, {k: d_skin[isl == k] for k in np.unique(isl)}, D_uv)

    # Normals: PG2's own. Weights: the nearest donor skin vertex's.
    nrm_out = N2[src_vert].copy()
    bones_out = D_bones[near_d].copy()
    w_out = D_w[near_d].copy()
    # Ring vertices that stand for donor ring vertices: the donor's own data.
    skin_verts = np.unique(d_skin)
    ring_exact = True
    loop_pos = {int(v): i for i, v in enumerate(loop2)}
    for oi in range(n_out):
        li = loop_pos.get(int(wid2[src_vert[oi]]))
        if li is None:
            continue
        if li in exact:
            cand = skin_verts[dwid[skin_verts] == exact[li]]
            if not len(cand):
                ring_exact = False
                continue
            best = cand[np.argmin(np.linalg.norm(D_uv[cand] - uv_out[oi], axis=1))]
            pos_out[oi] = D_pos[best]
            nrm_out[oi] = D_nrm[best]
            bones_out[oi] = D_bones[best]
            w_out[oi] = D_w[best]
            uv_out[oi] = D_uv[best]
        else:
            # Extra ring vertices sit on a ring edge: blend its ends' normals.
            dd = np.linalg.norm(dwpos[ring] - pos_out[oi], axis=1)
            nv = np.zeros(3)
            for wv in ring[np.argsort(dd)[:2]]:
                nv += D_nrm[skin_verts[dwid[skin_verts] == wv][0]]
            nrm_out[oi] = nv
    norm = np.linalg.norm(nrm_out, axis=1, keepdims=True)
    # (donor normals, already unit to packing precision, stay bit-exact)
    nrm_out = np.where(np.abs(norm - 1) < 0.02, nrm_out, nrm_out / np.maximum(norm, 1e-8))
    tan_out, sign_out = vertex_tangents(pos_out, nrm_out, uv_out, out_tris)

    def wind(uv, tris):
        a, b, cc = uv[tris[:, 0]], uv[tris[:, 1]], uv[tris[:, 2]]
        return ((b[:, 0] - a[:, 0]) * (cc[:, 1] - a[:, 1])
                - (cc[:, 0] - a[:, 0]) * (b[:, 1] - a[:, 1]))
    ref = np.sign(np.median(np.sign(wind(D_uv, d_skin))))
    flipped = float((np.sign(wind(uv_out, out_tris)) != ref).mean())

    # ---- shells: the donor's eyes / teeth / tongue into PG2's places -------
    pg2_shells = []
    for sh in shells(P2, T2):
        if len(sh) >= 0.4 * len(s2):
            continue
        pts = P2[np.unique(T2[sh])].astype(np.float64)
        pg2_shells.append((len(sh), (pts.min(0) + pts.max(0)) / 2, pts.max(0) - pts.min(0)))
    used: set[int] = set()
    matched = 0
    sections = []
    for si, (ds, st) in enumerate(zip(donor_sections, sec_tris)):
        rest = st[~in_skin[si]]
        moved_to: dict[int, np.ndarray] = {}
        for sh in (shells(D_pos, rest) if len(rest) else []):
            vv = np.unique(rest[sh])
            p = D_pos[vv].astype(np.float64)
            centre = (p.min(0) + p.max(0)) / 2
            opts = [i for i, (n, cc, _) in enumerate(pg2_shells)
                    if n == len(sh) and i not in used and np.linalg.norm(cc - centre) < 8.0]
            if not opts:
                continue
            i = min(opts, key=lambda o: np.linalg.norm(pg2_shells[o][1] - centre))
            used.add(i)
            _, c2, ext2 = pg2_shells[i]
            ext1 = np.maximum(p.max(0) - p.min(0), 1e-3)
            ratio = np.clip(ext2 / ext1, 0.7, 1.4)
            if np.ptp(ext1) < 0.1 * ext1.max():          # round (an eyeball): uniform
                ratio = np.full(3, ratio.mean())
            for v, q in zip(vv, c2 + (p - centre) * ratio):
                moved_to[int(v)] = q
            matched += 1
        if si == skin_sec:
            keep = np.unique(rest) if len(rest) else np.zeros(0, np.int64)
        else:
            keep = np.arange(ds.base_vertex, ds.base_vertex + ds.num_vertices)
        remap = np.full(len(D_pos), -1, np.int64)
        remap[keep] = np.arange(len(keep))
        sp = D_pos[keep].copy()
        for v, q in moved_to.items():
            if remap[v] >= 0:
                sp[remap[v]] = q
        local = remap[rest].reshape(-1, 3)
        parts = [(local, sp, D_nrm[keep], D_tan[keep], D_sign[keep], D_uv[keep],
                  D_bones[keep], D_w[keep])]
        if si == skin_sec:
            parts.append((out_tris + len(keep), pos_out, nrm_out, tan_out, sign_out,
                          uv_out, bones_out, w_out))
        cols = list(zip(*parts))
        sections.append(NewSection(
            ds.material_index, np.concatenate(cols[0]).astype(np.int64),
            np.concatenate(cols[1]).astype(np.float32),
            np.concatenate(cols[2]).astype(np.float32),
            np.concatenate(cols[3]).astype(np.float32),
            np.concatenate(cols[4]).astype(np.int8),
            np.concatenate(cols[5]).astype(np.float32),
            np.concatenate(cols[6]).astype(np.int64),
            np.concatenate(cols[7]).astype(np.uint8)))

    _, _, err = Surface(P2, skin2).closest(pos_out)
    _, _, mv = Surface(D_pos, d_skin).closest(pos_out)
    return TransplantResult(sections, skin_sec, pos_out, out_tris, uv_out,
                            UV2[src_vert], d_skin, ring_exact, ring_max_move, matched,
                            flipped, seam_splits, float(err.mean()),
                            float(np.percentile(err, 95)), float(mv.mean()))


def _bilinear(image: np.ndarray, uvs: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    if image.ndim == 2:
        image = image[..., None]
    x = np.mod(uvs[..., 0], 1.0) * w - 0.5
    y = np.mod(uvs[..., 1], 1.0) * h - 0.5
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[..., None], (y - y0)[..., None]

    def at(yy, xx):
        return image[np.mod(yy, h), np.mod(xx, w)]
    return (at(y0, x0) * (1 - fx) * (1 - fy) + at(y0, x0 + 1) * fx * (1 - fy)
            + at(y0 + 1, x0) * (1 - fx) * fy + at(y0 + 1, x0 + 1) * fx * fy)


def bake_transplant(face: PG2Face, port: TransplantResult, donor_uvs,
                    donor_d: Image.Image | None, donor_n: Image.Image | None,
                    donor_mars: Image.Image | None, port_normals: bool = True
                    ) -> PortedTextures:
    """Paint the donor sheet's head islands from PG2's maps through the new UVs.

    Each texel the new skin covers (in donor-sheet UV space) takes the PG2 UV
    of the same surface point, so the PG2 face lands exactly on the PG2
    geometry. Normal-map texels are rotated from PG2's tangent frame into the
    new one. Leftover texels of the donor's head islands are filled by
    dilation; texels outside them (body, teeth) are only recoloured by the
    skin-tone ratio, as `port_textures` does.
    """
    first = donor_d or donor_n or donor_mars
    if first is None:
        return PortedTextures()
    size = first.width
    tris = np.asarray(port.skin_tris, np.int64)
    fid = np.repeat(np.arange(len(tris), dtype=np.float32)[:, None, None], 3, 1)
    vals = np.concatenate([port.skin_pg2_uvs[tris], fid], axis=2).astype(np.float32)
    img, covered = _raster(port.skin_uvs[tris] * size, vals, size, size)
    pg2uv = img[..., :2]
    face_id = np.clip(np.rint(img[..., 2]).astype(np.int64), 0, len(tris) - 1)
    d_uv = np.asarray(donor_uvs, np.float32)
    head_mask = _raster(d_uv[port.donor_skin_tris] * size,
                        np.zeros((len(port.donor_skin_tris), 3, 1), np.float32),
                        size, size)[1]
    allowed = head_mask | covered
    out = PortedTextures(coverage=float(covered.mean()))

    def fit(im, mode):
        if im is None:
            return None
        im = im.convert(mode)
        return im.resize((size, size), Image.LANCZOS) if im.size != (size, size) else im

    def put(base: np.ndarray, new: np.ndarray) -> np.ndarray:
        grown, mask = _dilate(new, covered, steps=8)
        mask &= allowed
        base = base.copy()
        base[mask] = grown[mask]
        return base

    d = fit(donor_d, "RGBA")
    if d is not None:
        old = srgb_to_linear(np.asarray(d, np.float32)[..., :3] / 255.0)
        new_face = _bilinear(face.albedo_linear(), pg2uv)
        old_skin = np.median(old[head_mask], axis=0) if head_mask.any() \
            else old.reshape(-1, 3).mean(0)
        ratio = face.skin_linear() / np.maximum(old_skin, 1e-4)
        result = put(old * ratio, new_face)
        rgb = (linear_to_srgb(np.clip(result, 0, 1)) * 255 + 0.5).astype(np.uint8)
        out.diffuse = Image.fromarray(
            np.concatenate([rgb, np.asarray(d, np.uint8)[..., 3:4]], -1), "RGBA")

    n = fit(donor_n, "RGBA")
    if n is not None and port_normals and face.normal is not None:
        arr = np.asarray(n, np.float32) / 255.0
        xy = _bilinear(face.normal, pg2uv) * 2 - 1
        z = np.sqrt(np.clip(1 - (xy ** 2).sum(-1, keepdims=True), 0, 1))
        t1, b1, n1, _, _ = _face_frames(port.skin_positions, port.skin_uvs, tris)
        t2, b2, _n2, _, _ = _face_frames(port.skin_positions, port.skin_pg2_uvs, tris)
        f = face_id
        world = xy[..., 0:1] * t2[f] + xy[..., 1:2] * b2[f] + z * n1[f]
        new_n = np.stack([(world * t1[f]).sum(-1), (world * b1[f]).sum(-1)], -1)
        arr[..., :2] = put(arr[..., :2], (new_n * 0.5 + 0.5).astype(np.float32))
        out.normal = Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA")

    m = fit(donor_mars, "RGBA")
    if m is not None:
        arr = np.asarray(m, np.float32) / 255.0
        # PG2's AO is already in the colour map; writing it to the _Mars AO
        # channel as well darkened eye sockets and creases twice. A flat value
        # at the donor's own head mean keeps the donor's overall response.
        level = float(arr[..., 1][head_mask].mean()) if head_mask.any() else 0.8
        arr[..., 1:2] = put(arr[..., 1:2], np.full((size, size, 1), level, np.float32))
        out.mars = Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA")
    return out
