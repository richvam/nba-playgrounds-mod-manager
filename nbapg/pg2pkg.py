"""Rewriting NBA Playgrounds 2 (UE 4.20) packages, and packing them for the game.

`pg2` reads PG2; this module is the write half. Three parts:

* **`Package`** - a cooked `.uasset` / `.uexp` pair that can be edited and put
  back together. Written out unedited it is byte-for-byte what was read.
* **Tagged properties** - `Package.properties(export)` parses an export's
  property list into an editable tree (nested structs, arrays, maps); values
  the parser does not understand are carried as raw bytes.
* **`write_pak`** - the override pak.

Layout of a cooked 4.20 package, identical in all 39,860 shipped ones:

    .uasset  [summary][names][imports][exports][depends][registry][preload]
    .uexp    [export payloads in export-map order][package tag]

`depends` is one zero int32 per export, `registry` one zero int32, and
`preload` the flat list of package indices the event-driven loader reads: each
export owns four consecutive runs of it (see `DEPENDENCY_KINDS`).

What moves when a payload changes size
--------------------------------------
Offsets are measured as if `.uexp` followed `.uasset`. Besides the export map,
offsets are also buried *inside* payloads, and all of them have to follow:

* a texture's skip offset (end of its platform data);
* a compiled shader map: every shader, and every vertex factory's parameters,
  is preceded by the offset of its end;
* bulk data stored inline (the record holds the payload's own offset);
* bulk data in `.ubulk` (stored minus the summary's BulkDataStartOffset, so it
  changes with *any* change of the package's size).

They are located from their structure (`_scan_fixups`), kept relative to the
export, and recomputed on writing. That is also why merely adding a name must
go through here.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import struct
from dataclasses import dataclass, field

import numpy as np

from . import upackage, upak
from .upackage import decode_fstring, encode_fstring, package_source_of

PACKAGE_FILE_TAG = 0x9E2A83C1
IMPORT_ENTRY_SIZE = 28
EXPORT_ENTRY_SIZE = 104

# Bulk data flags as cooked by PG2: exactly these two combinations occur.
BULK_SEPARATE = 0x0501      # end of file | separate file | force not inline
BULK_INLINE = 0x0048        # single use | force inline

# The four runs of an export's preload dependencies, in file order.
#   serialize_before_serialize  its archetype / super class contents
#   create_before_serialize     every object its properties point at
#   serialize_before_create     its class and template
#   create_before_create        its outer and super
DEPENDENCY_KINDS = ("serialize_before_serialize", "create_before_serialize",
                    "serialize_before_create", "create_before_create")


class PackageError(ValueError):
    pass


# --------------------------------------------------------------------------
# names
# --------------------------------------------------------------------------

def name_hashes(text: str) -> tuple[int, int]:
    """The two hashes a 4.20 name entry carries.

    As `upackage.name_hashes`, except that the case-insensitive one covers both
    bytes of each character of a non-ASCII name and upper-cases only a-z.
    """
    if text.isascii():
        return upackage.name_hashes(text)
    h = 0
    for ch in text:
        c = ord(ch)
        if 97 <= c <= 122:
            c -= 32
        for byte in (c & 0xFF, (c >> 8) & 0xFF):
            h = ((h >> 8) & 0x00FFFFFF) ^ upackage._DEPRECATED_TABLE[(h ^ byte) & 0xFF]
    return h & 0xFFFF, upackage.str_crc32(text) & 0xFFFF


def split_name(text: str) -> tuple[str, int]:
    """FName's own split: "Ball_3" -> ("Ball", 4), "Ball_03" -> ("Ball_03", 0).

    The engine compares names as (base, number), so an entry that should have
    been split and was not never matches anything.
    """
    head, sep, tail = text.rpartition("_")
    if sep and head and tail.isascii() and tail.isdigit() \
            and (tail == "0" or tail[0] != "0") and int(tail) <= 0x7FFFFFFE:
        return head, int(tail) + 1
    return text, 0


def join_name(base: str, number: int) -> str:
    return base if number == 0 else f"{base}_{number - 1}"


# --------------------------------------------------------------------------
# records
# --------------------------------------------------------------------------

@dataclass
class Import:
    class_package: tuple[int, int]
    class_name: tuple[int, int]
    outer_index: int
    object_name: tuple[int, int]

    def to_bytes(self) -> bytes:
        return struct.pack("<iiiiiii", *self.class_package, *self.class_name,
                           self.outer_index, *self.object_name)


@dataclass
class Export:
    class_index: int
    super_index: int
    template_index: int
    outer_index: int
    object_name: tuple[int, int]
    object_flags: int
    serial_size: int          # as read; recomputed on writing
    serial_offset: int
    tail: bytes               # the 40 bytes between the offsets and the dependencies
    dependencies: list[list[int]] = field(default_factory=lambda: [[], [], [], []])


@dataclass
class _Fixup:
    """An offset stored inside a payload.

    kind "local": points at `target`, relative to the start of the same export.
    kind "bulk":  points at `target` within the .ubulk file.
    """
    at: int
    kind: str
    target: int
    width: int = 8


# --------------------------------------------------------------------------
# finding offsets inside payloads
# --------------------------------------------------------------------------

# Shader classes are C++ names, some with a prefix ("ExposureScale...").
_SHADER_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_<>:, ]*$")
_SCAN_CHUNK = 1 << 22
_TEXTURE_CLASSES = ("Texture2D", "TextureCube", "LightMapTexture2D", "ShadowMapTexture2D",
                    "VolumeTexture")


def _int_hits(blob: bytes, predicate, width: int = 8) -> list[tuple[int, int]]:
    """(position, value) of every unaligned integer for which `predicate` holds."""
    out: list[tuple[int, int]] = []
    dtype = "<i8" if width == 8 else "<i4"
    for start in range(0, max(len(blob) - width + 1, 0), _SCAN_CHUNK):
        part = blob[start:start + _SCAN_CHUNK + width - 1]
        for k in range(width):
            n = (len(part) - k) // width
            if n <= 0:
                break
            values = np.frombuffer(part, dtype, n, k).astype(np.int64)
            at = start + k + width * np.arange(n, dtype=np.int64)
            for i in np.flatnonzero(predicate(at, values)):
                out.append((int(at[i]), int(values[i])))
    out.sort()
    return out


def _scan_fixups(pkg: "Package", index: int) -> list[_Fixup]:
    """Every offset inside an export's payload, found from its structure."""
    blob = pkg._payloads[index]
    base = pkg._base[index]
    size = len(blob)
    if size < 20:
        return []
    out: list[_Fixup] = []

    # Separate bulk data: flags, count == size, offset - BulkDataStartOffset.
    needle = struct.pack("<I", BULK_SEPARATE)
    at = blob.find(needle)
    while 0 <= at <= size - 20:
        _, count, disk, offset = struct.unpack_from("<Iiiq", blob, at)
        target = offset + pkg._bulk_base
        if count == disk > 0 and 0 <= target < 1 << 40:
            out.append(_Fixup(at + 12, "bulk", target))
        at = blob.find(needle, at + 1)

    # Inline bulk data: the offset is the address of the byte after it.
    for at, _ in _int_hits(blob, lambda p, v: v == base + p + 8):
        if at < 12:
            continue
        count, disk = struct.unpack_from("<ii", blob, at - 8)
        if count == disk and 0 <= disk <= size - at - 8:
            out.append(_Fixup(at, "local", at + 8))

    kind = pkg.class_of(index)
    if kind in _TEXTURE_CLASSES:
        out += _texture_fixups(pkg, index)
    elif b"VS" in pkg._names_blob() or b"Shader" in pkg._names_blob():
        out += _shader_fixups(pkg, blob, base)
    out.sort(key=lambda f: f.at)
    return out


