"""The jersey creator for PG1: any name and number on a team's uniform.

`pg2jersey` does the lettering in both games. PG2 keeps it in a picture of its own;
in PG1 it is painted into the cloth, so `pg1letters` lifts it off first and prints
the new one back on.

A uniform is found by its look: players whose sheets are the same but for their name
and number wear the same one. The shirt and shorts are one mesh with one sheet, and
every outfit mesh lays that sheet out alike, so a player gets the uniform's own cut
if it exists in his build and another cut of his build if not.

A jersey is six textures and two small materials in the player's folder. PG1 has no
closet: a jersey can only be somebody's team uniform.
"""

from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

import numpy as np
from PIL import Image

from . import (appearance, crosslook, jersey, pg1_numbers, pg1letters, pg1look, pg2jersey, pg2letters,
               pg2look, roster, uasset)
from .pg2letters import LetterError, Line, Sheet, components, grown
from .pg2look import LookError

VERSION = 1                                 # of what the caches hold
SIDES = pg2jersey.SIDES
ROLES = {"D": "Diffuse", "N": "Normal", "M": "MARS_Mask"}
GROUPS = {"home": appearance.HOME_OUTFIT, "away": appearance.AWAY_OUTFIT}
SAME = 0.02                                 # share of texels two sheets of one uniform differ in
NO_TEAM = "Atlanta Hawks"                   # a blueprint that names none: the game's default
GAMERS = "The Playgrounders"                # their jerseys have no number on the chest
# Lettering that runs into the trim, the stripes or a band and cannot be lifted off
# cleanly. Most have a near twin that can.
LEFT_OUT = {"055_Tracy_McGrady", "051_Shawn_Kemp", "241_Sidney_Moncrief", "014_Dell_Curry",
            "308_Alonzo_Mouring_CHARLOTTE", "144_Kris_Humphries", "307_Clyde_Drexler_HOUSTON",
            "005_Bernard_King",        # his number is on the shorts too
            "384_Pete_Maravich_ATLANTA"}    # no name on his back, nor room for one
COLOURS = {"white": (238, 238, 238), "grey": (150, 150, 155), "black": (22, 22, 24),
           "red": (200, 20, 40), "maroon": (110, 20, 45), "orange": (235, 95, 25),
           "gold": (250, 180, 30), "yellow": (250, 220, 40), "green": (0, 120, 60),
           "dark green": (15, 65, 45), "teal": (20, 145, 165), "light blue": (110, 170, 225),
           "blue": (15, 75, 170), "royal blue": (15, 50, 200), "navy": (20, 30, 75), "purple": (80, 35, 130)}


@dataclass
class Worn:
    """One player's jersey in a uniform."""
    player: str                             # his blueprint
    name: str
    number: str
    materials: dict[str, str]               # side -> the cloth's material
    sheets: dict[str, dict[str, str]]       # side -> role -> texture


@dataclass
class Kit:
    """A team uniform, home and away."""
    key: str
    team: str
    family: str                             # of outfit meshes it is cut as
    shades: dict[str, str]                  # side -> its colour, in a word
    wearers: list[str]                      # full names
    worn: list[Worn] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.team

    @property
    def colours(self) -> str:
        return " and ".join(self.shades[s] for s in SIDES)

    @property
    def who(self) -> str:
        more = len(self.wearers) - 2
        return ", ".join(self.wearers[:2]) + (f" and {more} more" if more > 0 else "")


# --------------------------------------------------------------------------
# the uniforms
# --------------------------------------------------------------------------

def _shade(colour: np.ndarray) -> str:
    return min(COLOURS, key=lambda c: np.abs(np.array(COLOURS[c]) - colour).sum())


def _team(team: str) -> str:
    return re.sub(r"(?<=[a-z])(?=[A-Z0-9])", " ", team).replace("Super Sonics", "SuperSonics")


