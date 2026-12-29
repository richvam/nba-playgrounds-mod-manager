"""The user's own courts: made in the editor, or brought over from the other game.

A court is kept as a recipe, not as game files: which court it starts from, the
edit on top (`courtedit`), a name and a number. The recipes and the user's own
pictures sit in the mod store, so undo, restore points and profiles cover them.
The packages are built from the games on this computer and kept in a cache.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import importlib
import io
import json
import os
import re
import zipfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PIL import Image

from . import courtbuild, courtedit, courtkit, courtlist, courtwrite, upak

VERSION = 7                         # raise it when a court would be built differently
FIRST = {1: 14, 2: 100}             # numbers the games leave free
LAST = {1: 99, 2: 999}
STREET = "/Game/Maps/Playgrounds_Editor/Maps/PlaygroundsEditor_Main"
SHARE = ".pgcourt"
MAX_PICTURE = 4096
MAX_SHARED = 64 << 20
GAME = {1: "NBA Playgrounds", 2: "NBA 2K Playgrounds 2"}
# The same place under two names.
_ALIKE = {"newyork": "newyorkcity", "rio": "riodejaneiro", "shangai": "shanghai"}


class CourtError(ValueError):
    pass


def _made() -> dict:
    """Courts drawn in code, {key: (name, function giving its Design)}.

    The app ships none. A `localcourts.py` beside this file, with a `MADE` of
    this form, adds some on one computer."""
    name = f"{__package__}.localcourts"
    try:
        return importlib.import_module(name).MADE
    except ModuleNotFoundError as exc:
        if exc.name != name:
            raise
        return {}


MADE = _made()


@dataclass(frozen=True)
class Base:
    """A court to start from."""
    game: int                       # 1 or 2; 0 for one drawn in code
    main: str                       # its main map, or a key of MADE
    name: str
    blueprint: str = ""             # content path; "" if the game does not list it
    card: str = ""

    @property
    def key(self) -> str:
        return f"{self.game}:{self.main}"


@dataclass
class Court:
    stem: str                       # "Arena_X": file and folder names
    name: str
    number: int
    base: str                       # Base.key
    edit: dict = field(default_factory=dict)
    snow: bool = False

    def pictures(self) -> set[str]:
        return {p["picture"] for p in self.edit.values() if "picture" in p}


def seats(base: str) -> bool:
    """Whether a court has the stands the editor's crowds sit on."""
    return base == f"2:{STREET}"


def place(name: str) -> str:
    text = re.sub(r"[^a-z]", "", name.lower())
    return _ALIKE.get(text, text)