def _texture_fixups(pkg: "Package", index: int) -> list[_Fixup]:
    out = []
    for at, end, width in pkg.platform_data_spans(index):
        out.append(_Fixup(at + 8, "local", end, width))
    return out


def _shader_fixups(pkg: "Package", blob: bytes, base: int) -> list[_Fixup]:
    """Offsets in a compiled shader map.

    Shaders come as int32 count, then for each: FName type, end offset, body;
    the end is where the next one starts, so a run is only accepted when `count`
    links of it join up. Inside a vertex shader's body the vertex factory
    parameters are guarded the same way: FName factory, uint8 frequency,
    20-byte hash, end offset.

    The offsets are int64, but int32 in materials left over in the base paks
    from an older engine version; whichever width explains more is the right
    one, as a wrong guess does not join up.
    """
    best: list[_Fixup] = []
    for width in (8, 4):
        found = _shader_chains(pkg, blob, base, width)
        if len(found) > len(best):
            best = found
    if best:
        best += _factory_fixups(pkg, blob, base, best[0].width)
    return best


def _shader_chains(pkg: "Package", blob: bytes, base: int, width: int) -> list[_Fixup]:
    size, names = len(blob), pkg.names
    ends: dict[int, int] = {}
    for at, value in _int_hits(
            blob, lambda p, v: (v > base + p + width) & (v <= base + size), width):
        if at < 12:
            continue
        name, number = struct.unpack_from("<ii", blob, at - 8)
        if number == 0 and 0 <= name < len(names) \
                and _SHADER_NAME.match(names[name].text) \
                and not names[name].text.endswith("Parameters"):   # uniform buffer names
            ends[at - 8] = value - base
    out: list[_Fixup] = []
    covered = 0                       # runs never nest
    for start in sorted(ends):
        if start < covered:
            continue
        count = struct.unpack_from("<i", blob, start - 4)[0]
        if not 0 < count <= 65536:
            continue
        chain, at = [], start
        while len(chain) < count and at in ends:
            chain.append(at)
            at = ends[at]
        if len(chain) == count:
            covered = at
            out += [_Fixup(q + 8, "local", ends[q], width) for q in chain]
    return out


def _factory_fixups(pkg: "Package", blob: bytes, base: int, width: int) -> list[_Fixup]:
    out = []
    for i, entry in enumerate(pkg.names):
        if "VertexFactory" not in entry.text or not _SHADER_NAME.match(entry.text):
            continue
        needle = struct.pack("<ii", i, 0)
        q = blob.find(needle)
        while 0 <= q <= len(blob) - 29 - width:
            at = q + 29
            end = struct.unpack_from("<q" if width == 8 else "<i", blob, at)[0] - base
            if blob[q + 8] < 8 and at + width <= end <= len(blob):
                out.append(_Fixup(at, "local", end, width))
            q = blob.find(needle, q + 1)
    return out


# --------------------------------------------------------------------------
# the package
# --------------------------------------------------------------------------