def _small(data: bytes) -> np.ndarray:
    """A 256-texel copy of a texture's colours."""
    texture = uasset.parse_texture(data)
    mip = min(texture.mips, key=lambda m: abs(m.width - 256))
    image = uasset.decode_mip(data, texture, mip).convert("RGB")
    return np.asarray(image.resize((256, 256)), np.int16)


def _read_player(read, asset: str) -> tuple | None:
    """(Worn, full name, team, outfit family) or None for somebody in a suit."""
    bp = pg1look.Blueprint(read, asset)
    outfit = (bp.get(roster.OUTFIT_MESH) or "").rsplit("/", 1)[-1].split(".")[0]
    family = appearance._OUTFIT_STEM.match(outfit)
    materials, sheets = {}, {}
    for side, group in GROUPS.items():
        path = (bp.get(group) or {}).get(appearance.CLOTH_MATERIAL)
        if not path or family is None:
            return None
        materials[side] = pg1look.asset_of(path)
        params = pg1look.read_material(read, materials[side]).textures
        if any(r not in params for r in ROLES.values()):
            return None
        sheets[side] = {k: pg1look.asset_of(params[r]) for k, r in ROLES.items()}
    entry = roster.describe_player(read(asset), asset)
    stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    name = str(bp.get(roster.FULL_NAME) or entry.name)
    last = str(bp.get(roster.LAST_NAME) or pg2letters.last_name(name))
    return (Worn(asset, last, pg1_numbers.PRINTED.get(stem[:3], ""), materials, sheets), name,
            _team(entry.team) or NO_TEAM, family.group("family"))


def find_kits(archive, progress=None) -> list[Kit]:
    """Every uniform a player of the game wears, by team."""
    assets = sorted(a for a in archive.names() if roster.is_player_asset(a)
                    and a.rsplit("/", 1)[-1][:3].isdigit())
    rows, looks = [], []
    # Everything around the letters: seams, sides and the whole of the shorts.
    around = np.ones((256, 256), bool)
    around[20:138, 8:140] = around[16:138, 160:246] = False
    with ThreadPoolExecutor(4) as pool:
        jobs = []
        for k, asset in enumerate(assets):
            if progress and not k % 20:
                progress(k, len(assets))
            try:
                row = _read_player(archive.read, asset)
            except (LookError, KeyError):
                continue
            if row is None or asset.rsplit("/", 1)[-1].removesuffix(".uasset") in LEFT_OUT:
                continue
            rows.append(row)                # an archive has one place it reads at
            data = [archive.read(row[0].sheets[s]["D"]) for s in SIDES]
            jobs.append(pool.submit(lambda d: [_small(x) for x in d], data))
        pictures = [j.result() for j in jobs]
    looks = np.stack([np.concatenate([p[around] for p in two]) for two in pictures])
    group = list(range(len(rows)))
    for i in range(1, len(rows)):
        far = (np.abs(looks[:i] - looks[i]).sum(-1) > 70).mean(1)
        for j in np.nonzero(far < SAME)[0]:
            if rows[i][3] == rows[j][3] and group[i] != group[j]:
                old, new = group[i], group[j]
                group = [new if g == old else g for g in group]
    kits = []
    for g in dict.fromkeys(group):
        mine = [k for k, x in enumerate(group) if x == g]
        shades = {}
        for n, side in enumerate(SIDES):
            back = np.stack([pictures[k][n][24:132, 168:238] for k in mine]).reshape(-1, 3)
            shades[side] = _shade(pg1letters.mode(back.astype(float)[::7], 16.0))
        kits.append(Kit(rows[mine[0]][0].player.rsplit("/", 1)[-1].removesuffix(".uasset"),
                        Counter(rows[k][2] for k in mine).most_common(1)[0][0], rows[mine[0]][3],
                        shades, [rows[k][1] for k in mine], [rows[k][0] for k in mine]))
    return sorted(kits, key=lambda k: (k.team == GAMERS, k.team, -len(k.worn)))


