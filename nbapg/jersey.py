"""A jersey of a player's own: new name and number, and a material to wear it.

**How a PG1 jersey works.** A kit is one `MaterialInstanceConstant` per side
(home, away) whose parent is `Standard_Char`, overriding three texture
parameters: base colour (`_D`), normal (`_N`) and `MARS` mask. The name and
number are painted into all three textures - the base colour carries them in
colour, the normal map embosses them, the MARS mask changes their sheen - so
the only way to show another number is another set of textures. Nothing in the
player blueprint or the outfit mesh parameterises the number; the outfit mesh
has one cloth slot, overridden at runtime with the blueprint's cloth material.

Team-mates on the same era kit share one texture template: their sheets are
identical pixel for pixel except for the name arc and the two numbers. That is
what this module leans on. The per-pixel median of several team-mates is the
bare template; the difference between one kit and that template is exactly its
lettering, already split into the name and the front and back numbers; and a
team-mate's glyph can be lifted from his sheet and laid onto another at the
same place, in the same font, outline and colour as the original.

**The material.** A cooked material instance with static switches embeds a
1.1 MB compiled shader map, and cloning such a package (`appearance.
clone_material`) is what crashed the game for the Kobe Bryant away kit. A
material instance does not need its own shader map, though: one *without*
`bHasStaticPermutationResource` renders with its parent's, and its parent may
be another material instance. `child_material` therefore builds a tiny instance
(a few KB, the shape of the shipped `087_Isaiah_Thomas_Cloth_Green_D_Eye_Mat`)
whose parent is the donor's own jersey material and which overrides only the
textures. It shares every shader with the donor's kit and carries none itself.
The game accepts it, in the menu and in a match (checked 2026-11-12).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import appearance, roster, upackage

# How an added player can be given a kit of his own, best guess first.
ROUTES = {
    "child": "a small material instance of his own whose parent is the donor's "
             "jersey material; overrides only the textures (no shader map is "
             "copied). Works in game.",
    "commentator": "repaint the courtside commentator's (EJ Johnson NPC) jersey "
                   "textures and wear his shipped material: no new material at "
                   "all, so it loads like any texture mod; one kit for home and "
                   "away, and the NPC (if ever on screen) wears it too.",
}

COMMENTATOR_MATERIAL = ("NBAPlaygrounds/Content/Characters/Models/Npc/Comentators/"
                        "Ej-Johnson/EJ_Johnson_Cloth_Mat.uasset")

# Numbers known to be printed on shipped kits, by player name. Glyphs are only
# borrowed from kits whose number is known; any other digit is drawn.
KNOWN_NUMBERS = {
    "Scottie Pippen": "33",
    "Bill Cartwright": "24",
    "Dennis Rodman": "91",       # his Chicago entry
}

# A property tag before its value: name, type, size, array index - plus, for a
# bool, the value byte and the has-guid byte.
BOOL_TAG_SIZE = 8 + 8 + 4 + 4 + 1 + 1


class JerseyError(ValueError):
    pass


# --------------------------------------------------------------------------
# the material: a child instance of the donor's
# --------------------------------------------------------------------------

def _end_of_properties(blob: bytes, names: list[str], props) -> int:
    """Offset just past the "None" terminator and the object's guid flag."""
    last = props[-1]
    end = last.value_at + last.size
    index = struct.unpack_from("<i", blob, end)[0]
    if not (0 <= index < len(names) and names[index] == "None"):
        raise JerseyError("the material's property list does not end where expected")
    if struct.unpack_from("<i", blob, end + 8)[0] != 0:
        raise JerseyError("the material carries an object guid; not supported")
    return end + 12