class Package:
    """An editable cooked UE 4.20 package. Build it with `from_parts`."""

    def __init__(self):
        self._summary = b""
        self._fields: dict[str, int] = {}      # summary field -> offset in it
        self.values: dict[str, int] = {}       # the summary as read
        self.names: list[upackage.NameEntry] = []
        self.imports: list[Import] = []
        self.exports: list[Export] = []
        self._middle = b""                     # depends map + registry data
        self._payloads: list[bytes] = []
        self._base: list[int] = []             # address each payload was written for
        self._bulk_base = 0
        self._fixups: dict[int, list[_Fixup]] = {}
        self._trailer = b""
        self._name_index: dict[str, int] = {}
        self._names_cache: bytes | None = None

    # ------------------------------------------------------------ reading

    @classmethod
    def from_parts(cls, uasset: bytes, uexp: bytes) -> "Package":
        """Parse a split package; raises PackageError on any unexpected layout."""
        try:
            return cls._parse(uasset, uexp)
        except (struct.error, IndexError) as exc:
            raise PackageError(f"truncated package: {exc}") from exc

    @classmethod
    def _parse(cls, uasset: bytes, uexp: bytes) -> "Package":
        if len(uasset) < 64 or struct.unpack_from("<I", uasset, 0)[0] != PACKAGE_FILE_TAG:
            raise PackageError("not an Unreal package")
        self = cls()
        c = upackage._Cursor(uasset)
        f, v = self._fields, self.values

        def i32(key: str) -> None:
            f[key] = c.p
            v[key] = c.i32()

        c.u32()
        legacy = c.i32()
        if legacy > -7:
            raise PackageError(f"legacy version {legacy} is older than UE 4.20 packages")
        c.i32(); c.i32(); c.i32()              # UE3 version, UE4 version, licensee
        custom = c.i32()
        if not 0 <= custom <= 4096:
            raise PackageError("implausible custom version count")
        c.skip(custom * 20)
        i32("total_header_size")
        c.fstring()                            # FolderName
        i32("package_flags")
        for key in ("name_count", "name_offset", "gatherable_count", "gatherable_offset",
                    "export_count", "export_offset", "import_count", "import_offset",
                    "depends_offset", "soft_refs_count", "soft_refs_offset",
                    "searchable_names_offset", "thumbnail_offset"):
            i32(key)
        c.skip(16)                             # guid
        v["generation_count"] = c.i32()
        f["generations"] = c.p
        c.skip(8 * max(v["generation_count"], 0))
        for _ in range(2):                     # saved-by / compatible engine version
            c.skip(10)
            c.fstring()
        c.u32()                                # compression flags
        if c.i32():
            raise PackageError("compressed package chunks are not supported")
        i32("package_source")
        for _ in range(c.i32()):
            c.fstring()
        i32("asset_registry_offset")
        f["bulk_data_start_offset"] = c.p
        v["bulk_data_start_offset"] = c.i64()
        i32("world_tile_offset")
        c.skip(4 * c.i32())                    # chunk ids
        i32("preload_count")
        i32("preload_offset")
        if c.p != v["name_offset"]:
            raise PackageError(f"summary ends at {c.p}, names start at {v['name_offset']}")
        self._summary = uasset[:c.p]
        for key in ("gatherable_count", "soft_refs_count", "searchable_names_offset",
                    "thumbnail_offset", "world_tile_offset"):
            if v[key]:
                raise PackageError(f"unexpected {key} in a cooked package")

        q = c.p
        for _ in range(v["name_count"]):
            text, used = decode_fstring(uasset, q)
            self.names.append(upackage.NameEntry(text, uasset[q:q + used + 4]))
            q += used + 4
        if q != v["import_offset"]:
            raise PackageError("the import map does not follow the names")
        for _ in range(v["import_count"]):
            r = struct.unpack_from("<7i", uasset, q)
            self.imports.append(Import(r[0:2], r[2:4], r[4], r[5:7]))
            q += IMPORT_ENTRY_SIZE
        if q != v["export_offset"]:
            raise PackageError("the export map does not follow the imports")

        header = v["total_header_size"]
        if header != len(uasset):
            raise PackageError("the header size is not the .uasset size")
        count = v["export_count"]
        preload_end = v["preload_offset"] + 4 * v["preload_count"]
        if v["preload_count"] < 0 or preload_end != header:
            raise PackageError("the preload dependencies do not end the header")
        preload = struct.unpack_from(f"<{v['preload_count']}i", uasset, v["preload_offset"])
        cursor, used = header, 0
        for _ in range(count):
            r = struct.unpack_from("<6iIqq", uasset, q)
            first, *runs = struct.unpack_from("<5i", uasset, q + 84)
            deps: list[list[int]] = []
            if first >= 0:
                if first != used or min(runs) < 0:
                    raise PackageError("preload dependencies are not in export order")
                for n in runs:
                    deps.append(list(preload[used:used + n]))
                    used += n
            elif any(runs):
                raise PackageError("preload counts without a first dependency")
            else:
                deps = [[], [], [], []]
            e = Export(r[0], r[1], r[2], r[3], r[4:6], r[6], r[7], r[8],
                       uasset[q + 44:q + 84], deps)
            if e.serial_offset != cursor or e.serial_size < 0:
                raise PackageError("export payloads do not tile the .uexp")
            self.exports.append(e)
            start = cursor - header
            self._payloads.append(uexp[start:start + e.serial_size])
            self._base.append(cursor)
            cursor += e.serial_size
            q += EXPORT_ENTRY_SIZE
        if used != len(preload):
            raise PackageError("unowned preload dependencies")
        if q != v["depends_offset"] or v["asset_registry_offset"] != q + 4 * count:
            raise PackageError("unexpected depends map or asset registry position")
        self._middle = uasset[q:v["preload_offset"]]
        if cursor != v["bulk_data_start_offset"] or cursor - header > len(uexp):
            raise PackageError("BulkDataStartOffset is not the end of the payloads")
        self._bulk_base = cursor
        self._trailer = uexp[cursor - header:]
        if self._trailer != struct.pack("<I", PACKAGE_FILE_TAG):
            raise PackageError("the .uexp does not end with the package tag")
        return self

    # -------------------------------------------------------------- names

    def _names_blob(self) -> bytes:
        if self._names_cache is None:
            self._names_cache = "\n".join(n.text for n in self.names).encode("utf-8")
        return self._names_cache

    def name_list(self) -> list[str]:
        return [n.text for n in self.names]

    def find_name(self, text: str) -> int:
        """Index of a name-table entry with exactly this text, or -1."""
        if not self._name_index:
            for i, n in enumerate(self.names):
                self._name_index.setdefault(n.text, i)
        return self._name_index.get(text, -1)

    def add_name(self, text: str) -> int:
        """Index of the entry `text`, appended if missing. No number splitting."""
        found = self.find_name(text)
        if found >= 0:
            return found
        raw = encode_fstring(text) + struct.pack("<HH", *name_hashes(text))
        self.names.append(upackage.NameEntry(text, raw))
        self._names_cache = None
        self._name_index[text] = len(self.names) - 1
        return len(self.names) - 1

    def fname(self, text: str) -> tuple[int, int]:
        """(index, number) for any name, splitting a numeric suffix as UE does."""
        base, number = split_name(text)
        return self.add_name(base), number

    def fname_bytes(self, text: str) -> bytes:
        return struct.pack("<ii", *self.fname(text))

    def text(self, fname: tuple[int, int]) -> str:
        index, number = fname
        if not 0 <= index < len(self.names):
            raise PackageError(f"name index {index} is out of range")
        return join_name(self.names[index].text, number)

    def rename_name(self, old: str, new: str) -> bool:
        """Change a name-table entry in place, so every use of it follows."""
        index = self.find_name(old)
        if index < 0:
            return False
        if old == new:
            return True
        if split_name(new)[1]:
            raise PackageError(f"{new!r} ends in a number UE stores separately; "
                               "choose a name that does not end in _<number>")
        if self.find_name(new) >= 0:
            raise PackageError(f"{new!r} is already a name in this package")
        self.names[index] = upackage.NameEntry(
            new, encode_fstring(new) + struct.pack("<HH", *name_hashes(new)))
        self._name_index.clear()
        self._names_cache = None
        return True

    # ---------------------------------------------------- imports, exports

    def object_name(self, package_index: int) -> str:
        """Name of the object a package index refers to ("" for null)."""
        if package_index < 0:
            return self.text(self.imports[-package_index - 1].object_name)
        if package_index > 0:
            return self.text(self.exports[package_index - 1].object_name)
        return ""

    def object_path(self, package_index: int) -> str:
        """Full path of an import, "/Game/A/B.B_C", or an export's name."""
        if package_index >= 0:
            return self.object_name(package_index)
        parts = []
        while package_index < 0:
            entry = self.imports[-package_index - 1]
            parts.append(self.text(entry.object_name))
            package_index = entry.outer_index
        parts.reverse()
        return parts[0] if len(parts) == 1 else parts[0] + "." + ":".join(parts[1:])

    def class_of(self, export: int) -> str:
        return self.object_name(self.exports[export].class_index)

    def export_name(self, export: int) -> str:
        return self.text(self.exports[export].object_name)

    def find_export(self, name: str | None = None, class_name: str | None = None) -> int:
        """Index of the first export matching name and/or class, or -1."""
        for i in range(len(self.exports)):
            if (name is None or self.export_name(i) == name) \
                    and (class_name is None or self.class_of(i) == class_name):
                return i
        return -1

    def default_object(self) -> int:
        """Index of the `Default__..._C` export of a blueprint, or -1."""
        for i in range(len(self.exports)):
            if self.export_name(i).startswith("Default__"):
                return i
        return -1

    def add_import(self, class_package: str, class_name: str, outer_index: int,
                   object_name: str) -> int:
        """Package index (negative) of an import, appended if missing."""
        entry = Import(self.fname(class_package), self.fname(class_name), outer_index,
                       self.fname(object_name))
        for i, existing in enumerate(self.imports):
            if existing == entry:
                return -(i + 1)
        self.imports.append(entry)
        return -len(self.imports)

    def import_object(self, path: str, class_name: str,
                      class_package: str = "/Script/Engine") -> int:
        """Import "/Game/Dir/Asset.Object" (or "/Game/Dir/Asset") and its package."""
        package, _, name = path.partition(".")
        outer = self.add_import("/Script/CoreUObject", "Package", 0, package)
        return self.add_import(class_package, class_name, outer,
                               name or package.rsplit("/", 1)[-1])

    def add_dependency(self, export: int, package_index: int,
                       kind: str = "create_before_serialize") -> None:
        """Have the loader create `package_index` before `export` reads it.

        PG2 uses the event-driven loader: a payload that refers to an object
        missing from its export's preload dependencies reads it as null, or
        stops the game. Property edits do this by themselves.
        """
        deps = self.exports[export].dependencies
        if package_index and package_index != export + 1 \
                and not any(package_index in run for run in deps[:2]):
            deps[DEPENDENCY_KINDS.index(kind)].append(package_index)

    # ----------------------------------------------------------- payloads

    def payload(self, export: int) -> bytes:
        """An export's bytes. Offsets inside it are those of the original file."""
        return self._payloads[export]

    def fixups(self, export: int) -> list[_Fixup]:
        if export not in self._fixups:
            self._fixups[export] = _scan_fixups(self, export)
        return self._fixups[export]

    def splice(self, export: int, start: int, end: int, data: bytes) -> None:
        """Replace payload[start:end]; offsets outside the span keep working.

        An offset stored inside the replaced span is dropped - `data` is written
        exactly as given.
        """
        blob = self._payloads[export]
        if not 0 <= start <= end <= len(blob):
            raise PackageError("splice outside the payload")
        delta = len(data) - (end - start)
        kept = []
        for f in self.fixups(export):
            if f.at + f.width > start and f.at < end:
                continue
            at = f.at + delta if f.at >= end else f.at
            target = f.target
            if f.kind == "local" and target >= end and target > start:
                target += delta
            elif f.kind == "local" and start < target < end:
                raise PackageError("splice removes the target of an internal offset")
            kept.append(_Fixup(at, f.kind, target, f.width))
        self._fixups[export] = kept
        self._payloads[export] = blob[:start] + bytes(data) + blob[end:]

    def overwrite(self, export: int, patches: list[tuple[int, bytes]]) -> None:
        """Overwrite bytes in place, size unchanged: [(position, data)].

        Cheap for bulk payloads. The patches must not touch stored offsets.
        """
        if not patches:
            return
        blob = bytearray(self._payloads[export])
        for at, data in patches:
            if at < 0 or at + len(data) > len(blob):
                raise PackageError("patch outside the payload")
            blob[at:at + len(data)] = data
        self._payloads[export] = bytes(blob)

    def replace_payload(self, export: int, data: bytes) -> None:
        """Swap a whole payload for an edited copy of it, of any size.

        The unchanged head and tail are recognised and keep their offsets. If
        the changed part contained offsets they can no longer be maintained,
        which is an error rather than a corrupt package; use `splice` or
        `set_raw_payload` for that.
        """
        old = self._payloads[export]
        if old == data:
            return
        limit = min(len(old), len(data))
        head = _common_prefix(old, data, limit)
        tail = _common_prefix(old[::-1], data[::-1], limit - head)
        end = len(old) - tail
        lost = [f for f in self.fixups(export) if f.at + f.width > head and f.at < end]
        if lost:
            raise PackageError(f"the edit overwrites {len(lost)} internal offset(s), "
                               f"the first at {lost[0].at}")
        self.splice(export, head, end, data[head:len(data) - tail])

    def set_raw_payload(self, export: int, data: bytes,
                        local_offsets: list[tuple[int, int]] = (),
                        bulk_offsets: list[tuple[int, int]] = ()) -> None:
        """Set a freshly built payload, stating every offset it contains.

        Each entry is (position of the int64, target): targets of
        `local_offsets` count from the payload's start, those of `bulk_offsets`
        from the start of the .ubulk file.
        """
        self._payloads[export] = bytes(data)
        self._fixups[export] = sorted(
            [_Fixup(a, "local", t) for a, t in local_offsets]
            + [_Fixup(a, "bulk", t) for a, t in bulk_offsets], key=lambda f: f.at)

    def platform_data_spans(self, export: int) -> list[tuple[int, int, int]]:
        """Cooked platform data of a texture: [(start, end, skip width)].

        `start` is the pixel-format FName. The skip offset after it is an int64,
        but an int32 in 202 older textures of the base paks.
        """
        blob, base = self._payloads[export], self._base[export]
        at = property_list_end(self, export)
        # object guid flag (0), two strip-flag pairs, bCooked
        if struct.unpack_from("<i", blob, at)[0] != 0 \
                or struct.unpack_from("<i", blob, at + 8)[0] != 1:
            raise PackageError("not cooked texture data")
        at += 12
        out = []
        known = {f.at: f for f in self._fixups.get(export, ())}
        while True:
            index, number = struct.unpack_from("<ii", blob, at)
            name = self.text((index, number))
            if name == "None":
                return out
            if not name.startswith("PF_"):
                raise PackageError(f"unexpected pixel format name {name!r}")
            if at + 8 in known:
                f = known[at + 8]
                end, width = f.target, f.width
            else:
                for width, fmt in ((8, "<q"), (4, "<i")):
                    end = struct.unpack_from(fmt, blob, at + 8)[0] - base
                    if at + 16 < end <= len(blob) - 8:
                        break
                else:
                    raise PackageError("implausible texture skip offset")
            out.append((at, end, width))
            at = end

    # ------------------------------------------------- renaming and cloning

    def rename_package(self, old_path: str, new_path: str) -> None:
        """Turn this into the package `new_path` ("/Game/Dir/Name").

        Renames the package, its main asset, the blueprint class and default
        object derived from it, soft paths pointing at itself, and re-stamps
        the summary's file-name checksum.
        """
        old, new = old_path.rsplit("/", 1)[-1], new_path.rsplit("/", 1)[-1]
        if split_name(old)[1]:
            raise PackageError(f"{old!r} ends in _<number>; its base name may be shared, "
                               "so it cannot be renamed safely")
        renames = {old_path: new_path, old: new}
        for suffix in ("_C",):
            renames[old + suffix] = new + suffix
            renames["Default__" + old + suffix] = "Default__" + new + suffix
            renames[f"{old_path}.{old}{suffix}"] = f"{new_path}.{new}{suffix}"
        renames[f"{old_path}.{old}"] = f"{new_path}.{new}"
        # Names are matched without case, as UE does.
        lower = {k.lower(): v for k, v in renames.items()}
        done = 0
        for entry in list(self.names):
            target = lower.get(entry.text.lower())
            if target is not None:
                done += self.rename_name(entry.text, target)
        if not done:
            raise PackageError(f"nothing in this package is named {old!r}")
        self.set_package_source(new)

    def replace_path(self, old: str, new: str) -> int:
        """Point references at `old` ("/Game/Dir/Name") to `new` instead.

        Covers imports and soft paths, with the object named after the package
        (and its `_C` class). Returns the number of names changed.
        """
        a, b = old.rsplit("/", 1)[-1], new.rsplit("/", 1)[-1]
        done = 0
        for before, after in ((old, new), (f"{old}.{a}", f"{new}.{b}"),
                              (f"{old}.{a}_C", f"{new}.{b}_C")):
            done += self.rename_name(before, after)
        for entry in list(self.imports):
            outer = entry.outer_index
            if outer < 0 and self.object_name(outer) == new:
                name = self.text(entry.object_name)
                if a != b and name in (a, a + "_C"):
                    entry.object_name = self.fname(b + name[len(a):])
                    done += 1
        return done

    def set_package_source(self, stem: str) -> None:
        """Summary checksum of the file name, for a package saved as `stem`."""
        self.values["package_source"] = package_source_of(stem)

    # --------------------------------------------------------- properties

    def properties(self, export: int) -> "PropertyList":
        return PropertyList.parse(self, export)

    def set_property(self, export: int, path: str, value, **new) -> None:
        """One-off `properties(export).set(...)` followed by `commit()`."""
        props = self.properties(export)
        props.set(path, value, **new)
        props.commit()

    # ------------------------------------------------------------ writing

    def to_parts(self) -> tuple[bytes, bytes]:
        """(uasset, uexp). Does not change the package; can be called again."""
        names = b"".join(n.raw for n in self.names)
        imports = b"".join(i.to_bytes() for i in self.imports)
        name_offset = len(self._summary)
        import_offset = name_offset + len(names)
        export_offset = import_offset + len(imports)
        depends_offset = export_offset + EXPORT_ENTRY_SIZE * len(self.exports)
        preload_offset = depends_offset + len(self._middle)
        preload: list[int] = []
        for e in self.exports:
            for run in e.dependencies:
                preload += run
        header = preload_offset + 4 * len(preload)
        bulk_start = header + sum(map(len, self._payloads))

        cursor, first = header, 0
        table, body = [], []
        for i, e in enumerate(self.exports):
            blob = self._payloads[i]
            if cursor != self._base[i] or bulk_start != self._bulk_base or i in self._fixups:
                blob = self._relocated(i, cursor, bulk_start)
            runs = [len(r) for r in e.dependencies]
            total = sum(runs)
            table.append(struct.pack("<6iIqq", e.class_index, e.super_index, e.template_index,
                                     e.outer_index, *e.object_name, e.object_flags,
                                     len(blob), cursor)
                         + e.tail + struct.pack("<5i", first if total else -1, *runs))
            body.append(blob)
            cursor += len(blob)
            first += total

        summary = bytearray(self._summary)

        def poke(key: str, value: int, fmt: str = "<i") -> None:
            struct.pack_into(fmt, summary, self._fields[key], value)

        poke("total_header_size", header)
        poke("package_flags", self.values["package_flags"])
        poke("name_count", len(self.names))
        poke("name_offset", name_offset)
        poke("import_count", len(self.imports))
        poke("import_offset", import_offset)
        poke("export_count", len(self.exports))
        poke("export_offset", export_offset)
        poke("depends_offset", depends_offset)
        poke("package_source", self.values["package_source"] & 0xFFFFFFFF, "<I")
        poke("asset_registry_offset", preload_offset - 4)
        poke("bulk_data_start_offset", bulk_start, "<q")
        poke("preload_count", len(preload))
        poke("preload_offset", preload_offset)
        if self.values["generation_count"] > 0 and len(self.names) != self.values["name_count"]:
            struct.pack_into("<ii", summary, self._fields["generations"],
                             len(self.exports), len(self.names))
        uasset = (bytes(summary) + names + imports + b"".join(table) + self._middle
                  + struct.pack(f"<{len(preload)}i", *preload))
        return uasset, b"".join(body) + self._trailer

    def _relocated(self, export: int, address: int, bulk_start: int) -> bytes:
        fixups = self.fixups(export)
        if not fixups:
            return self._payloads[export]
        blob = bytearray(self._payloads[export])
        for f in fixups:
            value = address + f.target if f.kind == "local" else f.target - bulk_start
            struct.pack_into("<q" if f.width == 8 else "<i", blob, f.at, value)
        return bytes(blob)


