"""Unreal Engine 4 PakFile version 3 reader and writer.

NBA Playgrounds ships UE 4.14 paks in `PakFile_Version_CompressionEncryption`
format with an unencrypted index, so both directions are plain byte work - no
AES key and no UnrealPak.exe dependency.

Writing our own paks is what lets the mod manager stay self-contained: mods are
shipped as a small override pak rather than by touching the 11 GB originals.
"""

from __future__ import annotations

import hashlib
import io
import os
import struct
import zlib
from dataclasses import dataclass, field

PAK_MAGIC = 0x5A6F12E1
PAK_VERSION = 3
FOOTER_SIZE = 44
# offset(8) + size(8) + uncompressed(8) + method(4) + sha1(20) + encrypted(1) + blocksize(4)
ENTRY_HEADER_SIZE = 53
DEFAULT_MOUNT = "../../../"

COMPRESS_NONE = 0
COMPRESS_ZLIB = 1


@dataclass
class PakEntry:
    offset: int
    compressed_size: int
    uncompressed_size: int
    method: int
    blocks: list = field(default_factory=list)  # (start, end) absolute offsets
    encrypted: bool = False
    block_size: int = 0
    # Pak v5 (PakFile_Version_RelativeChunkOffsets, UE 4.20+) stores block
    # offsets relative to the entry's own header; v3/v4 store them absolute.
    version: int = PAK_VERSION


class _Reader:
    def __init__(self, buf: bytes):
        self.b = buf
        self.p = 0

    def take(self, n: int) -> bytes:
        v = self.b[self.p:self.p + n]
        if len(v) != n:
            raise ValueError("truncated pak index")
        self.p += n
        return v

    def i32(self) -> int:
        return struct.unpack("<i", self.take(4))[0]

    def u32(self) -> int:
        return struct.unpack("<I", self.take(4))[0]

    def u64(self) -> int:
        return struct.unpack("<Q", self.take(8))[0]

    def string(self) -> str:
        n = self.i32()
        if n == 0:
            return ""
        if n < 0:  # UTF-16LE, negative count is in characters
            return self.take(-n * 2)[:-2].decode("utf-16-le", "replace")
        return self.take(n)[:-1].decode("utf-8", "replace")


def _write_string(out: io.BytesIO, s: str) -> None:
    data = s.encode("utf-8") + b"\x00"
    out.write(struct.pack("<i", len(data)))
    out.write(data)


def read_index(path: str) -> tuple[str, dict[str, PakEntry]]:
    """Parse a pak footer and index. Returns (mount_point, {name: PakEntry})."""
    size = os.path.getsize(path)
    if size < FOOTER_SIZE:
        raise ValueError(f"{path} is too small to be a pak")
    with open(path, "rb") as f:
        f.seek(size - FOOTER_SIZE)
        magic, version = struct.unpack("<II", f.read(8))
        if magic != PAK_MAGIC:
            raise ValueError(f"{path} is not a UE4 pak (magic {magic:#x})")
        index_offset, index_size = struct.unpack("<QQ", f.read(16))
        f.seek(index_offset)
        r = _Reader(f.read(index_size))

    mount = r.string()
    count = r.i32()
    entries: dict[str, PakEntry] = {}
    for _ in range(count):
        name = r.string()
        offset, csize, usize = r.u64(), r.u64(), r.u64()
        method = r.u32()
        r.take(20)  # sha1 of the file payload
        blocks = []
        if method != COMPRESS_NONE:
            for _ in range(r.i32()):
                blocks.append((r.u64(), r.u64()))
        encrypted = r.take(1)[0] != 0
        block_size = r.u32()
        entries[name] = PakEntry(offset, csize, usize, method, blocks, encrypted, block_size,
                                 version)
    return mount, entries