def child_material(parent_data: bytes, parent_asset: str, dst_asset: str,
                   texture_map: dict[str, str]) -> bytes:
    """A material instance at `dst_asset` whose parent is `parent_asset`.

    Built from the parent's own package: the name is moved to `dst_asset`, the
    static-permutation flag and everything serialised after the tagged
    properties (the static parameters and the inline shader maps) are dropped,
    the `Parent` import is repointed from the base material to the parent
    instance itself, and the texture imports are repointed through
    `texture_map` exactly as `appearance.clone_material` does. The scalar and
    vector overrides are kept; they equal the parent's.
    """
    package = upackage.read_package(parent_data)
    if len(package.exports) != 1:
        raise JerseyError(f"{parent_asset} is not a single-export asset")
    names = package.name_list()
    blob = package.export_blobs[0]
    props = roster.walk_properties(blob, names, 0)
    if not props:
        raise JerseyError(f"{parent_asset}'s properties could not be read")
    by_name = {p.name: p for p in props}
    parent_prop = by_name.get("Parent")
    if parent_prop is None or parent_prop.type != "ObjectProperty":
        raise JerseyError(f"{parent_asset} names no parent material")
    end = _end_of_properties(blob, names, props)

    # Properties to leave out, as byte ranges (tag and value) of the blob:
    # - the static-permutation flag: the shipped small instances omit it, and
    #   without it the instance renders with its parent's shader map;
    # - base-property overrides, which only take effect through a static
    #   permutation of one's own; the parent applies them anyway.
    dropped = []
    for key in ("bHasStaticPermutationResource", "BasePropertyOverrides"):
        prop = by_name.get(key)
        if prop is None:
            continue
        i = props.index(prop)
        tag_start = props[i - 1].value_at + props[i - 1].size if i else 0
        if key == "bHasStaticPermutationResource" and prop.value_at - tag_start != BOOL_TAG_SIZE:
            raise JerseyError("unexpected bool tag layout")
        dropped.append((tag_start, prop.value_at + prop.size))
    new_blob = bytearray()
    cursor = 0
    for start, stop in sorted(dropped):
        new_blob += blob[cursor:start]
        cursor = stop
    new_blob += blob[cursor:end]

    parent_ref = struct.unpack_from("<i", blob, parent_prop.value_at)[0]
    parent_import = package.import_at(parent_ref)
    parent_outer = package.import_at(parent_import.outer_index) if parent_import else None
    if parent_outer is None:
        raise JerseyError(f"{parent_asset}'s parent is not an imported object")
    shared = [i for i in package.imports
              if i is not parent_import and i.outer_index == parent_import.outer_index]
    if shared:
        raise JerseyError("the parent material's package is shared by other imports")

    package.set_export_blob(0, bytes(new_blob))
    parent_number = appearance.export_number(
        package, parent_asset.rsplit("/", 1)[-1].removesuffix(".uasset"))
    appearance._rename_self(package, parent_asset, dst_asset)

    parent_package = appearance.soft_path(parent_asset).split(".", 1)[0]
    parent_stem = parent_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    parent_import.class_name = package.fname("MaterialInstanceConstant")
    tail = len(f"_{parent_number - 1}") if parent_number else 0
    parent_import.object_name = (
        package.add_name(parent_stem[:len(parent_stem) - tail]), parent_number)
    parent_outer.object_name = (
        package.add_name(parent_package[:len(parent_package) - tail]), parent_number)

    renames: dict[str, str] = {}
    for src, dst in texture_map.items():
        renames[appearance.soft_path(src).split(".", 1)[0]] = \
            appearance.soft_path(dst).split(".", 1)[0]
        renames[src.rsplit("/", 1)[-1].removesuffix(".uasset")] = \
            dst.rsplit("/", 1)[-1].removesuffix(".uasset")
    for entry in package.names:
        replacement = renames.get(entry.text)
        if replacement is not None and entry.text not in (
                parent_package[:len(parent_package) - tail], parent_stem[:len(parent_stem) - tail]):
            entry.text, entry.raw = replacement, None
    package._name_index.clear()
    return package.to_bytes()


def repoint_import(data: bytes, src_asset: str, dst_asset: str) -> bytes:
    """A package whose import of `src_asset` now names `dst_asset` instead.

    The import is two name-table entries - the package path and the object
    inside it - and both are rewritten in place, so every reference to the old
    object (a mesh's material slot, say) follows. A slot name that shares the
    object's name entry is renamed with it, which is cosmetic.
    """
    package = upackage.read_package(data)
    src_package = appearance.soft_path(src_asset).split(".", 1)[0]
    dst_package = appearance.soft_path(dst_asset).split(".", 1)[0]
    src_stem = src_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    dst_stem = dst_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    renames = {src_package: dst_package, src_stem: dst_stem}
    seen = set()
    for entry in package.names:
        replacement = renames.get(entry.text)
        if replacement is not None:
            entry.text, entry.raw = replacement, None
            seen.add(replacement)
    if seen != set(renames.values()):
        raise JerseyError(f"the package does not import {src_stem}")
    package._name_index.clear()
    return package.to_bytes()


def describe_material(data: bytes) -> dict:
    """What a material instance package holds, for checks and tests."""
    package = upackage.read_package(data)
    names = package.name_list()
    blob = package.export_blobs[0]
    props = roster.walk_properties(blob, names, 0) or []
    out = {"size": len(data), "properties": [p.name for p in props],
           "static_permutation": False, "parent": "", "parent_class": "",
           "textures": []}
    for p in props:
        if p.name == "bHasStaticPermutationResource":
            out["static_permutation"] = True
        if p.name == "Parent" and p.type == "ObjectProperty":
            ref = struct.unpack_from("<i", blob, p.value_at)[0]
            imp = package.import_at(ref)
            outer = package.import_at(imp.outer_index) if imp else None
            out["parent"] = package.name_text(outer.object_name[0]) if outer else ""
            out["parent_class"] = package.name_text(imp.class_name[0]) if imp else ""
    for imp in package.imports:
        if package.name_text(imp.class_name[0]) == "Texture2D":
            outer = package.import_at(imp.outer_index)
            out["textures"].append(package.name_text(outer.object_name[0]) if outer else "")
    if props:
        out["tail"] = len(blob) - _end_of_properties(blob, names, props)
    return out


# --------------------------------------------------------------------------
# the art: lettering on a shared template
# --------------------------------------------------------------------------

ROLES = ("D", "N", "M")      # base colour, normal, MARS


@dataclass
class KitArt:
    """One side of one kit: the three maps, as float arrays of equal size."""

    maps: dict[str, np.ndarray]
    name: str = ""          # whose kit, e.g. "PIPPEN"
    number: str = ""        # if known, e.g. "33"
    arc_angles: dict = field(default_factory=dict)   # name glyph -> tangent, degrees
    bare: "KitArt | None" = None                     # its own template, once known
    lines: dict | None = None                        # its layout, once known

    @classmethod
    def from_images(cls, images: dict[str, Image.Image], name: str = "",
                    number: str = "") -> "KitArt":
        maps = {}
        size = images["D"].size
        for role, image in images.items():
            if image.size != size:
                image = image.resize(size, Image.LANCZOS)
            maps[role] = np.asarray(image.convert("RGBA"), dtype=np.float32)
        return cls(maps, name.upper(), number)

    def images(self) -> dict[str, Image.Image]:
        return {role: Image.fromarray(np.clip(a, 0, 255).round().astype(np.uint8), "RGBA")
                for role, a in self.maps.items()}

    def copy(self) -> "KitArt":
        return KitArt({k: v.copy() for k, v in self.maps.items()}, self.name, self.number,
                      dict(self.arc_angles), self.bare, self.lines)