def _common_prefix(a: bytes, b: bytes, limit: int) -> int:
    if a[:limit] == b[:limit]:
        return limit
    lo, hi = 0, limit
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if a[lo:mid] == b[lo:mid]:
            lo = mid
        else:
            hi = mid
    return lo


# --------------------------------------------------------------------------
# tagged properties
# --------------------------------------------------------------------------

@dataclass
class Text:
    """An FText. `history` -1 is a plain (culture-invariant) string, 0 a
    localised one with namespace and key; other kinds are kept as `raw`."""
    source: str = ""
    namespace: str = ""
    key: str = ""
    flags: int = 0
    history: int = -1
    raw: bytes | None = None


@dataclass
class SoftPath:
    """A soft object reference: "/Game/Dir/Asset.Object" plus an optional sub path."""
    path: str = ""
    sub: str = ""


@dataclass
class Native:
    """A struct the engine serialises without tags. `values` is mutable."""
    struct: str
    values: list


@dataclass
class Raw:
    """Bytes this module does not interpret, written back untouched."""
    data: bytes


@dataclass
class ObjectRef:
    """An object property's package index: negative import, positive export."""
    index: int = 0


@dataclass
class StructArray:
    """The items of an array of structs, with the tag UE writes before them."""
    name: str
    struct: str
    guid: bytes
    items: list


