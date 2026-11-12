"""Full UE 4.14 package (.uasset) reader and writer.

In-place patching is enough for numbers, but changing a player's name, facts or
team resizes data and can need new name-table and import entries. That means
rebuilding the package and fixing every offset that points past the edit.

Layout of a cooked package from this title:

    [summary][name table][import map][export map][extra][export data][tag]

`extra` (the depends map, string-asset references and asset-registry block) is
carried across untouched; it holds no file offsets of its own. The summary is
kept as raw bytes with the offset fields poked in place, so a package that is
parsed and written back without edits is byte-for-byte identical - which is how
this module is verified.

Both name hashes are reproduced exactly (checked against every name in all 351
player packages), so newly added names are indistinguishable from shipped ones.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

PACKAGE_FILE_TAG = 0x9E2A83C1
IMPORT_ENTRY_SIZE = 28
EXPORT_ENTRY_SIZE = 96
EXPORT_TAIL_SIZE = EXPORT_ENTRY_SIZE - 36


# --------------------------------------------------------------------------
# FName hashes
# --------------------------------------------------------------------------

def _make_deprecated_table() -> list[int]:
    table = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ (0x04C11DB7 if c & 0x80000000 else 0)) & 0xFFFFFFFF
        table.append(c)
    return table


def _make_crc32_table() -> list[int]:
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ (0xEDB88320 if c & 1 else 0)
        table.append(c)
    return table


_DEPRECATED_TABLE = _make_deprecated_table()
_CRC32_TABLE = _make_crc32_table()


def strihash_deprecated(text: str) -> int:
    """FCrc::Strihash_DEPRECATED - the case-insensitive name hash."""
    h = 0
    for ch in text.upper():
        h = ((h >> 8) & 0x00FFFFFF) ^ _DEPRECATED_TABLE[(h ^ (ord(ch) & 0xFF)) & 0xFF]
    return h & 0xFFFFFFFF


def str_crc32(text: str) -> int:
    """FCrc::StrCrc32 - the case-preserving name hash, over 32-bit characters."""
    crc = 0xFFFFFFFF
    for ch in text:
        c = ord(ch)
        for shift in (0, 8, 16, 24):
            crc = (crc >> 8) ^ _CRC32_TABLE[(crc ^ ((c >> shift) & 0xFF)) & 0xFF]
    return (~crc) & 0xFFFFFFFF


def name_hashes(text: str) -> tuple[int, int]:
    return strihash_deprecated(text) & 0xFFFF, str_crc32(text) & 0xFFFF


# --------------------------------------------------------------------------
# strings
# --------------------------------------------------------------------------

def encode_fstring(text: str) -> bytes:
    """Serialise an FString: ANSI when it fits, UTF-16 otherwise."""
    if text == "":
        return struct.pack("<i", 0)
    if all(ord(c) < 128 for c in text):
        raw = text.encode("utf-8") + b"\x00"
        return struct.pack("<i", len(raw)) + raw
    raw = text.encode("utf-16-le") + b"\x00\x00"
    return struct.pack("<i", -(len(text) + 1)) + raw


def decode_fstring(data: bytes, offset: int) -> tuple[str, int]:
    """Read an FString. Returns (text, bytes consumed including the length)."""
    length = struct.unpack_from("<i", data, offset)[0]
    if length == 0:
        return "", 4
    if length > 0:
        return data[offset + 4:offset + 4 + length - 1].decode("utf-8", "replace"), 4 + length
    size = -length * 2
    return data[offset + 4:offset + 4 + size - 2].decode("utf-16-le", "replace"), 4 + size


# --------------------------------------------------------------------------
# records
# --------------------------------------------------------------------------

@dataclass
class NameEntry:
    text: str
    raw: bytes | None = None    # original bytes, kept for exact round-trips

    def to_bytes(self) -> bytes:
        if self.raw is not None:
            return self.raw
        low, high = name_hashes(self.text)
        return encode_fstring(self.text) + struct.pack("<HH", low, high)


@dataclass
class ObjectImport:
    class_package: tuple[int, int]
    class_name: tuple[int, int]
    outer_index: int
    object_name: tuple[int, int]

    def to_bytes(self) -> bytes:
        return struct.pack("<iiiiiii",
                           self.class_package[0], self.class_package[1],
                           self.class_name[0], self.class_name[1],
                           self.outer_index,
                           self.object_name[0], self.object_name[1])


@dataclass
class ObjectExport:
    class_index: int
    super_index: int
    template_index: int
    outer_index: int
    object_name: tuple[int, int]
    object_flags: int
    serial_size: int
    serial_offset: int
    tail: bytes

    def to_bytes(self) -> bytes:
        return (struct.pack("<iiii", self.class_index, self.super_index,
                            self.template_index, self.outer_index)
                + struct.pack("<ii", self.object_name[0], self.object_name[1])
                + struct.pack("<I", self.object_flags)
                + struct.pack("<ii", self.serial_size, self.serial_offset)
                + self.tail)


# Summary fields we may need to rewrite, and where they sit relative to the
# start of the variable-length run that follows the folder name.
_SUMMARY_INT_FIELDS = (
    "name_count", "name_offset",
    "gatherable_count", "gatherable_offset",
    "export_count", "export_offset",
    "import_count", "import_offset",
    "depends_offset",
    "string_asset_count", "string_asset_offset",
    "thumbnail_offset",
)


class PackageError(ValueError):
    pass


@dataclass
class Package:
    raw_summary: bytes
    field_offsets: dict[str, int]
    values: dict[str, int]
    names: list[NameEntry]
    imports: list[ObjectImport]
    exports: list[ObjectExport]
    extra: bytes
    export_blobs: list[bytes]
    trailer: bytes
    _name_index: dict[str, int] = field(default_factory=dict)

    # ------------------------------------------------------------- names

    def name_text(self, index: int) -> str:
        return self.names[index].text if 0 <= index < len(self.names) else ""

    def name_list(self) -> list[str]:
        return [n.text for n in self.names]

    def find_name(self, text: str) -> int:
        if not self._name_index:
            for i, n in enumerate(self.names):
                self._name_index.setdefault(n.text, i)
        return self._name_index.get(text, -1)

    def add_name(self, text: str) -> int:
        """Index of `text`, appending a new name-table entry if needed."""
        found = self.find_name(text)
        if found >= 0:
            return found
        self.names.append(NameEntry(text))
        index = len(self.names) - 1
        self._name_index[text] = index
        return index

    def fname(self, text: str) -> tuple[int, int]:
        return self.add_name(text), 0

    # ----------------------------------------------------------- imports

    def import_at(self, package_index: int) -> ObjectImport | None:
        """Resolve an FPackageIndex that refers to an import (negative)."""
        if package_index >= 0:
            return None
        i = -package_index - 1
        return self.imports[i] if 0 <= i < len(self.imports) else None

    def add_import(self, class_package: str, class_name: str, outer_index: int,
                   object_name: str) -> int:
        """Append an import and return its FPackageIndex (negative)."""
        entry = ObjectImport(self.fname(class_package), self.fname(class_name),
                             outer_index, self.fname(object_name))
        for i, existing in enumerate(self.imports):
            if existing == entry:
                return -(i + 1)
        self.imports.append(entry)
        return -len(self.imports)

    # ----------------------------------------------------------- exports

    def export_index_by_name(self, text: str) -> int:
        for i, e in enumerate(self.exports):
            if self.name_text(e.object_name[0]) == text:
                return i
        return -1

    def set_export_blob(self, index: int, data: bytes) -> None:
        self.export_blobs[index] = data

    def set_package_source(self, stem: str) -> None:
        """Re-stamp the summary checksum for a package saved as `stem.uasset`.

        Cloning a package to a new path leaves this naming the package it was
        copied from, which is the one part of the header a rename cannot get
        right by rewriting the name table.
        """
        self.values["package_source"] = package_source_of(stem)

    # ------------------------------------------------------------- write

    def to_bytes(self) -> bytes:
        names_blob = b"".join(n.to_bytes() for n in self.names)
        imports_blob = b"".join(i.to_bytes() for i in self.imports)

        old = self.values
        old_name_offset = old["name_offset"]
        old_import_offset = old["import_offset"]
        old_export_offset = old["export_offset"]
        old_extra_start = old_export_offset + old["export_count"] * EXPORT_ENTRY_SIZE
        old_total_header = old["total_header_size"]
        old_bulk_start = old["bulk_data_start_offset"]

        new_name_offset = len(self.raw_summary)
        new_import_offset = new_name_offset + len(names_blob)
        new_export_offset = new_import_offset + len(imports_blob)
        new_extra_start = new_export_offset + len(self.exports) * EXPORT_ENTRY_SIZE
        new_total_header = new_extra_start + len(self.extra)

        def remap(offset: int) -> int:
            if offset <= 0:
                return offset
            if offset < old_name_offset:
                return offset
            if offset < old_import_offset:
                return new_name_offset + (offset - old_name_offset)
            if offset < old_export_offset:
                return new_import_offset + (offset - old_import_offset)
            if offset < old_extra_start:
                return new_export_offset + (offset - old_export_offset)
            if offset < old_total_header:
                return new_extra_start + (offset - old_extra_start)
            if offset <= old_bulk_start:
                return new_total_header + (offset - old_total_header)
            return offset

        # Lay export payloads out in their original order.
        order = sorted(range(len(self.exports)), key=lambda i: self.exports[i].serial_offset)
        cursor = new_total_header
        data_parts: list[bytes] = []
        for i in order:
            blob = self.export_blobs[i]
            self.exports[i].serial_offset = cursor
            self.exports[i].serial_size = len(blob)
            data_parts.append(blob)
            cursor += len(blob)
        export_data = b"".join(data_parts)
        exports_blob = b"".join(e.to_bytes() for e in self.exports)

        summary = bytearray(self.raw_summary)

        def poke_i32(key: str, value: int) -> None:
            offset = self.field_offsets.get(key)
            if offset is not None:
                struct.pack_into("<i", summary, offset, value)

        offset = self.field_offsets.get("package_source")
        if offset is not None:
            struct.pack_into("<I", summary, offset,
                             self.values["package_source"] & 0xFFFFFFFF)

        poke_i32("name_count", len(self.names))
        poke_i32("name_offset", new_name_offset)
        poke_i32("import_count", len(self.imports))
        poke_i32("import_offset", new_import_offset)
        poke_i32("export_count", len(self.exports))
        poke_i32("export_offset", new_export_offset)
        poke_i32("total_header_size", new_total_header)
        poke_i32("gatherable_offset", remap(old["gatherable_offset"]))
        poke_i32("depends_offset", remap(old["depends_offset"]))
        poke_i32("string_asset_offset", remap(old["string_asset_offset"]))
        poke_i32("thumbnail_offset", remap(old["thumbnail_offset"]))
        poke_i32("asset_registry_offset", remap(old["asset_registry_offset"]))
        poke_i32("world_tile_offset", remap(old["world_tile_offset"]))
        poke_i32("preload_offset", remap(old["preload_offset"]))
        struct.pack_into("<q", summary, self.field_offsets["bulk_data_start_offset"],
                         cursor)
        # Generations record the counts at save time.
        for index, (gen_exports, gen_names) in enumerate(self.values["generations"]):
            base = self.field_offsets["generations"] + index * 8
            struct.pack_into("<ii", summary, base, len(self.exports), len(self.names))
            break

        return (bytes(summary) + names_blob + imports_blob + exports_blob
                + self.extra + export_data + self.trailer)


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------

class _Cursor:
    def __init__(self, data: bytes):
        self.data = data
        self.p = 0

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.data, self.p)[0]; self.p += 4; return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.data, self.p)[0]; self.p += 4; return v

    def i64(self) -> int:
        v = struct.unpack_from("<q", self.data, self.p)[0]; self.p += 8; return v

    def u16(self) -> int:
        v = struct.unpack_from("<H", self.data, self.p)[0]; self.p += 2; return v

    def skip(self, n: int) -> None:
        self.p += n

    def fstring(self) -> str:
        text, used = decode_fstring(self.data, self.p)
        self.p += used
        return text


# The summary's `PackageSource` is a checksum of the package's own file name,
# so it is the one field a rename invalidates. UE4 computes it with
# `FCrc::StrCrc_DEPRECATED`, which is a big-endian CRC-32 over the uppercased
# name with each character fed low byte first - not the reflected CRC-32 that
# zlib implements, and not over UTF-8.
_CRC_POLY = 0x04C11DB7


def _crc_table() -> list[int]:
    table = []
    for i in range(256):
        value = i << 24
        for _ in range(8):
            value = ((value << 1) ^ _CRC_POLY) & 0xFFFFFFFF if value & 0x80000000 \
                else (value << 1) & 0xFFFFFFFF
        table.append(value)
    return table


_CRC_TABLE = _crc_table()


def package_source_of(stem: str) -> int:
    """The `PackageSource` a package saved as `stem.uasset` would carry."""
    crc = 0xFFFFFFFF
    for char in stem.upper():
        code = ord(char)
        for byte in (code & 0xFF, (code >> 8) & 0xFF):
            crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC_TABLE[((crc >> 24) ^ byte) & 0xFF]
    return (~crc) & 0xFFFFFFFF


def read_package(data: bytes, header_only: bool = False) -> Package:
    """Parse a cooked package. Raises PackageError if the layout is unexpected.

    `header_only` stops after the export map, so a package can be identified
    from a truncated read of its first few kilobytes. The result carries no
    export payloads and must not be written back.
    """
    if len(data) < 64 or struct.unpack_from("<I", data, 0)[0] != PACKAGE_FILE_TAG:
        raise PackageError("not an Unreal package")

    c = _Cursor(data)
    offsets: dict[str, int] = {}
    values: dict[str, int] = {}

    c.u32()                                  # tag
    legacy = c.i32()
    if legacy != -4:
        c.i32()                              # LegacyUE3Version
    c.i32(); c.i32()                         # FileVersionUE4, licensee
    custom_versions = c.i32()
    if not 0 <= custom_versions <= 4096:
        raise PackageError("implausible custom version count")
    c.skip(custom_versions * 20)

    offsets["total_header_size"] = c.p
    values["total_header_size"] = c.i32()
    c.fstring()                              # FolderName
    c.u32()                                  # PackageFlags

    for key in _SUMMARY_INT_FIELDS:
        offsets[key] = c.p
        values[key] = c.i32()

    c.skip(16)                               # package guid
    generation_count = c.i32()
    offsets["generations"] = c.p
    values["generations"] = [(c.i32(), c.i32()) for _ in range(generation_count)]

    for _ in range(2):                       # saved-by / compatible engine version
        c.u16(); c.u16(); c.u16(); c.u32(); c.fstring()

    c.u32()                                  # compression flags
    chunk_count = c.i32()
    c.skip(chunk_count * 16)
    offsets["package_source"] = c.p
    values["package_source"] = c.u32()
    for _ in range(c.i32()):                 # additional packages to cook
        c.fstring()

    offsets["asset_registry_offset"] = c.p
    values["asset_registry_offset"] = c.i32()
    offsets["bulk_data_start_offset"] = c.p
    values["bulk_data_start_offset"] = c.i64()
    offsets["world_tile_offset"] = c.p
    values["world_tile_offset"] = c.i32()
    for _ in range(c.i32()):                 # chunk ids
        c.i32()
    values["preload_count"] = c.i32()
    offsets["preload_offset"] = c.p
    values["preload_offset"] = c.i32()

    if c.p != values["name_offset"]:
        raise PackageError(
            f"summary ends at {c.p} but the name table starts at {values['name_offset']}")

    raw_summary = data[:c.p]

    # --- name table
    names: list[NameEntry] = []
    q = values["name_offset"]
    for _ in range(values["name_count"]):
        start = q
        text, used = decode_fstring(data, q)
        q += used + 4                        # + the two serialised hashes
        names.append(NameEntry(text, data[start:q]))
    if q != values["import_offset"]:
        raise PackageError(
            f"name table ends at {q} but the import map starts at {values['import_offset']}")

    # --- import map
    imports: list[ObjectImport] = []
    for i in range(values["import_count"]):
        base = values["import_offset"] + i * IMPORT_ENTRY_SIZE
        cp0, cp1, cn0, cn1, outer, on0, on1 = struct.unpack_from("<iiiiiii", data, base)
        imports.append(ObjectImport((cp0, cp1), (cn0, cn1), outer, (on0, on1)))
    import_end = values["import_offset"] + values["import_count"] * IMPORT_ENTRY_SIZE
    if import_end != values["export_offset"]:
        raise PackageError(
            f"import map ends at {import_end} but the export map starts at "
            f"{values['export_offset']}")

    # --- export map
    exports: list[ObjectExport] = []
    for i in range(values["export_count"]):
        base = values["export_offset"] + i * EXPORT_ENTRY_SIZE
        cls, sup, tmpl, outer = struct.unpack_from("<iiii", data, base)
        name_index, name_number = struct.unpack_from("<ii", data, base + 16)
        flags = struct.unpack_from("<I", data, base + 24)[0]
        size, offset = struct.unpack_from("<ii", data, base + 28)
        tail = data[base + 36:base + EXPORT_ENTRY_SIZE]
        exports.append(ObjectExport(cls, sup, tmpl, outer, (name_index, name_number),
                                    flags, size, offset, tail))

    extra_start = values["export_offset"] + values["export_count"] * EXPORT_ENTRY_SIZE
    total_header = values["total_header_size"]
    if header_only:
        return Package(raw_summary, offsets, values, names, imports, exports,
                       b"", [b""] * len(exports), b"")
    if not extra_start <= total_header <= len(data):
        raise PackageError("export map overruns the header")
    extra = data[extra_start:total_header]

    bulk_start = values["bulk_data_start_offset"]
    if not total_header <= bulk_start <= len(data):
        raise PackageError("bulk data start offset is outside the file")

    blobs: list[bytes] = []
    for e in exports:
        if not (total_header <= e.serial_offset
                and e.serial_offset + e.serial_size <= bulk_start):
            raise PackageError("an export's serial range falls outside the data region")
        blobs.append(data[e.serial_offset:e.serial_offset + e.serial_size])

    covered = sum(e.serial_size for e in exports)
    if total_header + covered != bulk_start:
        raise PackageError("export payloads do not tile the data region")

    return Package(raw_summary, offsets, values, names, imports, exports, extra,
                   blobs, data[bulk_start:])