def template(kits: list[KitArt]) -> KitArt:
    """The bare template under several same-era kits.

    Outside the lettering every kit agrees, and their median is the fabric.
    Inside it the median fails - most numbers cover the middle of the number
    box - so each lettering area is filled instead from whichever kit is
    closest there to the plain fabric colour around that area, and where every
    kit has ink, from the fabric just below it.
    """
    if len(kits) < 3:
        raise JerseyError("at least three kits on the same template are needed")
    stacks = {role: np.stack([k.maps[role] for k in kits if role in k.maps])
              for role in ROLES}
    stacks = {r: s for r, s in stacks.items() if len(s) == len(kits)}
    maps = {r: np.median(s, axis=0).astype(np.float32) for r, s in stacks.items()}
    colour = stacks["D"][..., :3]
    spread = (colour.max(0) - colour.min(0)).sum(-1)
    zone = _dilate(spread > 60, 3)
    for x0, y0, x1, y1, area in components(zone, min_pixels=20):
        ring = _dilate(area, 8) & ~zone
        if not ring.any():
            continue
        fabric = np.median(maps["D"][ring][:, :3], axis=0)
        distance = np.abs(colour[:, area] - fabric).sum(-1)       # kits x pixels
        best = distance.argmin(0)
        hole = distance.min(0) > 60
        ys, xs = np.nonzero(area)
        for role, stack in stacks.items():
            maps[role][ys, xs] = stack[best, ys, xs]
        if hole.any():
            # Plain fabric from straight below the area keeps the weave.
            dy = (y1 - y0) + 4
            hy, hx = ys[hole], xs[hole]
            sy = np.clip(hy + dy, 0, colour.shape[1] - 1)
            for role in maps:
                maps[role][hy, hx] = maps[role][sy, hx]
    return KitArt(maps)


def _diff_blobs(a: KitArt, b: KitArt) -> list:
    diff = np.abs(a.maps["D"][..., :3] - b.maps["D"][..., :3]).sum(-1) > 60
    return components(_dilate(diff, 6), min_pixels=200)


def mates(kit: KitArt, others: list[KitArt], margin: int = 25) -> list[KitArt]:
    """The kits printed on exactly the same template as `kit`.

    Kits of one team come in eras that differ in small ways - the NBA logo
    moved from the chest to the back of the neck, the wordmark was redrawn -
    and mixing eras would paint those differences into the bare template. Two
    kits are mates when every place they differ lies inside the lettering
    area, which is read off the two kits closest to this one.
    """
    others = [o for o in others if o is not kit]
    if not others:
        return []
    ranked = sorted(others, key=lambda o: float(
        (np.abs(kit.maps["D"][..., :3] - o.maps["D"][..., :3]).sum(-1) > 60).mean()))
    boxes = []
    for near in ranked[:2]:
        boxes += [b[:4] for b in _diff_blobs(kit, near)]
    zones = []
    for x0, y0, x1, y1 in boxes:
        zones.append((x0 - margin, y0 - margin, x1 + margin, y1 + margin))

    def inside(box) -> bool:
        x0, y0, x1, y1 = box
        return any(x0 >= zx0 and y0 >= zy0 and x1 <= zx1 and y1 <= zy1
                   for zx0, zy0, zx1, zy1 in zones)

    return [o for o in others if all(inside(b[:4]) for b in _diff_blobs(kit, o))]


def _box_any(mask: np.ndarray, radius: int, axis: int) -> np.ndarray:
    counts = np.cumsum(mask, axis=axis, dtype=np.int32)
    pad = [(0, 0), (0, 0)]
    pad[axis] = (radius + 1, radius)
    counts = np.pad(counts, pad, mode="edge")
    if axis == 0:
        counts[:radius + 1] = 0
        return (counts[2 * radius + 1:] - counts[:-2 * radius - 1]) > 0
    counts[:, :radius + 1] = 0
    return (counts[:, 2 * radius + 1:] - counts[:, :-2 * radius - 1]) > 0


def _dilate(mask: np.ndarray, radius: int) -> np.ndarray:
    """Square dilation by `radius` pixels, in linear time."""
    if radius <= 0:
        return mask
    return _box_any(_box_any(mask.astype(bool), radius, 0), radius, 1)


def _soften(mask: np.ndarray, radius: float = 1.0) -> np.ndarray:
    image = Image.fromarray((mask * 255).astype(np.uint8)).filter(
        ImageFilter.GaussianBlur(radius))
    return np.asarray(image, dtype=np.float32) / 255.0


def lettering(kit: KitArt, bare: KitArt, threshold: float = 45.0) -> np.ndarray:
    """Where a kit's sheet departs from the bare template: its name and numbers."""
    diff = np.abs(kit.maps["D"][..., :3] - bare.maps["D"][..., :3]).sum(-1)
    return diff > threshold


