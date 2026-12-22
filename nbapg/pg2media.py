"""What the PG2 sound and mesh code share: finding assets by class, stepping
over tagged properties, and writing an export back at a different size.

`pg2.read_package_420` wants the `.uexp` as well, because it checks that every
export lies inside the data. Finding out *what* an asset is only needs the
`.uasset`, which in a split package is nothing but tables, so `header_of` reads
those alone. That is what makes listing every sound and mesh quick.
"""

from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass
from pathlib import Path

from . import pg2, pg2pkg, upackage


@dataclass
class Header420:
    """The tables of a `.uasset`."""
    names: list[str]
    imports: list[tuple[int, int, int]]          # (outer, name index, name number)
    exports: list[tuple[int, int, int, int, int]]  # (class, name, number, size, offset)
    total_header_size: int

    def class_of(self, export: int) -> str:
        ref = self.exports[export][0]
        if ref >= 0 or -ref - 1 >= len(self.imports):
            return ""
        index = self.imports[-ref - 1][1]
        return self.names[index] if 0 <= index < len(self.names) else ""


def header_of(uasset: bytes) -> Header420:
    if len(uasset) < 64 or struct.unpack_from("<I", uasset, 0)[0] != pg2.PACKAGE_FILE_TAG:
        raise pg2.PG2Error("not an Unreal package")
    c = pg2._Cur(uasset, 4)
    legacy = c.i32()
    if legacy > -7:
        raise pg2.PG2Error(f"legacy version {legacy} is older than UE 4.20 packages")
    c.skip(12)                                 # UE3, UE4 and licensee versions
    c.skip(20 * c.i32())                       # custom versions
    total = c.i32()
    c.fstring()
    c.u32()                                    # package flags
    name_count, name_offset = c.i32(), c.i32()
    c.skip(8)                                  # gatherable text
    export_count, export_offset = c.i32(), c.i32()
    import_count, import_offset = c.i32(), c.i32()
    c.skip(4 * 5 + 16)                         # depends .. thumbnails, guid
    c.skip(8 * c.i32())                        # generations
    for _ in range(2):
        c.skip(10)
        c.fstring()
    c.u32()
    c.skip(16 * c.i32())
    c.u32()                                    # package source
    for _ in range(c.i32()):
        c.fstring()
    c.skip(4 + 8 + 4)                          # registry, bulk data, world tile
    c.skip(4 * c.i32())
    c.skip(8)                                  # preload dependencies
    if c.p != name_offset:
        raise pg2.PG2Error("unexpected package summary")

    names, q = [], name_offset
    for _ in range(name_count):
        text, used = upackage.decode_fstring(uasset, q)
        q += used + 4
        names.append(text)
    imports = [struct.unpack_from("<iii", uasset,
                                  import_offset + i * pg2.IMPORT_ENTRY_SIZE + 16)
               for i in range(import_count)]
    exports = []
    for i in range(export_count):
        at = export_offset + i * pg2.EXPORT_ENTRY_SIZE_420
        cls = struct.unpack_from("<i", uasset, at)[0]
        name, number = struct.unpack_from("<ii", uasset, at + 16)
        size, offset = struct.unpack_from("<qq", uasset, at + 28)
        exports.append((cls, name, number, size, offset))
    return Header420(names, imports, exports, total)


def find_export(uasset: bytes, classes: tuple[str, ...]) -> tuple[int, str] | None:
    """Index and class of the first export of one of `classes`."""
    if not any(name.encode() in uasset for name in classes):
        return None
    try:
        header = header_of(uasset)
    except (pg2.PG2Error, struct.error):
        return None
    for i in range(len(header.exports)):
        kind = header.class_of(i)
        if kind in classes:
            return i, kind
    return None


def paths_of_class(archive: pg2.PG2Archive, classes: tuple[str, ...]) -> list[str]:
    """Content paths (no extension) of every package holding such an export."""
    names = [rel for rel in archive.files if rel.endswith(".uasset")]
    # In disk order, so the scan reads each pak front to back.
    names.sort(key=lambda rel: (archive.files[rel][0], archive.files[rel][1].offset))
    return sorted(rel.removesuffix(".uasset") for rel in names
                  if find_export(archive.read_file(rel), classes))


@dataclass
class Tag:
    name: str
    type: str
    struct: str              # struct name of a StructProperty, else ""
    value_at: int
    size: int


_TAG_EXTRA = {"StructProperty": 24, "BoolProperty": 1, "ByteProperty": 8,
              "EnumProperty": 8, "ArrayProperty": 8, "SetProperty": 8,
              "MapProperty": 16}


def walk_tags(names: list[str], blob: bytes, at: int = 0) -> tuple[list[Tag], int]:
    """A tagged property list's entries, and the offset just past its "None".

    Values are stepped over by their recorded size, never interpreted, so a
    struct this app does not know cannot derail the walk.
    """
    def name(where: int) -> str:
        index = struct.unpack_from("<i", blob, where)[0]
        if not 0 <= index < len(names):
            raise pg2.PG2Error("the export's property list did not parse")
        return names[index]

    tags = []
    while True:
        key = name(at)
        if key == "None":
            return tags, at + 8
        kind = name(at + 8)
        size = struct.unpack_from("<i", blob, at + 16)[0]
        at += 24
        inner = name(at) if kind == "StructProperty" else ""
        at += _TAG_EXTRA.get(kind, 0)
        at += 17 if blob[at] else 1
        tags.append(Tag(key, kind, inner, at, size))
        at += size


def rebuild(uasset: bytes, uexp: bytes, export_index: int, blob: bytes,
            inline_bulk: list[tuple[int, int]] = ()) -> tuple[bytes, bytes]:
    """Swap one export's payload for `blob`, of any size: new (.uasset, .uexp).

    `inline_bulk` lists the file offsets `blob` itself contains, as (position,
    target) within the blob. Everything else that moves with the size, a
    `.ubulk` offset in another export included, is `pg2pkg`'s work.
    """
    package = pg2pkg.Package.from_parts(uasset, uexp)
    package.set_raw_payload(export_index, blob, list(inline_bulk))
    return package.to_parts()


def read_split(archive: pg2.PG2Archive, path: str) -> tuple[bytes, bytes, bytes]:
    """The shipped (.uasset, .uexp, .ubulk) of a content path."""
    if not archive.has(path):
        raise pg2.PG2Error(f"{path} is not in the PG2 paks")
    return tuple(archive.read_file(path + ext) if path + ext in archive.files else b""
                 for ext in (".uasset", ".uexp", ".ubulk"))


# --------------------------------------------------------------------------
# index cache
# --------------------------------------------------------------------------

def _signature(archive: pg2.PG2Archive) -> list[list]:
    return [[os.path.basename(p), os.stat(p).st_size, int(os.stat(p).st_mtime)]
            for p in archive.pak_paths]


def load_cache(cache: Path, version: int, archive: pg2.PG2Archive) -> list[dict] | None:
    try:
        blob = json.loads(Path(cache).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if blob.get("version") != version or blob.get("paks") != _signature(archive):
        return None
    return blob.get("rows")


def save_cache(cache: Path, version: int, archive: pg2.PG2Archive, rows: list[dict]) -> None:
    cache = Path(cache)
    tmp = cache.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({"version": version, "paks": _signature(archive),
                                   "rows": rows}), encoding="utf-8")
        os.replace(tmp, cache)
    except OSError:
        pass                    # a read-only cache folder should not break the app
