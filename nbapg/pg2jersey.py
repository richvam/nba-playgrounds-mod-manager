"""Jerseys of PG2's own teams with any name and number on them.

Each team uniform PG2's players wear is a shape, a cloth sheet for home and one
for away, and a lettering picture per player (`pg2letters`). A new jersey is two
new pictures and two small materials whose parents are a team-mate's: the same
cloth, shaders and shape, and no shipped file is touched.

It is made as closet items, a shirt and the team's shorts, the way `pg2clothes`
makes them. The player it was made for also gets it as his uniform: his blueprint
names the same materials and shapes (`slots`).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

from . import pg2_numbers, pg2clothes, pg2dress, pg2letters, pg2look, pg2roster
from .pg2letters import Arc, LetterError, Line, Sheet
from .pg2look import LookError

VERSION = 2                                 # of what is kept about uniforms and letters
SIDES = ("home", "away")
PARTS = {"chest": "DefaultOutfitChest", "thighs": "DefaultOutfitThighs"}
SHEETS = ("Logos D Map", "Main D Map", "Main N Map")
PICTURE = "Characters/Models/Players/104_LeBron_James/104_LeBron_James_CLE_2017_Association"
BASES = {"Shirt": pg2clothes.ITEMS_SHIPPED + "Shirts/000_Shirt",
         "Shorts": pg2clothes.ITEMS_SHIPPED + "Shorts/005_Shorts"}
PASSES = 0.45                               # how like its character a shape must be
LONGEST = 18                                # letters that still fit on a back
CITIES = {"Philadelphia76ers": "Philadelphia 76ers", "SeattleSupersonics": "Seattle SuperSonics",
          "Playgrounds": "Playgrounds"}


@dataclass
class Worn:
    """One player's jersey in a uniform."""
    player: str                             # his blueprint
    name: str
    number: str
    materials: dict[str, str]               # side -> the shirt's material
    letters: dict[str, str]                 # side -> the lettering picture


@dataclass
class Kit:
    """A team uniform, home and away."""
    key: str
    team: str
    year: str
    chest: str                              # the classes that name the shapes
    thighs: str
    cloth: dict[str, str]                   # side -> cloth sheet
    bumps: dict[str, str]
    shorts: dict[str, str]                  # side -> the shorts' material
    worn: list[Worn] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.team} {self.year}".strip()

    @property
    def colours(self) -> str:
        return " and ".join(_colour(self.cloth[s]) for s in SIDES)


def _colour(path: str) -> str:
    word = re.split(r"_", re.sub(r"(?i)_?shirt", "", path.rsplit("/", 1)[-1]))[-1].lower()
    return {"association": "white", "icon": "team colour", "puprle": "purple"}.get(word, word)


def _year(path: str) -> str:
    found = re.search(r"_(\d{4})(?:[-_](\d{2,4})(?=_))?", path.rsplit("/", 1)[-1])
    if not found or found[1] == "2017":     # the season the game came out in
        return "2017-18"
    return found[1] + (f"-{found[2][-2:]}" if found[2] else "")


def _team(path: str) -> str:
    folder = path.split("/")[-2]
    return CITIES.get(folder) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", folder)


# --------------------------------------------------------------------------
# the uniforms
# --------------------------------------------------------------------------

def _read_player(archive, asset: str) -> tuple | None:
    bp = pg2look.Blueprint(archive, asset)
    shirts = bp.get(PARTS["chest"] + "Material") or {}
    shorts = bp.get(PARTS["thighs"] + "Material") or {}
    slot = {"home": "HomeMaterialInstanceAP", "away": "AwayMaterialInstanceAP"}
    materials = {s: shirts.get(slot[s]) or "" for s in SIDES}
    if not all(materials.values()) or not all(shorts.get(slot[s]) for s in SIDES):
        return None
    params = {s: pg2look.read_material(archive, m).params for s, m in materials.items()}
    if not all(params[s].get(k) for s in SIDES for k in SHEETS):
        return None
    index = asset.rsplit("/", 1)[-1][:3]
    worn = Worn(asset, str(bp.get("CharacterName") or ""), pg2_numbers.PRINTED.get(index, ""),
                materials, {s: params[s][SHEETS[0]] for s in SIDES})
    cloth = {s: params[s]["Main D Map"] for s in SIDES}
    return (worn, cloth, {s: params[s]["Main N Map"] for s in SIDES},
            {s: shorts[slot[s]] for s in SIDES},
            bp.get(PARTS["chest"] + "Mesh"), bp.get(PARTS["thighs"] + "Mesh"))