@dataclass
class Prop:
    name: str
    type: str
    value: object
    index: int = 0                  # static array index
    struct: str = ""                # StructProperty: struct name
    struct_guid: bytes = bytes(16)
    inner: str = ""                 # Byte/Enum: enum name; Array/Set/Map: element type
    value_type: str = ""            # Map: value type
    guid: bytes | None = None


_SCALARS = {
    "IntProperty": "<i", "UInt32Property": "<I", "FloatProperty": "<f",
    "DoubleProperty": "<d", "Int64Property": "<q", "UInt64Property": "<Q",
    "Int16Property": "<h", "UInt16Property": "<H", "Int8Property": "<b",
}
_OBJECTS = ("ObjectProperty", "ClassProperty", "WeakObjectProperty", "InterfaceProperty")
_SOFT = ("SoftObjectProperty", "SoftClassProperty", "AssetObjectProperty")

# Structs with a native serialiser and fixed layout.
NATIVE_STRUCTS = {
    "Vector": "<3f", "Vector2D": "<2f", "Vector4": "<4f", "Quat": "<4f", "Plane": "<4f",
    "Rotator": "<3f", "LinearColor": "<4f", "Color": "<4B", "IntPoint": "<2i",
    "IntVector": "<3i", "Guid": "<4I", "Box": "<6fB", "Box2D": "<4fB",
    "DateTime": "<q", "Timespan": "<q", "FrameNumber": "<i",
    "PerPlatformFloat": "<if", "PerPlatformInt": "<ii", "RichCurveKey": "<3B6f",
}
_SOFT_STRUCTS = ("SoftObjectPath", "SoftClassPath", "StringAssetReference",
                 "StringClassReference")


class _Reader:
    def __init__(self, pkg: Package, data: bytes, at: int = 0):
        self.pkg, self.d, self.p = pkg, data, at

    def unpack(self, fmt: str):
        v = struct.unpack_from(fmt, self.d, self.p)
        self.p += struct.calcsize(fmt)
        return v

    def i32(self) -> int:
        return self.unpack("<i")[0]

    def name(self) -> str:
        return self.pkg.text(self.unpack("<ii"))

    def string(self) -> str:
        n = struct.unpack_from("<i", self.d, self.p)[0]
        if abs(n) * (2 if n < 0 else 1) > len(self.d) - self.p - 4:
            raise PackageError("string runs past the payload")
        text, used = decode_fstring(self.d, self.p)
        self.p += used
        return text

    def take(self, n: int) -> bytes:
        if n < 0 or self.p + n > len(self.d):
            raise PackageError("value runs past the payload")
        v = self.d[self.p:self.p + n]
        self.p += n
        return v


_ERRORS = (PackageError, struct.error, IndexError, UnicodeError, ValueError, OverflowError)


def _read_props(r: _Reader) -> list[Prop]:
    out: list[Prop] = []
    while True:
        name = r.name()
        if name == "None":
            return out
        kind = r.name()
        if not kind.endswith("Property"):
            raise PackageError(f"{kind!r} is not a property type")
        size, index = r.unpack("<ii")
        prop = Prop(name, kind, None, index)
        if kind == "StructProperty":
            prop.struct = r.name()
            prop.struct_guid = r.take(16)
        elif kind == "BoolProperty":
            prop.value = r.take(1)[0] != 0
        elif kind in ("ByteProperty", "EnumProperty", "ArrayProperty", "SetProperty"):
            prop.inner = r.name()
        elif kind == "MapProperty":
            prop.inner, prop.value_type = r.name(), r.name()
        flag = r.take(1)[0]
        if flag > 1:
            raise PackageError("bad property guid flag")
        if flag:
            prop.guid = r.take(16)
        start = r.p
        data = r.take(size)
        if kind != "BoolProperty":
            prop.value = _read_value(r.pkg, prop, data)
        elif size:
            raise PackageError("bool property with a payload")
        r.p = start + size
        out.append(prop)


def _read_value(pkg: Package, prop: Prop, data: bytes):
    """Decode a value, falling back to Raw unless it writes back identically."""
    r = _Reader(pkg, data)
    try:
        value = _read_typed(r, prop, len(data))
        if r.p == len(data):
            probe = Prop(prop.name, prop.type, value, 0, prop.struct, prop.struct_guid,
                         prop.inner, prop.value_type)
            if _write_value(pkg, probe, probe=True) == data:
                return value
    except _ERRORS:
        pass
    return Raw(data)