def components(mask: np.ndarray, min_pixels: int = 80) -> list[tuple[int, int, int, int, np.ndarray]]:
    """Connected regions of a mask, as (x0, y0, x1, y1, region mask), left to right.

    Labelled run by run (4-connected), so a 1024-square sheet takes well under
    a second in plain numpy.
    """
    h, w = mask.shape
    padded = np.zeros((h, w + 2), dtype=np.int8)
    padded[:, 1:-1] = mask
    edges = np.diff(padded, axis=1)
    run_rows, run_starts = np.nonzero(edges == 1)
    _, run_ends = np.nonzero(edges == -1)          # same order: row-major
    n = len(run_rows)
    if n == 0:
        return []
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    row_first = np.searchsorted(run_rows, np.arange(h + 1))
    for y in range(1, h):
        a0, a1 = row_first[y - 1], row_first[y]
        b0, b1 = row_first[y], row_first[y + 1]
        i, j = a0, b0
        while i < a1 and j < b1:
            if run_starts[i] < run_ends[j] and run_starts[j] < run_ends[i]:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[max(ri, rj)] = min(ri, rj)
            if run_ends[i] < run_ends[j]:
                i += 1
            else:
                j += 1
    roots = np.array([find(i) for i in range(n)])
    lengths = run_ends - run_starts
    totals = np.bincount(roots, weights=lengths, minlength=n)
    order = np.argsort(roots, kind="stable")
    bounds = np.searchsorted(roots[order], np.arange(n + 1))
    out = []
    for root in np.nonzero(totals >= min_pixels)[0]:
        sel = order[bounds[root]:bounds[root + 1]]
        region = np.zeros((h, w), dtype=bool)
        for k in sel.tolist():
            region[run_rows[k], run_starts[k]:run_ends[k]] = True
        x0, x1 = int(run_starts[sel].min()), int(run_ends[sel].max())
        y0, y1 = int(run_rows[sel].min()), int(run_rows[sel].max()) + 1
        out.append((x0, y0, x1, y1, region))
    out.sort(key=lambda c: (c[0], c[1]))
    return out


@dataclass
class Group:
    """A line of glyphs: a number or the name arc."""

    glyphs: list = field(default_factory=list)      # components, left to right

    @property
    def box(self) -> tuple[int, int, int, int]:
        return (min(g[0] for g in self.glyphs), min(g[1] for g in self.glyphs),
                max(g[2] for g in self.glyphs), max(g[3] for g in self.glyphs))

    @property
    def height(self) -> float:
        return float(np.median([g[3] - g[1] for g in self.glyphs]))

    @property
    def mask(self) -> np.ndarray:
        out = self.glyphs[0][4].copy()
        for g in self.glyphs[1:]:
            out |= g[4]
        return out


def _fill_core(mask: np.ndarray, colour: np.ndarray) -> np.ndarray:
    """The fill of the lettering (not its outline): the larger of two colours.

    Lettering is a fill colour inside one or two outline colours; split the
    masked pixels into two colour clusters and keep the one covering more.
    Neighbouring glyphs share outline pixels but never fill pixels.
    """
    pixels = colour[mask][:, :3]
    if len(pixels) < 10:
        return mask
    centres = np.stack([pixels.min(0), pixels.max(0)]).astype(np.float32)
    for _ in range(8):
        d = ((pixels[:, None, :] - centres[None]) ** 2).sum(-1)
        label = d.argmin(1)
        for k in range(2):
            if (label == k).any():
                centres[k] = pixels[label == k].mean(0)
    fill = int(np.bincount(label, minlength=2).argmax())
    core = np.zeros_like(mask)
    core[mask] = label == fill
    return core


def glyph_components(mask: np.ndarray, erode: int = 2,
                     colour: np.ndarray | None = None) -> list:
    """Glyphs of a lettering mask, kept apart where their outlines touch.

    Neighbouring letters on a name arc often share outline pixels, so plain
    connected regions run two letters together. The cores (the mask eroded
    past the outline) never touch; each core is grown back over the mask,
    one pixel at a time, claiming only pixels no other glyph has yet.
    """
    if colour is not None:
        core = _fill_core(mask, colour) & ~_dilate(~mask, 1)
    else:
        core = ~_dilate(~mask, erode)
    seeds = components(core, min_pixels=25)
    if not seeds:
        return []
    owner = np.full(mask.shape, -1, dtype=np.int32)
    for i, seed in enumerate(seeds):
        owner[seed[4]] = i
    # Grow every core at once, a pixel per pass, until the whole mask is owned.
    for _ in range(64):
        free = mask & (owner < 0)
        if not free.any():
            break
        grown = owner.copy()
        for axis, step in ((0, 1), (0, -1), (1, 1), (1, -1)):
            neighbour = np.roll(owner, step, axis=axis)
            take = free & (grown < 0) & (neighbour >= 0)
            grown[take] = neighbour[take]
        if (grown == owner).all():
            break
        owner = grown
    out = []
    for i in range(len(seeds)):
        region = owner == i
        ys, xs = np.nonzero(region)
        if len(xs) < 80:
            continue
        out.append((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1, region))
    out.sort(key=lambda c: (c[0], c[1]))
    return out