def kits_to_json(kits: list[Kit]) -> list[dict]:
    return [asdict(k) for k in kits]


def kits_from_json(rows: list[dict]) -> list[Kit]:
    return [Kit(**{**r, "worn": [Worn(**w) for w in r["worn"]]}) for r in rows]


# --------------------------------------------------------------------------
# lettering
# --------------------------------------------------------------------------

def _slanted(sheet: Sheet, front: np.ndarray) -> Line | None:
    """A chest number printed aslant, which looks like the one on the back only once
    it is turned."""
    values, number = sheet.image, sheet.number
    solid = (values[..., 3] > pg2letters.SOLID) & front
    count, best = len(number.glyphs), (0.62, None)
    turns = np.radians([-20, -16, -12, -8, 8, 12, 16, 20])
    for fill in (number.fill, *pg2letters._colours(values, solid, 3)):
        found = [f for f in pg2letters._fills(values, solid, 40, pg2letters.CUTS[0], fill)[0]
                 if 0.3 * number.height < f[3] - f[1] < 1.1 * number.height]
        for turn in turns:
            like = [[pg2letters.likeness(pg2letters.turned(f[4], turn), g.cut) for f in found]
                    for g in number.glyphs]
            for i, a in enumerate(found):
                pairs = [((a,), like[0][i])] if count == 1 else [
                    ((a, b), min(like[0][i], like[1][j])) for j, b in enumerate(found)
                    if 0.25 * (a[3] - a[1]) < (b[0] + b[2] - a[0] - a[2]) / 2 < 1.6 * (a[3] - a[1])]
                for marks, score in pairs:
                    if score > best[0]:
                        best = score, (marks, fill, turn)
    if best[1] is None:
        return None
    marks, fill, turn = best[1]
    line = pg2letters._line(number.text, list(marks), solid, fill, "number")
    if count == 2:
        (ax, ay), (bx, by) = (g.middle for g in line.glyphs)
        turn = float(np.arctan2(by - ay, bx - ax))
    line.slope, own = float(turn), []
    for m in components(solid, 8):
        if any(m[4][int(g.box[1]):int(g.box[3]) + 1, int(g.box[0]):int(g.box[2]) + 1].any()
               for g in line.glyphs):
            own.append(m[4])
    line.mask = np.logical_or.reduce(own)
    return line