def _read_typed(r: _Reader, prop: Prop, size: int):
    kind = prop.type
    if kind in ("ByteProperty", "EnumProperty"):
        return r.name() if size == 8 else r.unpack("<B")[0]
    if kind == "StructProperty":
        return _read_struct(r, prop.struct)
    if kind == "ArrayProperty":
        count = r.i32()
        if not 0 <= count <= size:
            raise PackageError("implausible array count")
        if prop.inner == "StructProperty":
            name = r.name()
            if r.name() != "StructProperty":
                raise PackageError("bad struct array tag")
            r.unpack("<ii")
            struct_name = r.name()
            guid = r.take(16)
            if r.take(1)[0]:
                raise PackageError("struct array with a property guid")
            return StructArray(name, struct_name, guid,
                               [_read_struct(r, struct_name) for _ in range(count)])
        if prop.inner in ("ByteProperty", "BoolProperty", "EnumProperty"):
            if prop.inner != "EnumProperty" and size == 4 + count:
                return list(r.take(count))
            return [r.name() for _ in range(count)]
        return [_read_element(r, prop.inner) for _ in range(count)]
    if kind in ("MapProperty", "SetProperty"):
        if r.i32() != 0:
            raise PackageError("container with removed keys")
        count = r.i32()
        if not 0 <= count <= size:
            raise PackageError("implausible container count")
        if kind == "SetProperty":
            return [_read_element(r, prop.inner) for _ in range(count)]
        return [(_read_element(r, prop.inner), _read_element(r, prop.value_type))
                for _ in range(count)]
    return _read_element(r, kind)


def _read_struct(r: _Reader, name: str):
    if name in NATIVE_STRUCTS:
        return Native(name, list(r.unpack(NATIVE_STRUCTS[name])))
    if name in _SOFT_STRUCTS:
        return SoftPath(r.name(), r.string())
    if name == "GameplayTagContainer":
        return Native(name, [r.name() for _ in range(r.i32())])
    return _read_props(r)


def _read_element(r: _Reader, kind: str):
    """A value whose type is all that is known: scalars and container elements."""
    if kind in _SCALARS:
        return r.unpack(_SCALARS[kind])[0]
    if kind in ("NameProperty", "EnumProperty", "ByteProperty"):
        return r.name()
    if kind == "BoolProperty":
        return r.take(1)[0] != 0
    if kind == "StrProperty":
        return r.string()
    if kind in _OBJECTS:
        return ObjectRef(r.i32())
    if kind in _SOFT:
        return SoftPath(r.name(), r.string())
    if kind == "TextProperty":
        return _read_text(r)
    if kind == "StructProperty":
        return _read_props(r)
    raise PackageError(f"no reader for {kind}")


def _read_text(r: _Reader) -> Text:
    start = r.p
    flags, history = r.unpack("<ib")
    if history == -1:
        has = r.i32()
        if has not in (0, 1):
            raise PackageError("bad text flag")
        return Text(r.string() if has else "", flags=flags, history=-1)
    if history == 0:
        namespace, key, source = r.string(), r.string(), r.string()
        return Text(source, namespace, key, flags, 0)
    # Formatted text: only possible when it is the whole value.
    r.p = len(r.d)
    return Text(flags=flags, history=history, raw=r.d[start:])


class _Probe:
    """Name lookups that never add: used to test a value for exact rewriting."""

    def __init__(self, pkg: Package):
        self.pkg = pkg

    def fname_bytes(self, text: str) -> bytes:
        base, number = split_name(text)
        index = self.pkg.find_name(base)
        if index < 0:
            raise PackageError(f"{text!r} is not stored as UE would store it")
        return struct.pack("<ii", index, number)


def _write_props(w, props: list[Prop]) -> bytes:
    out = bytearray()
    for p in props:
        out += w.fname_bytes(p.name) + w.fname_bytes(p.type)
        value = b"" if p.type == "BoolProperty" else _write_value(w, p)
        out += struct.pack("<ii", len(value), p.index)
        if p.type == "StructProperty":
            out += w.fname_bytes(p.struct) + p.struct_guid
        elif p.type == "BoolProperty":
            out.append(1 if p.value else 0)
        elif p.type in ("ByteProperty", "EnumProperty", "ArrayProperty", "SetProperty"):
            out += w.fname_bytes(p.inner)
        elif p.type == "MapProperty":
            out += w.fname_bytes(p.inner) + w.fname_bytes(p.value_type)
        out += b"\x00" if p.guid is None else b"\x01" + p.guid
        out += value
    return bytes(out + w.fname_bytes("None"))


def _write_value(w, prop: Prop, probe: bool = False) -> bytes:
    if probe:
        w = _Probe(w)
    value, kind = prop.value, prop.type
    if isinstance(value, Raw):
        return value.data
    if kind in ("ByteProperty", "EnumProperty"):
        return w.fname_bytes(value) if isinstance(value, str) else struct.pack("<B", value)
    if kind == "StructProperty":
        return _write_struct(w, prop.struct, value)
    if kind == "ArrayProperty":
        if prop.inner == "StructProperty":
            body = b"".join(_write_struct(w, value.struct, item) for item in value.items)
            return (struct.pack("<i", len(value.items)) + w.fname_bytes(value.name)
                    + w.fname_bytes("StructProperty") + struct.pack("<ii", len(body), 0)
                    + w.fname_bytes(value.struct) + value.guid + b"\x00" + body)
        head = struct.pack("<i", len(value))
        if prop.inner in ("ByteProperty", "BoolProperty") \
                and all(isinstance(v, int) for v in value):
            return head + bytes(int(v) for v in value)
        return head + b"".join(_write_element(w, prop.inner, v) for v in value)
    if kind == "SetProperty":
        return struct.pack("<ii", 0, len(value)) + b"".join(
            _write_element(w, prop.inner, v) for v in value)
    if kind == "MapProperty":
        return struct.pack("<ii", 0, len(value)) + b"".join(
            _write_element(w, prop.inner, k) + _write_element(w, prop.value_type, v)
            for k, v in value)
    return _write_element(w, kind, value)


def _write_struct(w, name: str, value) -> bytes:
    if isinstance(value, Native):
        if name == "GameplayTagContainer":
            return struct.pack("<i", len(value.values)) + b"".join(
                w.fname_bytes(v) for v in value.values)
        return struct.pack(NATIVE_STRUCTS[name], *value.values)
    if isinstance(value, SoftPath):
        return w.fname_bytes(value.path or "None") + encode_fstring(value.sub)
    if isinstance(value, Raw):
        return value.data
    return _write_props(w, value)


def _write_element(w, kind: str, value) -> bytes:
    if isinstance(value, Raw):
        return value.data
    if kind in _SCALARS:
        return struct.pack(_SCALARS[kind], value)
    if kind in ("NameProperty", "EnumProperty", "ByteProperty"):
        return w.fname_bytes(value)
    if kind == "BoolProperty":
        return b"\x01" if value else b"\x00"
    if kind == "StrProperty":
        return encode_fstring(value)
    if kind in _OBJECTS:
        return struct.pack("<i", value.index)
    if kind in _SOFT:
        return w.fname_bytes(value.path or "None") + encode_fstring(value.sub)
    if kind == "TextProperty":
        return encode_text(value)
    if kind == "StructProperty":
        return _write_props(w, value)
    raise PackageError(f"no writer for {kind}")


def encode_text(text: Text) -> bytes:
    if text.raw is not None:
        return text.raw
    head = struct.pack("<ib", text.flags, text.history)
    if text.history == -1:
        if not text.source:
            return head + struct.pack("<i", 0)
        return head + struct.pack("<i", 1) + encode_fstring(text.source)
    if text.history == 0:
        return (head + encode_fstring(text.namespace) + encode_fstring(text.key)
                + encode_fstring(text.source))
    raise PackageError(f"cannot write text history {text.history}")