class Games:
    """Readers for the games on this computer. Each may be missing."""

    def __init__(self, pg1=None, pg2=None):
        self.sources = {1: pg1, 2: pg2}
        self._bases: dict[int, list[Base]] = {}
        self._designs: dict[str, courtkit.Design] = {}

    @classmethod
    def open(cls, pg1_root=None, pg2_root=None) -> "Games":
        from . import gamepath, pg2
        first = second = None
        pg1_root = pg1_root or gamepath.resolve_game_root()
        if pg1_root:
            pak = upak.PakArchive(gamepath.pak_files(pg1_root))
            first = courtkit.PG1Source(pak.read, pak.names())
        pg2_root = pg2_root or pg2.resolve_pg2_root()
        if pg2_root:
            second = courtkit.PG2Source(pg2.PG2Archive(pg2_root))
        return cls(first, second)

    def source(self, game: int):
        found = self.sources.get(game)
        if found is None:
            raise CourtError(f"This court needs {GAME[game]}, which was not found on this computer.")
        return found

    def bases(self, game: int) -> list[Base]:
        """The courts a game ships."""
        if self.sources.get(game) is None:
            return []
        if game not in self._bases:
            source, out = self.sources[game], []
            if game == 1:
                for path in courtlist.pg1_courts(source.bytes_of_file(courtlist.PG1_LIST)):
                    v = courtlist.pg1_fields(source.bytes_of(path))
                    out.append(Base(1, courtlist.PG1_MAPS + str(v["MapLevel"]), str(v["ArenaName"]),
                                    path.removeprefix("/Game/"), str(v["CardIcon"]).split(".")[0]))
            else:
                def pair(path):
                    return tuple(source.archive.read_file(path + e) for e in (".uasset", ".uexp"))
                for path in courtlist.pg2_courts(pair(courtlist.PG2_LIST)):
                    v = courtlist.pg2_fields(pair(path))
                    name = {"NewYork": "New York", "Rio": "Rio de Janeiro"}.get(v["ArenaName"], v["ArenaName"])
                    out.append(Base(2, str(v["MapPath"]).split(".")[0], name, path,
                                    str(v["CardIcon"]).split(".")[0]))
                out.append(Base(2, STREET, "Court Editor street"))
            self._bases[game] = out
        return self._bases[game]

    def all_bases(self) -> list[Base]:
        return [Base(0, k, name) for k, (name, _) in MADE.items()] + self.bases(1) + self.bases(2)

    def base(self, key: str) -> Base:
        game, _, main = key.partition(":")
        if game == "0" and main in MADE:
            return Base(0, main, MADE[main][0])
        if game in ("1", "2"):
            self.source(int(game))
            for b in self.bases(int(game)):
                if b.main == main:
                    return b
        raise CourtError(f"no court {main} to start from")

    def missing(self, game: int) -> list[Base]:
        """The other game's courts this game does not have."""
        here = {place(b.name) for b in self.bases(game)}
        return [b for b in self.bases(3 - game) if b.blueprint and place(b.name) not in here]

    def design(self, base: Base, progress=None) -> courtkit.Design:
        """The base's scenery. A copy: the caller may add to it."""
        if base.key not in self._designs:
            if base.game == 0:
                made = MADE[base.main][1]()
            else:
                made = courtkit.read(self.source(base.game), base.main, progress)
            if len(self._designs) >= 3:         # some hold hundreds of MB of pictures
                self._designs.pop(next(iter(self._designs)))
            self._designs[base.key] = made
        d = self._designs[base.key]
        out = copy.copy(d)
        out.materials, out.shapes = dict(d.materials), dict(d.shapes)
        out.things, out.lamps = list(d.things), list(d.lamps)
        out.crowd, out.notes = list(d.crowd), list(d.notes)
        return out

    def look(self, design: courtkit.Design) -> courtkit.Design:
        source = self.sources[2] or self.sources[1]
        if source is None or not (design.stock or design.dj):
            return design
        if design.dj:
            design = dataclasses.replace(design, stock=design.stock + [
                courtkit.Stock("dj stand", courtbuild.DJ_STAND)])
        return courtkit.with_stock(design, source)