def find_kits(archive, progress=None) -> list[Kit]:
    """Every uniform a player of the game wears, by team and year."""
    assets = sorted(f[:-7] for f in archive.files if f.startswith(pg2roster.PARAMETERS_DIR)
                    and re.match(r"\d{3}_", f.rsplit("/", 1)[-1]) and f.endswith(".uasset"))
    groups: dict[str, list] = {}
    for k, asset in enumerate(assets):
        if progress and not k % 20:
            progress(k, len(assets))
        try:
            row = _read_player(archive, asset)
        except LookError:
            continue
        if row and row[4] and row[5]:
            groups.setdefault(row[1]["home"], []).append(row)
    kits = []
    for key, rows in groups.items():
        def most(k, rows=rows):
            found = Counter(json.dumps(r[k], sort_keys=True) for r in rows)
            return json.loads(found.most_common(1)[0][0])
        chest = most(4)
        kits.append(Kit(key, _team(key), _year(key), chest, most(5), most(1), most(2), most(3),
                        [r[0] for r in rows if r[4] == chest]))
    return sorted(kits, key=lambda k: (k.team == "Playgrounds", k.team, k.year))


def kits_to_json(kits: list[Kit]) -> list[dict]:
    return [asdict(k) for k in kits]


def kits_from_json(rows: list[dict]) -> list[Kit]:
    return [Kit(**{**r, "worn": [Worn(**w) for w in r["worn"]]}) for r in rows]


# --------------------------------------------------------------------------
# lettering
# --------------------------------------------------------------------------