def read_entry(fh, entry: PakEntry, max_bytes: int | None = None) -> bytes:
    """Read (and inflate) an entry's payload from an already-open pak handle.

    `max_bytes` stops after enough compression blocks to cover that many bytes,
    which makes header-only scans of a 7 GB archive cheap.
    """
    if entry.encrypted:
        raise ValueError("encrypted pak entries are not supported")

    limit = entry.uncompressed_size if max_bytes is None else min(max_bytes, entry.uncompressed_size)

    if entry.method == COMPRESS_NONE:
        fh.seek(entry.offset + ENTRY_HEADER_SIZE)
        return fh.read(limit)

    base = entry.offset if entry.version >= 5 else 0
    out = bytearray()
    for start, end in entry.blocks:
        fh.seek(base + start)
        out += zlib.decompress(fh.read(end - start))
        if len(out) >= limit:
            break
    return bytes(out[:limit])


class PakArchive:
    """A set of paks resolved as one namespace; later paks override earlier ones."""

    def __init__(self, pak_paths: list[str]):
        self.pak_paths = list(pak_paths)
        self.mount = DEFAULT_MOUNT
        self.entries: dict[str, tuple[str, PakEntry]] = {}
        self._handles: dict[str, object] = {}
        for p in self.pak_paths:
            mount, entries = read_index(p)
            self.mount = mount
            for name, entry in entries.items():
                self.entries[name] = (p, entry)

    def __contains__(self, name: str) -> bool:
        return name in self.entries

    def __len__(self) -> int:
        return len(self.entries)

    def names(self) -> list[str]:
        return list(self.entries)

    def _handle(self, pak_path: str):
        fh = self._handles.get(pak_path)
        if fh is None:
            fh = open(pak_path, "rb")
            self._handles[pak_path] = fh
        return fh

    def read(self, name: str, max_bytes: int | None = None) -> bytes:
        pak_path, entry = self.entries[name]
        return read_entry(self._handle(pak_path), entry, max_bytes)

    def size_of(self, name: str) -> int:
        return self.entries[name][1].uncompressed_size

    def source_pak(self, name: str) -> str:
        return self.entries[name][0]

    def close(self) -> None:
        for fh in self._handles.values():
            fh.close()
        self._handles.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def write_pak(dst_path: str, files: dict[str, bytes], mount: str = DEFAULT_MOUNT) -> None:
    """Write an uncompressed pak v3 archive.

    Mod paks are small, so skipping compression keeps the writer simple and the
    output trivially verifiable.
    """
    if not files:
        raise ValueError("refusing to write an empty pak")

    records: list[tuple[str, PakEntry, bytes]] = []
    tmp_path = dst_path + ".tmp"

    with open(tmp_path, "wb") as out:
        for name, data in files.items():
            digest = hashlib.sha1(data).digest()
            offset = out.tell()
            # Each payload is preceded by a re-serialized entry header whose own
            # offset field is zero - matching how the shipped paks are written.
            out.write(struct.pack("<QQQI", 0, len(data), len(data), COMPRESS_NONE))
            out.write(digest)
            out.write(struct.pack("<BI", 0, 0))
            out.write(data)
            entry = PakEntry(offset, len(data), len(data), COMPRESS_NONE)
            records.append((name, entry, digest))

        index = io.BytesIO()
        _write_string(index, mount)
        index.write(struct.pack("<i", len(records)))
        for name, entry, digest in records:
            _write_string(index, name)
            index.write(struct.pack("<QQQI", entry.offset, entry.compressed_size,
                                    entry.uncompressed_size, COMPRESS_NONE))
            index.write(digest)
            index.write(struct.pack("<BI", 0, 0))
        index_bytes = index.getvalue()

        index_offset = out.tell()
        out.write(index_bytes)
        out.write(struct.pack("<II", PAK_MAGIC, PAK_VERSION))
        out.write(struct.pack("<QQ", index_offset, len(index_bytes)))
        out.write(hashlib.sha1(index_bytes).digest())

    os.replace(tmp_path, dst_path)
