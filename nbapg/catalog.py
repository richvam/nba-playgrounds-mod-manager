"""Index of every texture in the game paks.

Building the index only inflates the first 64 KB of each asset - enough to reach
the name table and the texture header - so a full 11 GB install is catalogued
without decompressing any mip payloads. The result is cached and reused until
the paks change.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import gamepath, uasset, upak

HEADER_SCAN_BYTES = 65536
CACHE_VERSION = 3


@dataclass
class TextureEntry:
    asset: str          # full path inside the pak
    name: str           # file name without extension
    folder: str         # containing folder inside the pak
    category: str       # friendly grouping for the UI
    pixel_format: str
    width: int
    height: int
    size: int           # uncompressed .uasset size in bytes

    @property
    def dimensions(self) -> str:
        return f"{self.width}x{self.height}"


# Path fragment -> display category. First match wins; order matters.
_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("/Characters/Models/Players/", "Player Models"),
    ("/UI/Textures/Character_Cards", "Character Cards"),
    ("/UI/Textures/NameCharacters", "Name Plates"),
    ("/UI/Textures/Rounds_Characters", "Round Portraits"),
    ("/UI/Textures/CustumizeBalls", "Ball Skins"),
    ("/UI/Textures/Arena_Cards", "Arena Cards"),
    ("/UI/Textures/TeamLogo", "Team Logos"),
    ("/UI/Textures/Team_Cards", "Team Cards"),
    ("/UI/Textures/Platform_LoadingScreens", "Loading Screens"),
    ("/UI/", "UI"),
    ("/Enviroment/", "Environments"),   # the game's own spelling
    ("/Environment/", "Environments"),
    ("/Characters/", "Characters"),
    ("/Engine/", "Engine"),
)


def _categorise(asset: str) -> str:
    haystack = "/" + asset.replace("\\", "/").strip("/")
    for fragment, label in _CATEGORIES:
        if fragment.lower() in haystack.lower():
            return label
    return "Other"


def _cache_path() -> Path:
    return gamepath.app_data_dir() / "texture_index.json"


def _pak_signature(pak_paths: Iterable[str]) -> list[list]:
    sig = []
    for p in sorted(pak_paths):
        st = os.stat(p)
        sig.append([os.path.basename(p), st.st_size, int(st.st_mtime)])
    return sig


def load_cached(pak_paths: Iterable[str]) -> list[TextureEntry] | None:
    """Return the cached index if it still matches the installed paks."""
    try:
        blob = json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if blob.get("version") != CACHE_VERSION:
        return None
    if blob.get("paks") != _pak_signature(pak_paths):
        return None
    try:
        return [TextureEntry(**row) for row in blob["textures"]]
    except (KeyError, TypeError):
        return None


def save_cache(pak_paths: Iterable[str], textures: list[TextureEntry]) -> None:
    blob = {
        "version": CACHE_VERSION,
        "paks": _pak_signature(pak_paths),
        "textures": [asdict(t) for t in textures],
    }
    tmp = _cache_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(blob), encoding="utf-8")
    os.replace(tmp, _cache_path())


def build_index(
    archive: upak.PakArchive,
    progress: Callable[[int, int, int], bool | None] | None = None,
) -> list[TextureEntry]:
    """Scan every .uasset and collect the ones that are cooked Texture2D assets.

    `progress(done, total, found)` is called periodically; returning False from
    it aborts the scan and raises KeyboardInterrupt.
    """
    names = sorted(n for n in archive.names() if n.lower().endswith(".uasset"))
    total = len(names)
    textures: list[TextureEntry] = []

    for i, asset in enumerate(names):
        try:
            head = archive.read(asset, max_bytes=HEADER_SCAN_BYTES)
            peeked = uasset.peek_texture(head)
        except Exception:
            peeked = None

        if peeked is not None:
            pixel_format, width, height = peeked
            folder, _, filename = asset.rpartition("/")
            textures.append(TextureEntry(
                asset=asset,
                name=filename[:-len(".uasset")],
                folder=folder,
                category=_categorise(asset),
                pixel_format=pixel_format,
                width=width,
                height=height,
                size=archive.size_of(asset),
            ))

        if progress is not None and (i % 200 == 0 or i == total - 1):
            if progress(i + 1, total, len(textures)) is False:
                raise KeyboardInterrupt("index scan cancelled")

    textures.sort(key=lambda t: t.name.lower())
    return textures


def get_index(
    pak_paths: list[str],
    archive: upak.PakArchive,
    progress: Callable[[int, int, int], bool | None] | None = None,
    force: bool = False,
) -> list[TextureEntry]:
    """Cached index, rebuilding it only when the paks changed."""
    if not force:
        cached = load_cached(pak_paths)
        if cached is not None:
            return cached
    textures = build_index(archive, progress)
    try:
        save_cache(pak_paths, textures)
    except OSError:
        pass  # a read-only cache location should not break the app
    return textures
