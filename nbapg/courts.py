"""Which textures and meshes make up each court.

The game's folders do not answer this: New York is built almost entirely from
`Enviroment/Playgrounds/Playgrounds_01`, courts borrow props from one another,
and the arena art lives under `UI/`. So membership is read from the game
itself. Each court is a set of maps under `Maps/<City>/` (`_Env`, `_Main`,
`_Lighting`, ...); following every `/Game/...` package those maps import, and
every package those import in turn, reaches each static mesh, material and
texture the court draws. Players are left out of the walk (they are not part
of a court), and anything every court uses - the hoop, the ball, the shared
sounds - is dropped, so a court's list is what makes it look like itself.

Walking all thirteen courts reads about 4,000 small packages and takes half a
minute, so the result is cached next to the texture index and rebuilt only
when the paks change.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import gamepath, upackage

CACHE_VERSION = 4
CONTENT = "NBAPlaygrounds/Content/"
MAPS = CONTENT + "Maps/"
# Arena art: the map cards, the newer card set and the tournament reward art.
ARENA_ART = tuple(CONTENT + f"UI/Textures/{d}/"
                  for d in ("Arena_Cards", "Arena_Cards_V2", "Arenas_Rewards"))
# Never part of a court, however a map reaches them.
_SKIP = (CONTENT + "Characters/",)


@dataclass(frozen=True)
class Court:
    name: str          # what the UI shows
    folder: str        # its folder under Maps/
    cards: tuple[str, ...]   # the stems its arena-card textures use


# The 13 courts, in the campaign's order. Card stems keep the game's spellings.
COURTS: tuple[Court, ...] = (
    Court("New York", "NewYork", ("NewYork",)),
    Court("Tokyo", "Tokyo", ("Tokio", "Tokyo")),
    Court("Paris", "Paris", ("Paris",)),
    Court("Shanghai", "Shanghai", ("Shangai",)),
    Court("London", "London", ("London",)),
    Court("Las Vegas", "LasVegas", ("LasVegas",)),
    Court("Seattle", "Seattle", ("Seatle",)),
    Court("Venice Beach", "VeniceBeach", ("VeniceBeach",)),
    Court("Chicago", "Chicago", ("Chicago",)),
    Court("Madrid", "Spain", ("Madrid",)),
    Court("Rio de Janeiro", "Rio", ("Rio",)),
    Court("Toronto", "Toronto", ("Toront",)),
    Court("Miami", "Miami", ("Miami",)),
)
COURT_NAMES = tuple(c.name for c in COURTS)


def _package_imports(data: bytes) -> list[str]:
    package = upackage.read_package(data)
    out = []
    for imp in package.imports:
        if package.name_text(imp.class_name[0]) == "Package":
            name = package.name_text(imp.object_name[0])
            if name.startswith("/Game/"):
                out.append(name)
    return out


def walk(names: Iterable[str], read: Callable[[str], bytes],
         progress: Callable[[int, int], None] | None = None) -> dict[str, list[str]]:
    """court name -> sorted pak paths of the packages only it (or some) use."""
    names = list(names)
    lower = {n.lower(): n for n in names}

    def asset_of(package: str) -> str | None:
        base = (CONTENT + package.removeprefix("/Game/")).lower()
        return lower.get(base + ".uasset") or lower.get(base + ".umap")

    imports: dict[str, list[str]] = {}

    def deps(asset: str) -> list[str]:
        if asset not in imports:
            try:
                imports[asset] = _package_imports(read(asset))
            except Exception:
                imports[asset] = []
        return imports[asset]

    found: dict[str, set[str]] = {}
    for i, court in enumerate(COURTS):
        start = [n for n in names
                 if n.startswith(f"{MAPS}{court.folder}/") and n.endswith(".umap")]
        seen: set[str] = set()
        stack = list(start)
        while stack:
            asset = stack.pop()
            if asset in seen:
                continue
            seen.add(asset)
            for package in deps(asset):
                target = asset_of(package)
                if target and target not in seen and not target.startswith(_SKIP):
                    stack.append(target)
        # Every map reaches all thirteen courts' cards through a shared menu
        # widget, so the walk's cards say nothing; each court's own are added
        # by name below.
        found[court.name] = {a for a in seen if not a.startswith(ARENA_ART)}
        if progress is not None:
            progress(i + 1, len(COURTS))

    everywhere = set.intersection(*found.values()) if found else set()
    out = {}
    for court in COURTS:
        stems = tuple(f"{p}{c}" for c in court.cards for p in ("Arena_", "Card_Arena_"))
        cards = {n for n in names
                 if n.startswith(ARENA_ART) and n.rsplit("/", 1)[-1].startswith(stems)}
        out[court.name] = sorted((found[court.name] - everywhere) | cards)
    return out


# --------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------

def _cache_path() -> Path:
    return gamepath.app_data_dir() / "court_index.json"


def _signature(pak_paths: Iterable[str]) -> list[list]:
    sig = []
    for p in sorted(pak_paths):
        st = os.stat(p)
        sig.append([os.path.basename(p), st.st_size, int(st.st_mtime)])
    return sig


def get_index(pak_paths: list[str], archive, progress=None,
              force: bool = False) -> dict[str, list[str]]:
    """Cached court membership, rebuilt only when the paks change."""
    sig = _signature(pak_paths)
    if not force:
        try:
            blob = json.loads(_cache_path().read_text(encoding="utf-8"))
            if blob.get("version") == CACHE_VERSION and blob.get("paks") == sig:
                return blob["courts"]
        except (OSError, ValueError, KeyError):
            pass
    courts = walk(archive.names(), archive.read, progress)
    try:
        tmp = _cache_path().with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": CACHE_VERSION, "paks": sig, "courts": courts}),
                       encoding="utf-8")
        os.replace(tmp, _cache_path())
    except OSError:
        pass
    return courts


def courts_of(index: dict[str, list[str]]) -> dict[str, list[str]]:
    """asset -> the courts it belongs to."""
    out: dict[str, list[str]] = {}
    for court, assets in index.items():
        for asset in assets:
            out.setdefault(asset, []).append(court)
    return out