class Letterer:
    """Sets names and numbers in the style of any uniform.

    `cache` is where the shapes of every uniform's letters are kept once they have
    been read: it takes a while, and is only needed for a letter that no wearer of
    the chosen uniform has.
    """

    def __init__(self, archive, kits: list[Kit], cache: Path | None = None, signature=None):
        self.archive, self.kits, self.cache = archive, kits, cache
        self.signature = json.dumps(signature)
        self._reading = Lock()              # an archive has one place it reads at
        self._sides: dict[tuple, tuple] = {}
        self._sheets: dict[tuple, list] = {}
        self._fonts: dict[str, dict[str, dict[str, np.ndarray]]] | None = None
        self._usual: dict[str, dict] = {}
        self._mended: set[tuple] = set()

    def sides(self, kit: Kit, size: tuple[int, int]) -> tuple[np.ndarray, np.ndarray]:
        """Where the back and the front of the shirt are on a lettering picture."""
        key = kit.chest, size
        if key not in self._sides:
            mesh = pg2look._item_mesh(self.archive, kit.chest, pg2clothes.BUILD)
            piece = pg2look.read_pieces(self.archive, mesh)[0]
            if piece.lettering is None:
                raise LookError(f"{kit.label} has nowhere to put a name")
            values = np.c_[piece.normals, np.ones(len(piece.normals))]
            where = pg2look.uv_map(piece.lettering, values, piece.tris, 1024)
            where = where[((np.arange(size[1]) + 0.5) * 1024 / size[1]).astype(int)][
                :, ((np.arange(size[0]) + 0.5) * 1024 / size[0]).astype(int)]
            on = where[..., 3] > 0.5
            self._sides[key] = on & (where[..., 1] < 0), on & (where[..., 1] > 0)
        return self._sides[key]

    def _read(self, kit: Kit, side: str, worn: Worn, chest: bool) -> Sheet | None:
        with self._reading:
            image = self.archive.texture(worn.letters[side])
        try:
            return pg2letters.read(image, *self.sides(kit, image.size), worn.name, worn.number,
                                   chest)
        except LetterError:
            return None

    def sheets(self, kit: Kit, side: str) -> list[tuple[Worn, Sheet]]:
        """The lettering of everyone in a uniform, taken apart."""
        key = kit.key, side
        if key not in self._sheets:
            self.sides(kit, (512, 1024))    # once, not once per thread
            with ThreadPoolExecutor(4) as pool:
                found = list(pool.map(lambda w: self._read(kit, side, w, True), kit.worn))
            rows = [(w, s) for w, s in zip(kit.worn, found) if s is not None]
            if len(rows) > 3 and not any(s.front for _, s in rows):
                made = pg2letters.compared([s for _, s in rows],
                                           self.sides(kit, (512, 1024))[1])
                for (_, sheet), (line, bare) in zip(rows, made):
                    sheet.front, sheet.bare = line, bare
            while len(self._sheets) > 7:    # they are large
                old = next(iter(self._sheets))
                self._sheets.pop(old)
                self._mended.discard(old)
            self._sheets[key] = rows
        return self._sheets[key]

    # ---- shapes from other uniforms

    def fonts(self, progress=None) -> dict[str, dict[str, dict[str, np.ndarray]]]:
        """{uniform: {"name" or "number": {character: shape}}} of the whole game."""
        if self._fonts is None:
            self._fonts = self._load_fonts() or self._read_fonts(progress)
        return self._fonts

    def usual(self, kind: str, progress=None) -> dict:
        """What each character looks like on the jerseys of the game."""
        if kind not in self._usual:
            groups: dict[str, list] = {}
            for kinds in self.fonts(progress).values():
                for char, shape in kinds.get(kind, {}).items():
                    groups.setdefault(char, []).append(shape)
            self._usual[kind] = pg2letters.usual(groups)
        return self._usual[kind]

    def _load_fonts(self):
        try:
            with np.load(self.cache, allow_pickle=False) as data:
                if str(data["signature"]) != self.signature:
                    return None
                out: dict = {}
                rows = json.loads(str(data["rows"]))
                bits, at = np.unpackbits(data["bits"]).astype(bool), 0
                for key, kind, char, h, w in rows:
                    out.setdefault(key, {}).setdefault(kind, {})[char] = \
                        bits[at:at + h * w].reshape(h, w)
                    at += h * w
                return out
        except (OSError, KeyError, ValueError, TypeError, AttributeError):
            return None

    def _read_fonts(self, progress):
        jobs = [(kit, w) for kit in self.kits for w in kit.worn]
        for kit in self.kits:
            self.sides(kit, (512, 1024))
        read: dict[tuple, list] = {}
        with ThreadPoolExecutor(4) as pool:
            work = pool.map(lambda j: shapes(self._read(j[0], "away", j[1], False)), jobs)
            for k, ((kit, _), found) in enumerate(zip(jobs, work)):
                if progress and not k % 10:
                    progress(k, len(jobs))
                for kind, letters in found.items():
                    for char, shape in letters.items():
                        read.setdefault((kit.key, kind, char), []).append(shape)
        out: dict = {}
        for kind in ("name", "number"):
            groups: dict[str, list] = {}
            for (_, k, char), group in read.items():
                if k == kind:
                    groups.setdefault(char, []).extend(group)
            known = pg2letters.usual(groups)
            good = {c: [s for s in g if pg2letters.looks_like(s, c, known) > PASSES]
                    for c, g in groups.items()}
            known = pg2letters.usual({c: g for c, g in good.items() if g})
            for (key, k, char), group in read.items():
                if k != kind:
                    continue
                score, n = max((pg2letters.looks_like(s, char, known), i)
                               for i, s in enumerate(group))
                if score > PASSES:          # else it was misread
                    tall, best = pg2letters.CAP, group[n]
                    out.setdefault(key, {}).setdefault(kind, {})[char] = pg2letters.scaled(
                        best, tall, round(best.shape[1] * tall / best.shape[0]))
        self._save_fonts(out)
        return out

    def _save_fonts(self, fonts: dict) -> None:
        if self.cache is None:
            return
        rows, bits = [], []
        for key, kinds in fonts.items():
            for kind, letters in kinds.items():
                for char, shape in letters.items():
                    rows.append([key, kind, char, *shape.shape])
                    bits.append(shape.ravel())
        temporary = self.cache.with_suffix(".tmp.npz")
        np.savez(temporary, signature=self.signature, rows=json.dumps(rows),
                 bits=np.packbits(np.concatenate(bits)))
        temporary.replace(self.cache)

    def borrow(self, kit: Kit, kind: str, char: str, have: dict[str, np.ndarray],
               progress=None) -> np.ndarray:
        """`char` from the uniform whose letters look most like `have`."""
        best = (-1.0, None)
        for key, kinds in self.fonts(progress).items():
            letters = kinds.get(kind, {})
            if char not in letters or key == kit.key:
                continue
            alike = [pg2letters.likeness(shape, letters[c]) for c, shape in have.items()
                     if c in letters]
            score = (sum(alike) + 1.0) / (len(alike) + 2)   # two doubtful ones, for caution
            if score > best[0]:
                best = score, letters[char]
        if best[1] is None:
            raise LookError(f"no jersey in the game has a {char}")
        return best[1]

    def _names(self, kit: Kit, side: str, progress=None
               ) -> tuple[list[Sheet], dict[str, np.ndarray]]:
        """The sheets of a uniform whose name was read right, and the best of each
        letter on them."""
        known = self.usual("name", progress)
        rows = [(w, s) for w, s in self.sheets(kit, side) if s.above]

        def judge(sheets: list[Sheet], slack: float, least: float) -> tuple[float, list, dict]:
            """(how good the best sheet is, those that were read right, their letters)"""
            good, named, letters, scores = 0.0, [], {}, {}
            for s in sheets:
                if not s.name:
                    continue
                cuts = pg2letters.upright(s.name, pg2letters.arc_of(s.name))
                right = {c: pg2letters.looks_like(cut, c, known, slack)
                         for c, cut in cuts.items()}
                if sum(v > least for v in right.values()) < 0.7 * len(right):
                    continue
                named.append(s)
                good = max(good, sum(right.values()) / len(right))
                for char, value in right.items():
                    if value > max(least, scores.get(char, 0)) \
                            and (least == 0 or pg2letters.whole(cuts[char], char)):
                        letters[char], scores[char] = cuts[char], value
            return good, named, letters
        _, named, letters = judge([s for _, s in rows], 0.06, PASSES)
        if named or not rows:
            return named, letters
        # An unusual face, or misread. The other kit's letters stand in the same places.
        others = {w.player: s for w, s in self.sheets(kit, SIDES[1 - SIDES.index(side)])}
        for worn, sheet in rows:
            tries = []
            other = others.get(worn.player)
            for one in (sheet, other):
                if one is not None:
                    pg2letters.read_again(one, worn.name, known)
            tries.append(sheet.name)
            if other is not None:
                tries.append(pg2letters.moved_over(sheet, other))
            scored = []
            for line in tries:
                sheet.name = line
                scored.append(judge([sheet], 1.0, 0.0)[0] if line else 0.0)
            sheet.name = tries[int(np.argmax(scored))]
        sheets = [s for _, s in rows if s.name]
        _, named, letters = judge(sheets, 0.2, 0.35)
        return named or sheets, letters     # at least it is known where the letters stand

    # ---- a new picture

    def letter(self, kit: Kit, side: str, name: str, number: str, progress=None
               ) -> tuple[Image.Image, set[str]]:
        """The uniform's lettering picture for a player, and the characters that
        came from other uniforms."""
        values, borrowed, _ = self.compose(kit, side, name, number, progress)
        return pg2letters.picture(values), borrowed

    def mend(self, sheet: Sheet, front: np.ndarray, usual: dict) -> None:
        pg2letters.mend_number(sheet, front, usual)

    def room(self, sheet: Sheet, arc: Arc) -> float:
        """How wide a name can be at least, in texels."""
        return 0.62 * sheet.image.shape[1]

    def compose(self, kit: Kit, side: str, name: str, number: str, progress=None
                ) -> tuple[np.ndarray, set[str], Worn]:
        """`letter`, as `pg2letters.premultiplied` has it, and whose jersey it was
        made from."""
        name, number = checked(name, number)
        rows = self.sheets(kit, side)
        usual = self.usual("number", progress)
        if (kit.key, side) not in self._mended:
            for _, s in rows:
                self.mend(s, self.sides(kit, s.image.shape[1::-1])[1], usual)
            self._mended.add((kit.key, side))
        named, letters = self._names(kit, side, progress)
        if not rows or not named and any(s.unread or s.name for _, s in rows):
            raise LookError(f"the lettering of {kit.label} could not be read")

        def suits(sheet: Sheet) -> tuple:
            return (sheet.front is not None, any(sheet is s for s in named) or not named,
                    bool(sheet.front and not sheet.front.shared),
                    len(sheet.number.glyphs) == len(number),
                    -abs(len(sheet.name.glyphs) - len(name)) if sheet.name else 0)
        base = max((s for _, s in rows), key=suits)
        borrowed: set[str] = set()

        def shape(kind: str, char: str, have: dict) -> np.ndarray:
            if char == "-":
                return pg2letters.dash()
            if char not in have:
                borrowed.add(char)
                return self.borrow(kit, kind, char, have, progress)
            return have[char]

        values = base.image if base.bare is None else base.bare
        values = values.copy()
        todo = []
        # the name
        if named:
            model = max(named, key=lambda s: (len(s.name.glyphs) > 2,
                                              -abs(len(s.name.glyphs) - len(name))))
            arc, line = pg2letters.arc_of(model.name), model.name
            style, _ = pg2letters.style_of(model, line)
            tall = pg2letters.cap_height(line, arc)
            gap = float(np.median([pg2letters.gap_of(s.name) for s in named
                                   if len(s.name.glyphs) > 1] or [0.12 * tall]))
            room = max([self.room(base, arc)] + [pg2letters.length_of(s.name) for s in named])
            lean = arc.slope if not arc.radius or abs(arc.slope) > 0.25 else 0.0
        else:                               # a back with a number only
            box = base.number.box
            tall = 0.3 * base.number.height
            arc = Arc((box[0] + box[2]) / 2, box[1] - 0.95 * tall, 0.0, 0.0, True)
            style = pg2letters.style_of(base, base.number)[0]
            letters, gap, room, lean = {}, 0.14 * tall, self.room(base, arc), 0.0
        cuts = [shape("name", c, letters) for c in name]
        todo.append((pg2letters.along(arc, cuts, tall, gap, room), style))
        if base.name:
            values[pg2letters.style_of(base, base.name)[1]] = 0
        elif base.above:                    # a name that could not be read
            values[pg2letters.grown(np.logical_or.reduce([m[4] for m in base.above]), 3)] = 0

        # the numbers, back and front

        def best_of(lines: list[Line]) -> dict[str, np.ndarray]:
            found: dict[str, tuple] = {}
            for g in (g for line in lines for g in line.glyphs if g.char != "?"):
                hole = pg2letters.has_hole(g.cut)
                if g.char in "0689" and not hole:
                    continue                # its shading ran over it
                good = pg2letters.looks_like(g.cut, g.char, usual, 1.0)
                if good < 0.55 and hole and g.char != "4":
                    continue                # the holes are shading too
                if g.char not in found or good > found[g.char][0]:
                    found[g.char] = good, g.cut
            return {c: cut for c, (_, cut) in found.items()}
        digits = best_of([s.number for _, s in rows])
        leaning = abs(lean) > 0.1           # printed aslant: others' digits must be turned
        for line in (base.number, base.front):
            if line is None:
                continue
            style, covered = pg2letters.style_of(base, line)
            if base.bare is None or line is base.number:
                values[covered] = 0 if style.backing is None else style.backing
            own = digits
            if line is base.front and base.bare is None:
                own = {**digits, **best_of([s.front for _, s in rows
                                            if s.front and not s.front.slope])}
            cuts = []
            for char in number:
                cut = shape("number", char, own)
                cuts.append(pg2letters.turned(cut, -lean) if leaning and char not in own else cut)
            gaps = [pg2letters.gap_of(s.number if line is base.number else s.front)
                    / (s.number if line is base.number else s.front).height
                    for _, s in rows if len(s.number.glyphs) > 1
                    and (line is base.number or s.front) and not line.slope]
            gap = float(np.median(gaps or [0.1]))
            if line.slope:                  # a slanted number on the chest alone
                box, turned = line.box, [pg2letters.turned(g.cut, line.slope) for g in line.glyphs]
                tall = float(np.median([c.shape[0] for c in turned])) / pg2letters.FINE
                arc = Arc((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, line.slope, 0.0, True)
                todo.append((pg2letters.along(arc, cuts, tall, gap * tall, 9e9), style))
                continue
            todo.append((pg2letters.in_row(line, cuts, gap, lean if leaning else 0.0), style))
        for placed, style in todo:
            values = pg2letters.paint(values, placed, style)
        return values, borrowed, next(w for w, s in rows if s is base)


def shapes(sheet: Sheet | None) -> dict[str, dict[str, np.ndarray]]:
    """{"name" or "number": {character: shape}}, upright, for the library."""
    if sheet is None:
        return {}
    out, slanted = {}, False
    if sheet.name:
        arc = pg2letters.arc_of(sheet.name)
        slanted = not arc.radius and abs(arc.slope) > 0.1
        out["name"] = pg2letters.upright(sheet.name, arc)
    if not slanted:
        out["number"] = pg2letters.upright(sheet.number, None)
    return out


def checked(name: str, number: str) -> tuple[str, str]:
    """A name and number as they are printed; LookError if they cannot be."""
    printed, number = pg2letters.printed(name), str(number).strip()
    if not printed:
        raise LookError("Type a last name with letters A to Z.")
    if len(printed) > LONGEST:
        raise LookError(f"A name can have up to {LONGEST} letters.")
    if not re.fullmatch(r"[0-9]{1,2}", number):
        raise LookError("The number is one or two digits, 0 to 99 or 00.")
    return printed, number


# --------------------------------------------------------------------------
# packages
# --------------------------------------------------------------------------

def slots(kit: Kit, home: str, away: str) -> dict[str, str]:
    """What a player's blueprint names to wear a jersey as his uniform."""
    chest, thighs = PARTS["chest"], PARTS["thighs"]
    return {chest + "Mesh": kit.chest, thighs + "Mesh": kit.thighs,
            chest + "Material.HomeMaterialInstanceAP": home,
            chest + "Material.AwayMaterialInstanceAP": away,
            thighs + "Material.HomeMaterialInstanceAP": kit.shorts["home"],
            thighs + "Material.AwayMaterialInstanceAP": kit.shorts["away"]}


def previews(archive, kit: Kit, side: str, picture: Image.Image, width: int, height: int
             ) -> list[Image.Image]:
    """The shirt with this lettering and the shorts under it, from the front and the
    back."""
    from . import lookview, render3d
    painter, pieces = pg2look.Painter(archive, 1024), []
    worn = kit.worn[0]
    painter._images[worn.letters[side]] = np.asarray(picture.convert("RGBA"), np.float32) / 255
    for config, material in ((kit.chest, worn.materials[side]), (kit.thighs, kit.shorts[side])):
        pieces += pg2look.read_pieces(
            archive, pg2look._item_mesh(archive, config, pg2clothes.BUILD), [material])
    scene = lookview.scene(pg2look.Look("", pg2clothes.BUILD, cloth=pieces), painter)
    out = []
    for turn in (90, 270):
        camera = render3d.Camera()
        camera.yaw = np.radians(turn)
        camera.frame_box(scene.positions.min(0), scene.positions.max(0), width / height)
        out.append(Image.fromarray(np.asarray(render3d.render(scene, camera, width, height))
                                   [..., :3].astype(np.uint8)))
    return out


def make_shirt(archive, read, kit: Kit, pictures: dict[str, Image.Image], name: str,
               number: int) -> tuple[pg2dress.Files, pg2clothes.Record, dict[str, str]]:
    """A closet shirt with these lettering pictures: packages, record, and the
    player's `slots`."""
    writer, asset = pg2clothes.writer_for(archive, "Shirt", number)
    worn, materials = kit.worn[0], {}
    for side in SIDES:
        title = side.title()
        sheet = writer.texture(f"Letters_{title}", PICTURE, pictures[side])
        materials[side] = pg2clothes._material(
            writer, f"Mat_{title}", worn.materials[side],
            dict(zip(SHEETS, (sheet, kit.cloth[side], kit.bumps[side]))))
    files, record = pg2clothes.as_item(archive, read, writer.finish(), BASES["Shirt"], asset,
                                       number, name, kit.chest, materials["home"],
                                       materials["away"])
    return files, record, slots(kit, materials["home"], materials["away"])


def make_shorts(archive, read, kit: Kit, number: int
                ) -> tuple[pg2dress.Files, pg2clothes.Record]:
    """The uniform's shorts as a closet item. They are the game's own."""
    asset = pg2clothes.item_asset("Shorts", number)
    return pg2clothes.as_item(archive, read, pg2dress.Files(), BASES["Shorts"], asset, number,
                              kit.label, kit.thighs, kit.shorts["home"], kit.shorts["away"])