def groups(mask: np.ndarray, colour: np.ndarray | None = None) -> list[Group]:
    """Split lettering into lines: glyphs of similar height that sit side by side."""
    found: list[Group] = []
    for glyph in glyph_components(mask, colour=colour):
        x0, y0, x1, y1, _ = glyph
        h = y1 - y0
        for group in found:
            gx0, gy0, gx1, gy1 = group.box
            overlap = min(y1, gy1) - max(y0, gy0)
            gap = x0 - gx1
            if (overlap > 0.5 * min(h, gy1 - gy0) and gap < 0.8 * max(h, group.height)
                    and 0.6 < h / group.height < 1.6):
                group.glyphs.append(glyph)
                break
        else:
            found.append(Group([glyph]))
    return found


def layout(kit: KitArt, bare: KitArt) -> dict:
    """A kit's lettering as {"name": Group | None, "numbers": [front, back]}.

    The name is the line whose glyph count matches the kit's name, or failing
    that the line with the smallest glyphs; the numbers are the remaining two
    lines with the most ink, ordered front (the one further left on the sheet)
    then back.
    """
    lines = [g for g in groups(lettering(kit, bare), kit.maps["D"]) if len(g.glyphs) <= 20]
    if not lines:
        raise JerseyError("no lettering found on the kit")
    name = None
    rest = sorted(lines, key=lambda g: -int(g.mask.sum()))
    numbers_guess = rest[:2]
    letters = len(kit.name.replace(" ", ""))
    if letters:
        candidates = [g for g in lines if g not in numbers_guess
                      and letters / 2 <= len(g.glyphs) <= letters]
        if not candidates:
            candidates = [g for g in lines if len(g.glyphs) == letters]
        if candidates:
            name = min(candidates, key=lambda g: (letters - len(g.glyphs), g.height))
            _split_to(name, letters)
    rest = [g for g in lines if g is not name]
    rest.sort(key=lambda g: -int(g.mask.sum()))
    numbers = sorted(rest[:2], key=lambda g: g.box[0])
    if name is None and len(rest) > 2:
        name = min(rest[2:], key=lambda g: g.height)
    return {"name": name, "numbers": numbers}


def _split_to(group: Group, count: int) -> None:
    """Cut touching glyphs apart at their thinnest column until there are `count`."""
    while len(group.glyphs) < count:
        widest = max(group.glyphs, key=lambda g: (g[2] - g[0]) / max(1, g[3] - g[1]))
        x0, y0, x1, y1, mask = widest
        ink = mask[y0:y1, x0:x1].sum(0).astype(float)
        lo, hi = int(len(ink) * 0.25), int(len(ink) * 0.75)
        if hi <= lo:
            return
        cut = x0 + lo + int(np.argmin(ink[lo:hi]))
        left, right = mask.copy(), mask.copy()
        left[:, cut:] = False
        right[:, :cut] = False
        pieces = []
        for part in (left, right):
            ys, xs = np.nonzero(part)
            if len(xs) == 0:
                return
            pieces.append((int(xs.min()), int(ys.min()), int(xs.max()) + 1,
                           int(ys.max()) + 1, part))
        i = group.glyphs.index(widest)
        group.glyphs[i:i + 1] = pieces


def _paste(dst: KitArt, src: KitArt, mask: np.ndarray, offset=(0, 0),
           roles=ROLES) -> None:
    """Copy `src` into `dst` through a soft `mask`, shifted by (dx, dy)."""
    dx, dy = offset
    alpha = _soften(mask, 0.8)
    if dx or dy:
        alpha = np.roll(np.roll(alpha, dy, 0), dx, 1)
    for role in roles:
        if role not in dst.maps or role not in src.maps:
            continue
        s = src.maps[role]
        if dx or dy:
            s = np.roll(np.roll(s, dy, 0), dx, 1)
        a = alpha[..., None]
        dst.maps[role] = dst.maps[role] * (1 - a) + s * a


def erase(kit: KitArt, bare: KitArt, mask: np.ndarray) -> None:
    """Paint the bare template over `mask` and its anti-aliased rim."""
    _paste(kit, bare, _dilate(mask, 2))


def _cell_slots(group: Group, digits: int) -> list[tuple[int, int]]:
    """Where each digit of a `digits`-long number sits, as (x0, x1)."""
    x0, _, x1, _ = group.box
    if len(group.glyphs) == digits:
        return [(g[0], g[2]) for g in group.glyphs]
    width = (x1 - x0) / max(len(group.glyphs), 1)
    centre = (x0 + x1) / 2
    start = centre - width * digits / 2
    return [(int(start + i * width), int(start + (i + 1) * width)) for i in range(digits)]


def digit_glyphs(kits: list[KitArt]) -> dict:
    """Every digit glyph whose value is known, keyed by (digit, count, position, side).

    `count` is how many digits the number has, `position` the digit's index in
    it and `side` 0 for the front number, 1 for the back. A glyph lifted from
    the same count and position sits exactly where the new one should.
    """
    library: dict = {}
    for kit in kits:
        if not kit.number or not kit.lines:
            continue
        numbers = kit.lines["numbers"]
        for side, group in enumerate(numbers):
            if len(group.glyphs) != len(kit.number):
                continue
            for position, (digit, glyph) in enumerate(zip(kit.number, group.glyphs)):
                library.setdefault((digit, len(kit.number), position, side), (kit, glyph))
    return library