class Letterer(pg2jersey.Letterer):
    """Sets names and numbers in the style of any PG1 uniform."""

    KEPT = 2                                # a uniform's two sides at a time: they are large

    def sides(self, kit: Kit, size=None) -> tuple[np.ndarray, np.ndarray]:
        """Where the back and the front of the shirt are on a sheet. All meshes agree."""
        if not self._sides:
            mesh = next(p.asset for p in appearance.outfits(self.archive.names())
                        if p.family == "Outfit_05" and p.build == ("M", "Strong"))
            shirt = pg1look.read_pieces(self.archive.read, mesh)[0]
            on = pg2look.uv_map(shirt.uvs, np.ones((len(shirt.uvs), 1)), shirt.tris,
                                pg1letters.SIZE)[:pg1letters.SHIRT, :, 0] > 0.5
            left = np.arange(on.shape[1])[None] < 600
            self._sides[0] = tuple(max(components(on & half, 1000), key=lambda c: c[4].sum())[4]
                                   for half in (~left, left))
        return self._sides[0]

    def room(self, sheet: Sheet, arc) -> float:
        """As wide as the back is there between its seams."""
        x, y, off = int(arc.x), int(arc.y), ~self.sides(None)[0]
        printed = pg2letters.length_of(sheet.name) if sheet.name is not None else 120.0

        def free(lines: np.ndarray) -> float:
            solid = (lines | off)[max(0, y - 6):y + 7].mean(0) > 0.2
            left, right = np.nonzero(solid[:x])[0], np.nonzero(solid[x:])[0]
            return 1.84 * min(x - left.max(initial=0), right.min(initial=400))
        within = free(sheet.trims | sheet.stripes)  # panels have edges, pinstripes are none
        return float(min(within if within > 0.95 * printed else free(sheet.trims), 250.0))

    def images(self, worn: Worn, side: str, roles="DNM") -> dict[str, Image.Image]:
        with self._reading:
            data = {k: self.archive.read(worn.sheets[side][k]) for k in roles}
        return {k: uasset.decode_texture(d) for k, d in data.items()}

    def cloth(self, worn: Worn, side: str, roles: str = "DM", chest: bool = True
              ) -> tuple[pg1letters.Cloth, Sheet]:
        """One side of a jersey taken apart, and its lettering read. What is tried
        first works for nearly all."""
        back, front = self.sides(None)
        images = self.images(worn, side, roles)
        best, error = (-1, None), None
        for way in range(3):
            try:
                if way == 1:
                    other = self.images(worn, SIDES[1 - SIDES.index(side)], "DM")
                    marks = pg1letters.lift(other, back, front).marks
                    cloth = pg1letters.lift(images, back, front, marks=marks)
                else:
                    cloth = pg1letters.lift(images, back, front, by_colour=way == 2)
                sheet = pg2letters.read(cloth.letters, back, front, worn.name, worn.number, chest)
            except LetterError as exc:
                error = exc
                continue
            if chest and sheet.front is None:
                sheet.front = _slanted(sheet, front)
            sheet.trims, sheet.stripes = cloth.trims, cloth.stripes
            if sheet.name is not None:      # the dots and accents go with the letters
                x0, y0, x1, y1 = sheet.name.box
                tall = sheet.name.height
                for m in sheet.above:
                    if (m[3] - m[1] < 0.4 * tall and x0 < (m[0] + m[2]) / 2 < x1
                            and y0 - 0.6 * tall < (m[1] + m[3]) / 2 < y1):
                        sheet.name.mask |= m[4]
            good = 2 * (sheet.name is not None) + (sheet.front is not None or not chest)
            if good > best[0]:
                best = good, (cloth, sheet)
            if good == 3:
                break
        if best[1] is None:
            raise error
        return best[1]

    def mend(self, sheet: Sheet, front: np.ndarray, usual: dict) -> None:
        old = sheet.number
        pg2letters.best_number(sheet, usual)
        pg2letters.mend_number(sheet, front, usual)
        if sheet.number is not old and sheet.front is not None:
            sheet.front = (pg2letters._read_front(sheet.image, front, sheet.number)
                           or _slanted(sheet, front) or sheet.front)

    def _chest(self, kit: Kit) -> bool:
        return kit.team != GAMERS

    def _read(self, kit: Kit, side: str, worn: Worn, chest: bool) -> Sheet | None:
        try:
            return self.cloth(worn, side, chest=chest and self._chest(kit))[1]
        except LetterError:
            return None

    def sheets(self, kit: Kit, side: str) -> list[tuple[Worn, Sheet]]:
        key = kit.key, side
        if key not in self._sheets:
            self.sides(kit)
            with ThreadPoolExecutor(4) as pool:
                found = list(pool.map(lambda w: self._read(kit, side, w, True), kit.worn))
            while len(self._sheets) >= self.KEPT:
                old = next(iter(self._sheets))
                self._sheets.pop(old)
                self._mended.discard(old)
            self._sheets[key] = [(w, s) for w, s in zip(kit.worn, found) if s is not None]
        return self._sheets[key]

    def make(self, kit: Kit, side: str, name: str, number: str, progress=None
             ) -> tuple[dict[str, Image.Image], Worn, set[str]]:
        """(the uniform's "D", "N" and "M" for a player, whose jersey they were made
        from, the characters that came from other uniforms)."""
        values, borrowed, base = self.compose(kit, side, name, number, progress)
        sheet = next(s for w, s in self.sheets(kit, side) if w is base)
        if self._chest(kit) and sheet.front is None:
            raise LookError(f"the number on the chest of this {kit.team} uniform could not be read")
        cloth, _ = self.cloth(base, side, "DNM", self._chest(kit))
        pictures = self.images(base, side)
        for role, part in cloth.printed(values).items():
            whole = pictures[role].convert("RGBA")
            if whole.size != (pg1letters.SIZE, pg1letters.SIZE):
                whole = whole.resize((pg1letters.SIZE, pg1letters.SIZE), Image.LANCZOS)
            if role == "D":                 # clear or not, its alpha is not ours to change
                part.putalpha(whole.getchannel("A").crop((0, 0, *part.size)))
            whole.paste(part, (0, 0))
            pictures[role] = whole
        return pictures, base, borrowed