def property_list_end(pkg: Package, export: int) -> int:
    """Where an export's native data starts, skipping tags without decoding."""
    blob = pkg.payload(export)
    r = _Reader(pkg, blob, 0)
    while True:
        if r.name() == "None":
            return r.p
        kind = r.name()
        size, _ = r.unpack("<ii")
        r.take({"StructProperty": 24, "BoolProperty": 1, "ByteProperty": 8, "EnumProperty": 8,
                "ArrayProperty": 8, "SetProperty": 8, "MapProperty": 16}.get(kind, 0))
        if r.take(1)[0]:
            r.take(16)
        r.take(size)


_PATH_PART = re.compile(r"^(?P<name>[^\[\]]+)(?P<index>(\[\d+\])*)$")


class PropertyList:
    """An export's tagged properties as an editable tree.

    Paths are `Name`, `Struct.Field`, `Array[2]`, `Array[2].Field`. For a static
    array (`int Stat[4]`) `Name[2]` selects the entry with that array index.

        props = pkg.properties(pkg.default_object())
        props.get("DunkStat")
        props.set("DunkStat", 95)
        props.set("Nick", "Bill", type="StrProperty")   # insert when missing
        props.commit()
    """

    def __init__(self, pkg: Package, export: int, items: list[Prop], end: int):
        self.pkg, self.export, self.items, self._end = pkg, export, items, end

    @classmethod
    def parse(cls, pkg: Package, export: int) -> "PropertyList":
        blob = pkg.payload(export)
        r = _Reader(pkg, blob)
        try:
            items = _read_props(r)
        except _ERRORS as exc:
            raise PackageError(f"{pkg.export_name(export)} has no readable property list: "
                               f"{exc}") from exc
        return cls(pkg, export, items, r.p)

    def to_bytes(self) -> bytes:
        return _write_props(self.pkg, self.items)

    def commit(self) -> None:
        """Write the tree back into the package."""
        data = self.to_bytes()
        self.pkg.splice(self.export, 0, self._end, data)
        self._end = len(data)
        for index in _object_refs(self.items):
            self.pkg.add_dependency(self.export, index)

    # ----------------------------------------------------------- lookups

    def names(self) -> list[str]:
        return [p.name if p.index == 0 else f"{p.name}[{p.index}]" for p in self.items]

    def _locate(self, path: str):
        """(container, key): container[key] is a Prop, or an array item."""
        items, found = self.items, None
        parts = path.split(".")
        for depth, part in enumerate(parts):
            m = _PATH_PART.match(part)
            if m is None:
                raise PackageError(f"bad property path {path!r}")
            indices = [int(x) for x in re.findall(r"\d+", m.group("index"))]
            name = m.group("name")
            matches = [i for i, p in enumerate(items) if p.name == name]
            if not matches:
                raise KeyError(path)
            static = len(matches) > 1 or items[matches[0]].index != 0
            wanted = indices.pop(0) if static and indices else 0
            at = next((i for i in matches if items[i].index == wanted), None)
            if at is None:
                raise KeyError(path)
            found = (items, at)
            value = items[at].value
            for k in indices:
                seq = value.items if isinstance(value, StructArray) else value
                if not isinstance(seq, list) or k >= len(seq):
                    raise KeyError(path)
                found, value = (seq, k), seq[k]
            if depth < len(parts) - 1:
                if not (isinstance(value, list) and all(isinstance(x, Prop) for x in value)):
                    raise KeyError(path)
                items = value
        return found

    def find(self, path: str) -> Prop | None:
        """The Prop at `path`, or None. Array items are not Props; use `get`."""
        try:
            seq, k = self._locate(path)
        except KeyError:
            return None
        return seq[k] if isinstance(seq[k], Prop) else None

    def __contains__(self, path: str) -> bool:
        try:
            self._locate(path)
            return True
        except KeyError:
            return False

    def get(self, path: str, default=None):
        """A property's value: number, bool, str, or one of the value classes.

        Texts give their source string and soft paths their path; `find` has the
        full objects. An object reference gives the referred object's path.
        """
        try:
            seq, k = self._locate(path)
        except KeyError:
            return default
        value = seq[k].value if isinstance(seq[k], Prop) else seq[k]
        if isinstance(value, Text):
            return value.source
        if isinstance(value, SoftPath):
            return value.path
        if isinstance(value, ObjectRef):
            return self.pkg.object_path(value.index)
        if isinstance(value, Native):
            return tuple(value.values)
        if isinstance(value, StructArray):
            return value.items
        return value

    # ------------------------------------------------------------- edits

    def set(self, path: str, value, *, type: str | None = None, struct: str = "",
            struct_guid: bytes = bytes(16), inner: str = "", value_type: str = "") -> None:
        """Assign a property, converting `value` to the type already stored.

        A missing property is added at the end of its list; that needs `type`
        ("IntProperty", ...), plus `inner` for enums and containers and `struct`
        for structs. Missing parents are not created.
        """
        try:
            seq, k = self._locate(path)
        except KeyError:
            if type is None:
                raise PackageError(f"{path} is not stored here; pass type= to add it") from None
            parent, _, leaf = path.rpartition(".")
            items = self.items if not parent else self._children(parent)
            m = re.match(r"^([^\[\]]+)(?:\[(\d+)\])?$", leaf)
            if m is None:
                raise PackageError(f"cannot insert {path!r}")
            if items and any(p.name == m.group(1) and isinstance(p.value, (list, StructArray))
                             for p in items):
                raise PackageError(f"{path} is past the end of the array; use append") from None
            prop = Prop(m.group(1), type, None, int(m.group(2) or 0), struct, struct_guid,
                        inner, value_type)
            prop.value = self._coerce(prop, value)
            items.append(prop)
            return
        item = seq[k]
        if isinstance(item, Prop):
            if type is not None and type != item.type:
                raise PackageError(f"{path} is a {item.type}, not a {type}")
            item.value = self._coerce(item, value)
        else:
            seq[k] = self._convert_item(item, value)

    def append(self, path: str, value) -> None:
        """Add an item to an array; a struct item can be a list of Props."""
        prop = self.find(path)
        if prop is None or prop.type != "ArrayProperty" or isinstance(prop.value, Raw):
            raise PackageError(f"{path} is not an editable array")
        if isinstance(prop.value, StructArray):
            prop.value.items.append(value)
        else:
            prop.value.append(self._element(prop.inner, value))

    def remove(self, path: str) -> bool:
        """Delete a property (the class default then applies) or an array item."""
        try:
            seq, k = self._locate(path)
        except KeyError:
            return False
        del seq[k]
        return True

    def _children(self, path: str) -> list[Prop]:
        try:
            seq, k = self._locate(path)
        except KeyError:
            raise PackageError(f"{path} is not stored here") from None
        value = seq[k].value if isinstance(seq[k], Prop) else seq[k]
        if not isinstance(value, list) or not all(isinstance(x, Prop) for x in value):
            raise PackageError(f"{path} is not a struct with properties")
        return value

    def _coerce(self, prop: Prop, value):
        kind, old = prop.type, prop.value
        if isinstance(value, Raw):
            return value
        if kind == "BoolProperty":
            return bool(value)
        if kind in ("ByteProperty", "EnumProperty"):
            if isinstance(old, str) or (old is None and prop.inner not in ("", "None")):
                if not isinstance(value, str):
                    raise PackageError(f"{prop.name} takes an enum value name")
                return value if "::" in value or not prop.inner else f"{prop.inner}::{value}"
            if not 0 <= int(value) <= 255:
                raise PackageError(f"{prop.name} takes 0..255")
            prop.inner = prop.inner or "None"
            return int(value)
        if kind == "StructProperty":
            if prop.struct in NATIVE_STRUCTS:
                values = list(value.values if isinstance(value, Native) else value)
                struct.pack(NATIVE_STRUCTS[prop.struct], *values)      # must fit
                return Native(prop.struct, values)
            if prop.struct in _SOFT_STRUCTS:
                return self._soft(old, value)
            return value
        if kind == "ArrayProperty" and prop.inner == "StructProperty":
            if isinstance(value, StructArray):
                return value
            if isinstance(old, StructArray):
                return StructArray(old.name, old.struct, old.guid, list(value))
            raise PackageError("an array of structs has to be given as a StructArray")
        if kind in ("ArrayProperty", "SetProperty"):
            return [self._element(prop.inner, v) for v in value]
        if kind == "MapProperty":
            pairs = value.items() if isinstance(value, dict) else value
            return [(self._element(prop.inner, a), self._element(prop.value_type, b))
                    for a, b in pairs]
        return self._element(kind, value, old)

    def _convert_item(self, old, value):
        if isinstance(old, Native):
            return Native(old.struct, list(value))
        if isinstance(old, SoftPath):
            return self._soft(old, value)
        if isinstance(old, ObjectRef):
            return self._element("ObjectProperty", value)
        if isinstance(old, Text):
            return self._element("TextProperty", value, old)
        if isinstance(old, (bool, int, float, str)):
            return old.__class__(value)
        return value

    @staticmethod
    def _soft(old, value) -> SoftPath:
        if isinstance(value, SoftPath):
            return value
        return SoftPath(value or "None", old.sub if isinstance(old, SoftPath) else "")

    def _element(self, kind: str, value, old=None):
        if kind in _SCALARS:
            value = float(value) if _SCALARS[kind] in ("<f", "<d") else int(value)
            struct.pack(_SCALARS[kind], value)                          # must fit
            return value
        if kind in ("NameProperty", "StrProperty", "EnumProperty"):
            return str(value)
        if kind in _OBJECTS:
            if isinstance(value, ObjectRef):
                return value
            if isinstance(value, int):
                if not -len(self.pkg.imports) <= value <= len(self.pkg.exports):
                    raise PackageError(f"package index {value} is out of range")
                return ObjectRef(value)
            raise PackageError("an object is set by package index; see Package.import_object")
        if kind in _SOFT:
            return self._soft(old, value)
        if kind == "TextProperty":
            if isinstance(value, Text):
                return value
            # A localised text is looked up by its key, which would bring the
            # shipped wording back; a plain one always shows what it says.
            return Text(str(value), flags=2)
        return value