def letter_glyphs(kits: list[KitArt]) -> dict:
    """Every name glyph, keyed by letter: (kit, glyph, index in name, name length)."""
    library: dict = {}
    for kit in kits:
        letters = kit.name.replace(" ", "")
        if not letters or not kit.lines:
            continue
        name = kit.lines["name"]
        if name is None or len(name.glyphs) != len(letters):
            continue
        heights = np.array([g[3] - g[1] for g in name.glyphs], dtype=float)
        widths = np.array([g[2] - g[0] for g in name.glyphs], dtype=float)
        typical = float(np.median(heights))
        if (((heights < 0.75 * typical) | (heights > 1.35 * typical)).any()
                or (widths < 0.35 * typical).any()):
            continue            # a mis-cut name: its labels cannot be trusted
        for i, (letter, glyph) in enumerate(zip(letters, name.glyphs)):
            library.setdefault(letter, []).append((kit, glyph, i, len(letters)))
    return library


def _glyph_patch(kit: KitArt, glyph) -> tuple[dict, np.ndarray, tuple[int, int, int, int]]:
    x0, y0, x1, y1, mask = glyph
    pad = 3
    h, w = mask.shape
    x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
    x1, y1 = min(w, x1 + pad), min(h, y1 + pad)
    region = _dilate(mask, 1)[y0:y1, x0:x1]
    return ({r: a[y0:y1, x0:x1].copy() for r, a in kit.maps.items()},
            region, (x0, y0, x1, y1))


def _place(dst: KitArt, patch: dict, region: np.ndarray, cx: float, cy: float,
           angle: float = 0.0, scale: float = 1.0) -> None:
    """Blend a glyph patch centred at (cx, cy), rotated by `angle` degrees."""
    alpha = Image.fromarray((region * 255).astype(np.uint8))
    size = alpha.size
    if scale != 1.0:
        size = (max(1, round(size[0] * scale)), max(1, round(size[1] * scale)))
    layers = {}
    for role, a in patch.items():
        img = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "RGBA")
        if scale != 1.0:
            img = img.resize(size, Image.LANCZOS)
        if angle:
            img = img.rotate(angle, Image.BICUBIC, expand=True)
        layer = np.asarray(img, dtype=np.float32).copy()
        if angle and role == "N":
            # A turned glyph's surface slopes turn with it. Red and green are
            # the slope in screen x and y (green grows downwards, as the
            # shipped maps show), so they rotate like the pixels did.
            t = np.radians(angle)
            vx, vy = layer[..., 0] - 127.5, layer[..., 1] - 127.5
            layer[..., 0] = 127.5 + vx * np.cos(t) + vy * np.sin(t)
            layer[..., 1] = 127.5 - vx * np.sin(t) + vy * np.cos(t)
        layers[role] = layer
    if scale != 1.0:
        alpha = alpha.resize(size, Image.LANCZOS)
    if angle:
        alpha = alpha.rotate(angle, Image.BICUBIC, expand=True)
    a = np.asarray(alpha.filter(ImageFilter.GaussianBlur(0.7)), dtype=np.float32) / 255.0
    ph, pw = a.shape
    x0 = int(round(cx - pw / 2))
    y0 = int(round(cy - ph / 2))
    H, W = dst.maps["D"].shape[:2]
    sx0, sy0 = max(0, -x0), max(0, -y0)
    dx0, dy0 = max(0, x0), max(0, y0)
    dx1, dy1 = min(W, x0 + pw), min(H, y0 + ph)
    if dx1 <= dx0 or dy1 <= dy0:
        return
    sl = (slice(dy0, dy1), slice(dx0, dx1))
    al = a[sy0:sy0 + dy1 - dy0, sx0:sx0 + dx1 - dx0][..., None]
    for role, layer in layers.items():
        if role not in dst.maps:
            continue
        part = layer[sy0:sy0 + dy1 - dy0, sx0:sx0 + dx1 - dx0]
        dst.maps[role][sl] = dst.maps[role][sl] * (1 - al) + part * al


def renumber(kit: KitArt, bare: KitArt, number: str, library: dict,
             font_path: str | None = None) -> list[str]:
    """Replace the kit's front and back numbers with `number`. Returns notes.

    Each digit is lifted from a team-mate's sheet where the same digit sits in
    the same place (same number length, same position, same side), so it keeps
    the kit's own font, outline and colour. A digit with no such source is
    rendered from `font_path` in the colours of the glyph it replaces.
    """
    notes = []
    number = str(number).strip()
    if not number.isdigit() or not 1 <= len(number) <= 2:
        raise JerseyError("a jersey number is one or two digits")
    numbers = (kit.lines or layout(kit, bare))["numbers"]
    # A front and a back number, each a modest box on the sheet. Anything else
    # means the lettering was misread (seen on an older 76ers template, where
    # most of the sheet was taken for the number and a giant digit painted).
    height, width = kit.maps["D"].shape[:2]
    if len(numbers) != 2 or any(
            (g.box[3] - g.box[1]) > 0.3 * height or (g.box[2] - g.box[0]) > 0.35 * width
            for g in numbers):
        raise JerseyError("the numbers on this kit could not be found reliably")
    original = kit.copy()
    for side, group in enumerate(numbers):
        slots = _cell_slots(group, len(number))
        same = (kit.number == number)
        if same:
            continue
        erase(kit, bare, group.mask)
        _, gy0, _, gy1 = group.box
        for position, digit in enumerate(number):
            source = library.get((digit, len(number), position, side))
            if source is not None:
                src_kit, glyph = source
                _paste(kit, src_kit, _dilate(glyph[4], 1))
                continue
            # The kit's own glyph at that place, if it is the same digit.
            if (len(kit.number) == len(number) and kit.number[position] == digit
                    and position < len(group.glyphs)):
                _paste(kit, original, _dilate(group.glyphs[position][4], 1))
                continue
            x0, x1 = slots[position]
            reference = group.glyphs[min(position, len(group.glyphs) - 1)]
            _render_digit(kit, original, reference, digit, (x0, gy0, x1, gy1), font_path)
            notes.append(f"digit {digit} ({'front' if side == 0 else 'back'}) "
                         "rendered from a font: no team-mate wears it there")
    kit.number = number
    return notes