# --------------------------------------------------------------------------
# on a player
# --------------------------------------------------------------------------

def outfit_for(archive, kit: Kit, body: str) -> str:
    """The outfit mesh of a uniform for a player's build."""
    build = appearance.build_of(pg1look.asset_of(body), appearance.builds(archive.names()))
    if build is None:
        raise LookError("this player has a body of his own that no uniform is cut for")
    fits = appearance.outfits_for(appearance.outfits(archive.names()), *build.build)
    if not fits:
        raise LookError("no uniform is cut for this player's build")
    return next((p for p in fits if p.family == kit.family), fits[0]).asset


def package(archive, kit: Kit, pictures: dict[str, tuple[dict[str, Image.Image], Worn]],
            folder: str, stem: str, body: str) -> crosslook.Files:
    """The packages of a jersey for one player. `pictures` is what `make` gave, by side."""
    out = crosslook.Files()
    out.outfit = outfit_for(archive, kit, body)
    jobs = []
    with ThreadPoolExecutor(crosslook.WORKERS) as pool:
        for side, (images, worn) in pictures.items():
            moved = {}
            for role, image in images.items():
                src = worn.sheets[side][role]
                name = {"D": "D", "N": "N", "M": "Mars"}[role]
                dst = f"{folder}{stem}_{side.title()}_{name}.uasset"
                data = appearance.clone_texture(archive.read(src), src, dst)
                size = uasset.parse_texture(data).mips[0]
                if (size.width, size.height) != image.size:
                    image = image.resize((size.width, size.height), Image.LANCZOS)
                out.add(dst, b"", "texture")
                jobs.append((dst, pool.submit(uasset.replace_texture, data, image)))
                moved[src] = dst
            parent = worn.materials[side]
            mat = f"{folder}{stem}_{side.title()}_Mat.uasset"
            try:
                out.add(mat, jersey.child_material(archive.read(parent), parent, mat, moved),
                        "material")
            except jersey.JerseyError as exc:
                raise LookError(str(exc)) from exc
            out.cloth[side] = mat
        for dst, job in jobs:
            out.files[dst] = job.result()
    return out


def previews(read, painter: pg1look.Painter, look: pg2look.Look, pictures: dict[str, Image.Image],
             worn: Worn, side: str, outfit: str, width: int, height: int) -> list[Image.Image]:
    """A player in the uniform with these pictures on it, from the front and the back."""
    from . import lookview, render3d
    for role, image in pictures.items():
        painter._images[worn.sheets[side][role]] = np.asarray(image.convert("RGBA"), np.float32) / 255
    material = worn.materials[side]
    painter._surfaces.pop(material, None)
    pieces = pg1look.read_pieces(read, outfit, [material, material, ""])
    look.cloth = [p for p in pieces if p.slot != pg1look.SHOES]
    scene = lookview.scene(look, painter)
    shown = np.concatenate([p.positions for p in look.cloth])
    out = []
    for turn in (90, 270):
        camera = render3d.Camera()
        camera.yaw = np.radians(turn)
        camera.frame_box(shown.min(0), shown.max(0), width / height)
        out.append(Image.fromarray(np.asarray(render3d.render(scene, camera, width, height))
                                   [..., :3].astype(np.uint8)))
    return out