class CourtStore:
    """The courts added to one game."""

    def __init__(self, game: int, folder: Path, cache: Path):
        self.game, self.folder, self.cache = game, Path(folder), Path(cache)
        self.courts: list[Court] = []
        self.load()

    # ---------------------------------------------------------------- the store

    @property
    def _path(self) -> Path:
        return self.folder / "courts.json"

    def load(self) -> None:
        try:
            rows = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            rows = []
        except ValueError as exc:
            raise CourtError(f"{self._path} is damaged: {exc}") from exc
        self.courts = [Court(**r) for r in rows]

    def save(self) -> None:
        used = set().union(*(c.pictures() for c in self.courts)) if self.courts else set()
        if self.courts:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(c) for c in self.courts], indent=1, sort_keys=True),
                           encoding="utf-8")
            os.replace(tmp, self._path)
        else:
            self._path.unlink(missing_ok=True)
        for file in self.folder.glob("*.png"):
            if file.stem not in used:
                file.unlink(missing_ok=True)

    def __iter__(self):
        return iter(self.courts)

    def __len__(self) -> int:
        return len(self.courts)

    def find(self, stem: str) -> Court:
        for c in self.courts:
            if c.stem == stem:
                return c
        raise CourtError(f"no court {stem}")

    def new(self, name: str, base: str, edit: dict | None = None, snow: bool = False,
            number: int = 0) -> Court:
        """A court with a free number and file name. Not kept until `put`."""
        name = " ".join(name.split())
        if not name:
            raise CourtError("Give the court a name.")
        if len(name) > 40:
            raise CourtError("A court's name can be at most 40 characters.")
        taken = {c.number for c in self.courts}
        if not number or number in taken:
            free = [n for n in range(FIRST[self.game], LAST[self.game] + 1) if n not in taken]
            if not free:
                raise CourtError("There is no room for another court.")
            number = free[0]
        letters = re.sub(r"[^A-Za-z]", "", name)[:24] or "Court"
        # The number, in letters: Unreal keeps digits at a name's end apart.
        tag = "".join(chr(65 + int(d)) for d in f"{number:03d}")
        return Court(f"Arena_{letters}_{tag}", name, number, base, dict(edit or {}), snow)

    def put(self, court: Court) -> None:
        for k, c in enumerate(self.courts):
            if c.stem == court.stem:
                self.courts[k] = court
                break
        else:
            self.courts.append(court)
        self.save()

    def remove(self, stem: str) -> Court:
        court = self.find(stem)
        self.courts.remove(court)
        self.save()
        return court

    # -------------------------------------------------------------- own pictures

    def add_picture(self, image: Image.Image) -> str:
        image = image.convert("RGBA" if "A" in image.mode or image.mode == "P" else "RGB")
        image.thumbnail((MAX_PICTURE, MAX_PICTURE), Image.LANCZOS)
        out = io.BytesIO()
        image.save(out, "PNG")
        digest = hashlib.sha1(out.getvalue()).hexdigest()
        self.folder.mkdir(parents=True, exist_ok=True)
        (self.folder / f"{digest}.png").write_bytes(out.getvalue())
        return digest

    def picture(self, digest: str) -> Image.Image:
        if not re.fullmatch(r"[0-9a-f]{40}", digest):
            raise CourtError("not a picture of this app")
        try:
            with Image.open(self.folder / f"{digest}.png") as image:
                return image.copy()
        except OSError as exc:
            raise CourtError(f"A picture this court uses cannot be read: {exc}") from exc

    def painter(self, games: Games, court: Court) -> courtedit.Painter:
        return courtedit.Painter(games.sources[2], {d: self.picture(d) for d in court.pictures()})

    # ------------------------------------------------------------------ building

    def design(self, court: Court, games: Games, size: int = 1024, progress=None,
               look: bool = True) -> courtkit.Design:
        """What the court looks like. With `look`, the models it borrows from the
        game are filled in, for the preview and the card."""
        design = games.design(games.base(court.base), progress)
        self._edit(design, court, self.painter(games, court), size)
        design.snow = design.snow or court.snow
        return games.look(design) if look else design

    @staticmethod
    def _edit(design: courtkit.Design, court: Court, painter, size: int) -> None:
        courtedit.apply(design, court.edit, painter, size)
        if court.edit.get(courtedit.CROWD) and seats(court.base):
            courtedit.add_stands(design)

    def _key(self, court: Court) -> str:
        blob = json.dumps([VERSION, self.game, asdict(court)], sort_keys=True)
        return hashlib.sha1(blob.encode()).hexdigest()

    def _cached(self, court: Court) -> Path:
        return self.cache / f"{self._key(court)}.zip"

    def owns(self, name: str) -> bool:
        """Whether a file of the override pak belongs to one of these courts."""
        name = "/" + name                       # PG2's names start at its content folder
        for c in self.courts:
            if f"/Maps/{c.stem.removeprefix('Arena_')}/" in name or f"/{c.stem}." in name:
                return True
        return False

    def arenas(self) -> list[str]:
        """The file each court of PG1 is listed by, as named in the pak."""
        return [courtwrite.pg1_file(courtlist.PG1_DIR + c.stem) for c in self.courts]

    def keep(self, court: Court, games: Games | None = None, progress=None) -> None:
        """Build a court, then keep it: one that cannot be built is not kept."""
        self.files(court, games, progress)
        self.put(court)
        self.tidy()

    def clear(self) -> int:
        count = len(self.courts)
        self.courts = []
        self.save()
        return count

    def ready(self, court: Court) -> bool:
        return self._cached(court).is_file()

    def files(self, court: Court, games: Games | None = None, progress=None) -> dict[str, bytes]:
        """The court's packages: pak paths for PG1, content paths for PG2."""
        path = self._cached(court)
        if path.is_file():
            try:
                with zipfile.ZipFile(path) as z:
                    return {n: z.read(n) for n in z.namelist()}
            except (OSError, zipfile.BadZipFile):
                path.unlink(missing_ok=True)
        files = self._build(court, games or Games.open(), progress)
        self.cache.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
            for name, data in files.items():
                z.writestr(name, data)
        os.replace(tmp, path)
        return files

    def _build(self, court: Court, games: Games, progress) -> dict[str, bytes]:
        source, base = games.source(self.game), games.base(court.base)
        painter = self.painter(games, court)
        whole = self.design(court, games, 4096, progress, look=False)
        picture = courtbuild.portrait(games.look(whole))
        donor, keep, design = None, False, whole
        if base.game == self.game and base.blueprint:
            plain = courtbuild.PG1_DONOR if self.game == 1 else courtbuild.PG2_DONOR
            donor = courtbuild.Donor(base.blueprint, base.main, plain.lighting, plain.snow)
            keep = True
            design = courtkit.Design(snow=court.snow)
            self._edit(design, court, painter, 4096)
        extra = {} if self.game == 1 else {"hoop": courtedit.hoop_of(court.edit, painter),
                                           "crowd": courtedit.crowd_of(court.edit, painter) if seats(court.base) else ""}
        listed = courtlist.NewCourt(court.stem, court.name, court.number)
        return courtbuild.build(source, design, listed, picture, progress, donor, keep, **extra)

    def add_to(self, files: dict[str, bytes], read, games: Games | None = None) -> None:
        """Put every court, and the game's longer court list, into a pak's files.

        `read(name)` gives a shipped file; `files` may hold an edited list."""
        if not self.courts:
            return
        if games is None and not all(self.ready(c) for c in self.courts):
            games = Games.open()
        for court in self.courts:
            files.update(self.files(court, games))
        if self.game == 1:
            name = courtlist.PG1_LIST
            files[name] = courtlist.pg1_add(files.get(name) or read(name),
                                            [courtlist.PG1_DIR + c.stem for c in self.courts])
            return
        names = [courtlist.PG2_LIST + e for e in (".uasset", ".uexp")]
        pair = tuple(files.get(n) or read(n) for n in names)
        files.update(zip(names, courtlist.pg2_add(
            pair, [courtlist.PG2_DIR + c.stem for c in self.courts])))

    def tidy(self, keep: int = 12) -> None:
        """Forget old builds. Those in use stay."""
        used = {self._cached(c).name for c in self.courts}
        spare = sorted((p for p in self.cache.glob("*.zip") if p.name not in used),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for path in spare[keep:]:
            path.unlink(missing_ok=True)

    # ------------------------------------------------------------------- sharing

    def share(self, court: Court, path: str | os.PathLike) -> None:
        """One file with the recipe and its pictures, and nothing of the games'."""
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("court.json", json.dumps(
                {"version": 1, "name": court.name, "base": court.base, "edit": court.edit,
                 "snow": court.snow}, indent=1))
            for digest in sorted(court.pictures()):
                z.write(self.folder / f"{digest}.png", f"{digest}.png")

    def shared(self, path: str | os.PathLike) -> Court:
        """A court from such a file, as a new one of this game. Not kept until `put`."""
        try:
            with zipfile.ZipFile(path) as z:
                if sum(i.file_size for i in z.infolist()) > MAX_SHARED:
                    raise CourtError("This court file is too large.")
                row = json.loads(z.read("court.json"))
                edit = check_edit(row.get("edit"))
                court = self.new(str(row["name"]), str(row["base"]), edit, bool(row.get("snow")))
                for pick in edit.values():
                    if "picture" in pick:
                        image = Image.open(io.BytesIO(z.read(pick["picture"] + ".png")))
                        pick["picture"] = self.add_picture(image)
                court.edit = edit
                return court
        except (OSError, zipfile.BadZipFile, KeyError, TypeError, AttributeError,
                json.JSONDecodeError) as exc:
            raise CourtError(f"This is not a court file: {exc}") from exc


def check_edit(edit) -> dict:
    """An edit from outside, with only what `courtedit` knows."""
    out = {}
    for choice, pick in (edit or {}).items():
        if choice not in courtedit.CHOICES or not isinstance(pick, dict) or len(pick) != 1:
            raise CourtError("This court file holds an edit this version does not know.")
        kind, value = next(iter(pick.items()))
        good = {"piece": r"[A-Za-z]+/\d{3}", "colour": r"#[0-9a-fA-F]{6}", "picture": r"[0-9a-f]{40}"}
        if kind not in good or not re.fullmatch(good[kind], str(value)):
            raise CourtError("This court file holds an edit this version does not know.")
        out[choice] = {kind: value}
    return out