def _object_refs(value):
    if isinstance(value, ObjectRef):
        if value.index:
            yield value.index
    elif isinstance(value, Prop):
        yield from _object_refs(value.value)
    elif isinstance(value, StructArray):
        yield from _object_refs(value.items)
    elif isinstance(value, (list, tuple)):
        for item in value:
            if not isinstance(item, (int, float, str)):
                yield from _object_refs(item)


# --------------------------------------------------------------------------
# the override pak
# --------------------------------------------------------------------------

# Version 5 is what PG2's own patch paks use, so the format is known to load; it
# differs from 4 only in how compressed blocks are addressed, and nothing here is
# compressed. From version 4 on, a byte saying whether the index is encrypted
# precedes the footer.
PAK_VERSION = 5
MOUNT = "../../../"
CONTENT_PREFIX = MOUNT + "NBAPlaygrounds2/Content/"

# UE 4.20 searches paks by descending order number:
#   3 for a pak under the project's Content folder, 4 if it is also named
#   Paks/<Project>-*; plus 100 for `_P.pak`, or 100 * (N + 1) for `_N_P.pak`
#   with N >= 1.
# PG2 ships pakchunk0/1 at 3 and their `_0_P` patches at 103 (0 is not >= 1).
# This name gives 10004 - and still 104 in an engine that ignores the number.
MOD_PAK_NAME = "NBAPlaygrounds2-WindowsNoEditor_ZZZModManager_99_P.pak"


def pak_order(file_name: str, project: str = "NBAPlaygrounds2") -> int:
    """The order UE 4.20 gives a pak in the Paks folder; the highest wins."""
    order = 4 if file_name.lower().startswith(project.lower() + "-") else 3
    if file_name.lower().endswith("_p.pak"):
        m = re.search(r"_(\d+)_p\.pak$", file_name, re.I)
        n = int(m.group(1)) if m else 0
        order += 100 * (n + 1 if n >= 1 else 1)
    return order


def pak_path(name: str) -> str:
    """Full pak path of a content-relative file ("Teams/X.uasset"), or of a
    name that already is one."""
    name = name.replace("\\", "/")
    return name if name.startswith(MOUNT) else CONTENT_PREFIX + name.lstrip("/")


def write_pak(dst: str | os.PathLike, files: dict[str, bytes]) -> None:
    """Write `files` ({content-relative path with extension: bytes}) as a pak.

    The pak is assembled beside `dst` and moved into place when complete.
    """
    if not files:
        raise ValueError("refusing to write an empty pak")
    full: dict[str, bytes] = {}
    seen: set[str] = set()
    for name, data in files.items():
        path = pak_path(name)
        if path.lower() in seen:
            raise ValueError(f"{name} is given twice")
        if ".." in path[len(MOUNT):].split("/"):
            raise ValueError(f"bad path {name}")
        seen.add(path.lower())
        full[path] = data

    dst = os.fspath(dst)
    tmp = dst + ".tmp"
    index = io.BytesIO()
    upak._write_string(index, MOUNT)
    index.write(struct.pack("<i", len(full)))
    try:
        with open(tmp, "wb") as out:
            for path, data in full.items():
                def entry(offset: int) -> bytes:
                    return (struct.pack("<QQQI", offset, len(data), len(data),
                                        upak.COMPRESS_NONE)
                            + digest + struct.pack("<BI", 0, 0))
                digest = hashlib.sha1(data).digest()
                name = path[len(MOUNT):]
                index.write(encode_fstring(name) + entry(out.tell()))
                out.write(entry(0))
                out.write(data)
            blob = index.getvalue()
            at = out.tell()
            out.write(blob)
            out.write(struct.pack("<BIIQQ", 0, upak.PAK_MAGIC, PAK_VERSION, at, len(blob)))
            out.write(hashlib.sha1(blob).digest())
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def verify_pak(path: str | os.PathLike) -> dict[str, int]:
    """Check every hash of an uncompressed pak; returns {full path: size}."""
    path = os.fspath(path)
    with open(path, "rb") as fh:
        fh.seek(-upak.FOOTER_SIZE - 1, os.SEEK_END)
        encrypted, magic, version, at, size = struct.unpack("<BIIQQ", fh.read(25))
        digest = fh.read(20)
        if encrypted or magic != upak.PAK_MAGIC or version != PAK_VERSION:
            raise ValueError("unexpected pak footer")
        fh.seek(at)
        if hashlib.sha1(fh.read(size)).digest() != digest:
            raise ValueError("the pak index is damaged")
        mount, entries = upak.read_index(path)
        out = {}
        for name, e in entries.items():
            fh.seek(e.offset + 28)
            stored = fh.read(20)
            if hashlib.sha1(upak.read_entry(fh, e)).digest() != stored:
                raise ValueError(f"{name} is damaged")
            out[mount + name] = e.uncompressed_size
    return out
