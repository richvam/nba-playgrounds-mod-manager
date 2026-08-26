"""Index of every mesh in the game paks.

Nothing in a pak says which assets are meshes, so the whole archive has to be
looked at once. Two things keep that cheap. Only the first 64 KB of each asset
is inflated, which reaches the export map even on a 3 MB mesh, and the class
check is a byte scan before it is a parse. One asset in twenty gets read in
full, and the 3 GB of mesh payload in this install is never touched for the
nineteen that do not.

The result is cached beside the texture index and reused until the paks change.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import gamepath, mesh, upackage, upak

HEADER_SCAN_BYTES = 65536
CACHE_VERSION = 2

# Any package holding a mesh names its class in the import table, so a plain
# byte scan rules out the other 95% of the archive before anything is parsed.
_CLASS_MARKERS = tuple(name.encode("utf-8") for name in mesh.MESH_CLASSES)


@dataclass
class MeshEntry:
    asset: str          # full path inside the pak
    name: str           # file name without extension
    folder: str         # containing folder inside the pak
    category: str       # friendly grouping for the UI
    kind: str           # StaticMesh or SkeletalMesh
    vertices: int       # LOD0
    triangles: int      # LOD0
    lods: int
    materials: int
    bones: int
    size: int           # uncompressed .uasset size in bytes

    @property
    def skeletal(self) -> bool:
        return self.kind == mesh.SKELETAL_MESH

    @property
    def kind_label(self) -> str:
        return "Skeletal" if self.skeletal else "Static"


# Path fragment -> display category. First match wins; order matters.
_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("/Characters/Models/Players/", "Player Models"),
    ("/Characters/Models/Bodies/", "Player Bodies"),
    ("/Characters/Models/Outfits/", "Outfits"),
    ("/Characters/Models/Crowd_optimized/", "Crowd"),
    ("/Characters/Models/Crowd/", "Crowd"),
    ("/Characters/Models/Npc/", "Sideline Characters"),
    ("/Characters/", "Characters"),
    ("/Enviroment/Balls/", "Balls"),
    ("/Environment/Balls/", "Balls"),
    ("/Enviroment/Baskets/", "Baskets"),
    ("/Environment/Baskets/", "Baskets"),
    ("/Enviroment/Playgrounds/", "Playgrounds"),
    ("/Environment/Playgrounds/", "Playgrounds"),
    ("/Enviroment/", "Environments"),   # the game's own spelling
    ("/Environment/", "Environments"),
    ("/Effects/", "Effects"),
    ("/Engine/", "Engine"),
)


def categorise(asset: str) -> str:
    haystack = "/" + asset.replace("\\", "/").strip("/")
    for fragment, label in _CATEGORIES:
        if fragment.lower() in haystack.lower():
            return label
    return "Other"


def _cache_path() -> Path:
    return gamepath.app_data_dir() / "mesh_index.json"


def _pak_signature(pak_paths: Iterable[str]) -> list[list]:
    sig = []
    for p in sorted(pak_paths):
        st = os.stat(p)
        sig.append([os.path.basename(p), st.st_size, int(st.st_mtime)])
    return sig


def load_cached(pak_paths: Iterable[str]) -> list[MeshEntry] | None:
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
        return [MeshEntry(**row) for row in blob["meshes"]]
    except (KeyError, TypeError):
        return None


def save_cache(pak_paths: Iterable[str], meshes: list[MeshEntry]) -> None:
    blob = {
        "version": CACHE_VERSION,
        "paks": _pak_signature(pak_paths),
        "meshes": [asdict(m) for m in meshes],
    }
    tmp = _cache_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(blob), encoding="utf-8")
    os.replace(tmp, _cache_path())


def describe(data: bytes, asset: str, size: int) -> MeshEntry | None:
    """Summarise a parsed mesh, or None if the asset is not one."""
    try:
        parsed = mesh.parse_mesh(data, asset)
    except Exception:
        return None
    if not parsed.lods or not parsed.lod.triangle_count:
        return None
    folder, _, filename = asset.rpartition("/")
    return MeshEntry(
        asset=asset,
        name=filename.removesuffix(".uasset"),
        folder=folder,
        category=categorise(asset),
        kind=parsed.kind,
        vertices=parsed.vertex_count,
        triangles=parsed.triangle_count,
        lods=len(parsed.lods),
        materials=len(parsed.materials),
        bones=len(parsed.bones),
        size=size,
    )


def build_index(
    archive: upak.PakArchive,
    progress: Callable[[int, int, int], bool | None] | None = None,
) -> list[MeshEntry]:
    """Scan every .uasset and collect the ones that are cooked meshes.

    `progress(done, total, found)` is called periodically; returning False from
    it aborts the scan and raises KeyboardInterrupt.
    """
    names = sorted(n for n in archive.names() if n.lower().endswith(".uasset"))
    total = len(names)
    meshes: list[MeshEntry] = []

    for i, asset in enumerate(names):
        try:
            head = archive.read(asset, max_bytes=HEADER_SCAN_BYTES)
            if any(marker in head for marker in _CLASS_MARKERS) and _declares_mesh(head):
                entry = describe(archive.read(asset), asset, archive.size_of(asset))
                if entry is not None:
                    meshes.append(entry)
        except Exception:
            pass                        # an asset we cannot read is not a mesh

        if progress is not None and (i % 200 == 0 or i == total - 1):
            if progress(i + 1, total, len(meshes)) is False:
                raise KeyboardInterrupt("mesh index scan cancelled")

    meshes.sort(key=lambda m: m.name.lower())
    return meshes


def _declares_mesh(head: bytes) -> bool:
    """Whether a package's export map declares a mesh export.

    The byte scan that gets us here also matches every package that merely
    mentions a mesh class - a level, a blueprint, an animation - so the export
    map has the final say before the asset is read in full.
    """
    try:
        package = upackage.read_package(head, header_only=True)
    except Exception:
        return False
    return mesh.find_mesh_export(package) is not None


def get_index(
    pak_paths: list[str],
    archive: upak.PakArchive,
    progress: Callable[[int, int, int], bool | None] | None = None,
    force: bool = False,
) -> list[MeshEntry]:
    """Cached index, rebuilding it only when the paks changed."""
    if not force:
        cached = load_cached(pak_paths)
        if cached is not None:
            return cached
    meshes = build_index(archive, progress)
    try:
        save_cache(pak_paths, meshes)
    except OSError:
        pass  # a read-only cache location should not break the app
    return meshes