def _render_digit(kit: KitArt, original: KitArt, reference, digit: str,
                  box: tuple[int, int, int, int], font_path: str | None) -> None:
    """Draw a digit in the reference glyph's fill and outline colours."""
    x0, y0, x1, y1 = box
    ref_mask = reference[4]
    core = ref_mask & ~_dilate(~ref_mask, 4)
    rim = ref_mask & ~core
    d = original.maps["D"]
    fill = np.median(d[core], axis=0) if core.any() else np.array([0, 0, 0, 255.0])
    edge = np.median(d[rim], axis=0) if rim.any() else np.array([255, 255, 255, 255.0])
    w, h = x1 - x0, y1 - y0
    try:
        font = ImageFont.truetype(font_path or "arialbd.ttf", int(h * 1.15))
    except OSError:
        font = ImageFont.load_default()
    canvas = Image.new("L", (w * 3, h * 3), 0)
    ImageDraw.Draw(canvas).text((w, h // 2), digit, fill=255, font=font)
    bbox = canvas.getbbox()
    if bbox is None:
        return
    glyph = canvas.crop(bbox).resize((max(1, int(w * 0.8)), h - 8), Image.LANCZOS)
    inner = np.zeros(d.shape[:2], dtype=np.float32)
    gx = x0 + (w - glyph.size[0]) // 2
    gy = y0 + 4
    inner[gy:gy + glyph.size[1], gx:gx + glyph.size[0]] = np.asarray(glyph, dtype=np.float32) / 255
    inner_mask = inner > 0.5
    outer = _dilate(inner_mask, 4)
    for mask, colour in ((outer, edge), (inner_mask, fill)):
        a = _soften(mask, 0.8)[..., None]
        kit.maps["D"] = kit.maps["D"] * (1 - a) + colour * a
    if "N" in kit.maps:
        # A simple emboss from the outline's slope, like the shipped maps.
        height = _soften(outer, 1.5) * 0.6 + _soften(inner_mask, 1.0) * 0.4
        gy_, gx_ = np.gradient(height)
        n = kit.maps["N"]
        n[..., 0] = np.clip(n[..., 0] - gx_ * 255 * 2.5, 0, 255)
        n[..., 1] = np.clip(n[..., 1] - gy_ * 255 * 2.5, 0, 255)
    if "M" in kit.maps:
        m_ref = original.maps["M"][core] if core.any() else None
        if m_ref is not None:
            a = _soften(outer, 0.8)[..., None]
            kit.maps["M"] = kit.maps["M"] * (1 - a) + np.median(m_ref, axis=0) * a


def rename(kit: KitArt, bare: KitArt, name: str, letters: dict,
           spacing: float = 1.0) -> list[str]:
    """Re-letter the name arc with `name`, glyph by glyph from team-mates' names.

    The arc is read off the kit's own name: its glyph centres give the curve
    and each glyph's lean the tangent. The new word is laid along the same
    curve, centred where the old one was, with each borrowed letter turned
    from its own lean to the lean at its new place. A letter no team-mate has
    is made from the closest stand-in (`J` from the right half of a `U`) or
    reported.
    """
    notes = []
    word = name.upper().replace(" ", "")
    group = (kit.lines or layout(kit, bare))["name"]
    if group is None:
        raise JerseyError("the kit has no name arc to replace")
    centres = np.array([((g[0] + g[2]) / 2, (g[1] + g[3]) / 2) for g in group.glyphs])
    if len(centres) >= 3:
        curve = np.polyfit(centres[:, 0], centres[:, 1], 2)
    else:
        curve = np.array([0.0, 0.0, centres[:, 1].mean()])
    widths = [g[2] - g[0] for g in group.glyphs]
    gaps = [group.glyphs[i + 1][0] - group.glyphs[i][2] for i in range(len(group.glyphs) - 1)]
    gap = float(np.median(gaps)) if gaps else 4.0
    height = group.height

    picks = []
    for letter in word:
        options = letters.get(letter)
        if options:
            src_kit, glyph, index, _ = options[0]
            picks.append((letter, src_kit, glyph, index))
        elif letter == "J" and letters.get("U"):
            src_kit, glyph, index, _ = letters["U"][0]
            x0, y0, x1, y1, mask = glyph
            cut = x0 + int((x1 - x0) * 0.42)
            half = mask.copy()
            half[:, :cut] = False
            picks.append((letter, src_kit, (cut, y0, x1, y1, half), index))
            notes.append("J made from the right half of a team-mate's U")
        else:
            picks.append((letter, None, None, 0))
            notes.append(f"no team-mate's name has a '{letter}'; left blank")

    erase(kit, bare, group.mask)
    def upright_width(glyph, angle: float) -> float:
        # A glyph leaning on the arc is wider in its box than on the cloth;
        # measure it along its own baseline instead.
        ys, xs = np.nonzero(glyph[4])
        t = np.radians(angle)
        along = xs * np.cos(t) + ys * np.sin(t)
        return float(along.max() - along.min() + 1)

    sizes = []
    for letter, src_kit, glyph, index in picks:
        if glyph is None:
            sizes.append(float(np.median(widths)))
        else:
            gh = glyph[3] - glyph[1]
            angle = getattr(src_kit, "arc_angles", {}).get(index, 0.0)
            sizes.append(upright_width(glyph, angle) * (height / gh if gh else 1.0))
    widths = [upright_width(g, kit.arc_angles.get(i, 0.0)) for i, g in enumerate(group.glyphs)]
    gaps = [(group.glyphs[i + 1][0] + group.glyphs[i + 1][2]) / 2
            - (group.glyphs[i][0] + group.glyphs[i][2]) / 2
            - (widths[i] + widths[i + 1]) / 2 for i in range(len(group.glyphs) - 1)]
    gap = float(np.median(gaps)) if gaps else gap
    # Keep the new word within the old one's span, so it stays on the back
    # panel and on the gentle part of the curve.
    span = sum(widths) + gap * (len(widths) - 1)
    if len(sizes) > 1 and sum(sizes) + gap * spacing * (len(sizes) - 1) > span:
        spacing = 1.0
        gap = max(-2.0, (span - sum(sizes)) / (len(sizes) - 1))
    total = sum(sizes) + gap * spacing * (len(sizes) - 1)
    gx0, _, gx1, _ = group.box
    x = (gx0 + gx1) / 2 - total / 2
    slope = np.polyder(curve)
    for (letter, src_kit, glyph, index), size in zip(picks, sizes):
        cx = x + size / 2
        x += size + gap * spacing
        if glyph is None:
            continue
        cy = float(np.polyval(curve, cx))
        target = float(np.degrees(np.arctan(np.polyval(slope, cx))))
        source = getattr(src_kit, "arc_angles", {}).get(index, 0.0)
        patch, region, _ = _glyph_patch(src_kit, glyph)
        gh = glyph[3] - glyph[1]
        scale = height / gh if gh else 1.0
        # Image y grows downwards, so a rising tangent is a negative slope and
        # PIL's counter-clockwise rotation takes the opposite sign.
        _place(kit, patch, region, cx, cy, angle=source - target, scale=scale)
    kit.name = word
    return notes


def prepare(kits: list[KitArt]) -> list[KitArt]:
    """Give every kit its own bare template and layout; returns those that have one.

    A kit needs at least two mates on its exact template to be read.
    """
    ready = []
    for kit in kits:
        same = mates(kit, kits)
        if len(same) < 2:
            continue
        try:
            kit.bare = template([kit] + same)
            kit.lines = layout(kit, kit.bare)
        except JerseyError:
            kit.bare = kit.lines = None
            continue
        group = kit.lines["name"]
        if group is not None and len(group.glyphs) >= 3:
            centres = np.array([((g[0] + g[2]) / 2, (g[1] + g[3]) / 2) for g in group.glyphs])
            slope = np.polyder(np.polyfit(centres[:, 0], centres[:, 1], 2))
            kit.arc_angles = {i: float(np.degrees(np.arctan(np.polyval(slope, c[0]))))
                              for i, c in enumerate(centres)}
        ready.append(kit)
    return ready


def make(donor: KitArt, team: list[KitArt], name: str = "", number: str = "",
         font_path: str | None = None) -> tuple[KitArt, list[str]]:
    """The donor's sheet re-lettered with `name` and `number`, plus notes.

    `team` is every kit to borrow glyphs from (the donor may be among them);
    each one's `name` should be its wearer's surname and `number`, when known,
    his number - that is how borrowed glyphs are labelled.
    """
    pool = [donor] + [k for k in team if k is not donor]
    prepare(pool)
    if donor.bare is None:
        raise JerseyError("too few team-mates share the donor's jersey template")
    out = donor.copy()
    out.bare, out.lines = donor.bare, donor.lines
    notes: list[str] = []
    if number:
        notes += renumber(out, donor.bare, number, digit_glyphs(pool), font_path)
        out.lines = donor.lines
    if name:
        letters = letter_glyphs(pool)
        kin = {id(k) for k in mates(donor, pool)}
        reference = donor.lines["name"]

        def style(kit, glyph) -> tuple:
            # The donor's own glyphs first, then his template mates', then the
            # closest in size and stroke weight, so one font is kept.
            rank = 0 if kit is donor else 1 if id(kit) in kin else 2
            if reference is None:
                return (rank, 0.0)
            h = glyph[3] - glyph[1]
            ink = glyph[4].sum() / max(1, (glyph[2] - glyph[0]) * h)
            ref_h = reference.height
            ref_ink = float(np.median([g[4].sum() / max(1, (g[2] - g[0]) * (g[3] - g[1]))
                                       for g in reference.glyphs]))
            return (rank, abs(h / ref_h - 1) * 5 + abs(ink / ref_ink - 1) * 3)

        for options in letters.values():
            options.sort(key=lambda o: style(o[0], o[1]))
        notes += rename(out, donor.bare, name, letters)
    return out, notes
