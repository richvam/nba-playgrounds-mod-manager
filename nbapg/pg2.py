"""Reading NBA Playgrounds 2 (UE 4.20) content.

Used to port players into PG1 and by the PG2 manager. This module only reads:
ported art ends up in PG1's override pak through `modmanager`, and PG2's own
mod pak is written by `pg2pkg` for `pg2manager`.

What differs from the PG1 (UE 4.14) code next door:

* **Paks.** `pakchunk0/1-WindowsNoEditor.pak` are version 4 and the
  `_0_P` patch paks version 5. Version 5 stores compression block offsets
  relative to the entry; `upak.read_entry` handles both. Patch paks are listed
  last so their entries win, as in the game.
* **Packages.** Cooked 4.20 packages are split: `.uasset` holds the summary
  and the tables, `.uexp` the export payloads, and `.ubulk` any bulk data
  stored in a separate file (large texture mips). Export serial offsets are
  measured as if `.uexp` followed `.uasset` directly, so the two are joined.
  The summary carries 4.20's extra fields (gatherable text, soft package
  references, searchable names, preload dependencies) and an export entry is
  104 bytes with 64-bit size and offset.
* **Textures.** Platform data is preceded by an FName pixel format and a skip
  offset, and the largest mips live in `.ubulk`.

Only reading is done here; `pg2pkg` rebuilds packages.
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

from . import gamepath, upak, upackage

PG2_STEAM_APP_ID = "726590"
PG2_INSTALL_DIR_NAME = "NBA Playgrounds 2"
PG2_CONTENT_DIR = "NBAPlaygrounds2"
PG2_MOUNT_PREFIX = "../../../NBAPlaygrounds2/Content/"
PLAYERS_DIR = "Characters/Models/Players/"
PARAMETERS_DIR = "Characters/Blueprints/Parameters/"

PACKAGE_FILE_TAG = 0x9E2A83C1
IMPORT_ENTRY_SIZE = 28
EXPORT_ENTRY_SIZE_420 = 104

# FBulkData flags that decide where a payload lives.
BULKDATA_PAYLOAD_AT_END_OF_FILE = 0x0001
BULKDATA_FORCE_INLINE_PAYLOAD = 0x0040
BULKDATA_PAYLOAD_IN_SEPARATE_FILE = 0x0100
BULKDATA_UNUSED = 0x0020

CONFIG_KEY = "pg2_root"


class PG2Error(ValueError):
    pass


# --------------------------------------------------------------------------
# locating the install
# --------------------------------------------------------------------------

def pg2_paks_dir(root: str | os.PathLike) -> Path:
    return Path(root) / PG2_CONTENT_DIR / "Content" / "Paks"


def is_valid_pg2_root(path: str | os.PathLike | None) -> bool:
    if not path:
        return False
    d = pg2_paks_dir(path)
    return d.is_dir() and any(d.glob("pakchunk*-WindowsNoEditor*.pak"))


def normalise_pg2_root(path: str | os.PathLike) -> Path | None:
    """Accept the game root, the inner content folder, or the Paks folder."""
    p = Path(path)
    if not p.exists():
        return None
    if p.is_file():
        p = p.parent
    for candidate in (p, p.parent, p.parent.parent, p.parent.parent.parent):
        if is_valid_pg2_root(candidate):
            return candidate.resolve()
    return None


def detect_pg2_root() -> Path | None:
    candidates: list[Path] = []
    for library in gamepath._steam_libraries():
        common = library / "steamapps" / "common"
        candidates.append(common / PG2_INSTALL_DIR_NAME)
        candidates.append(common / "NBAPlaygrounds2")
        manifest = library / "steamapps" / f"appmanifest_{PG2_STEAM_APP_ID}.acf"
        try:
            text = manifest.read_text(encoding="utf-8", errors="replace")
            m = re.search(r'"installdir"\s*"([^"]+)"', text)
            if m:
                candidates.append(common / m.group(1))
        except OSError:
            pass
    for drive in gamepath._fixed_drives():
        for base in ("SteamLibrary", r"Program Files (x86)\Steam"):
            candidates.append(drive / base / "steamapps" / "common" / PG2_INSTALL_DIR_NAME)
    for candidate in candidates:
        if is_valid_pg2_root(candidate):
            return candidate.resolve()
    return None


def resolve_pg2_root(explicit: str | os.PathLike | None = None) -> Path | None:
    """Manual argument, then saved config, then auto-detection."""
    if explicit:
        found = normalise_pg2_root(explicit)
        if found:
            return found
    saved = gamepath.load_config().get(CONFIG_KEY)
    if saved and is_valid_pg2_root(saved):
        return Path(saved)
    return detect_pg2_root()


def remember_pg2_root(root: str | os.PathLike) -> None:
    cfg = gamepath.load_config()
    cfg[CONFIG_KEY] = str(Path(root).resolve())
    gamepath.save_config(cfg)


def pg2_pak_files(root: str | os.PathLike) -> list[str]:
    """Base chunks first, then `_P` patches, so patches win."""
    d = pg2_paks_dir(root)
    paks = sorted(str(p) for p in d.glob("pakchunk*-WindowsNoEditor*.pak"))
    paks.sort(key=lambda p: ("_P.pak" in p, p))
    if not paks:
        raise PG2Error(f"no NBA Playgrounds 2 paks under {d}")
    return paks


# --------------------------------------------------------------------------
# UE 4.20 packages
# --------------------------------------------------------------------------

@dataclass
class Import420:
    class_package: str
    class_name: str
    outer_index: int
    object_name: str


@dataclass
class Export420:
    class_index: int
    super_index: int
    template_index: int
    outer_index: int
    object_name: str
    flags: int
    serial_size: int
    serial_offset: int


@dataclass
class Package420:
    names: list[str]
    imports: list[Import420]
    exports: list[Export420]
    data: bytes             # .uasset + .uexp joined
    bulk: bytes             # .ubulk, or b""
    header_size: int
    bulk_data_start: int
    package_flags: int
    values: dict = field(default_factory=dict)

    def export_blob(self, index: int) -> bytes:
        e = self.exports[index]
        return self.data[e.serial_offset:e.serial_offset + e.serial_size]

    def resolve(self, package_index: int) -> str:
        """Object name a package index refers to ("" for null)."""
        if package_index < 0:
            i = -package_index - 1
            return self.imports[i].object_name if i < len(self.imports) else ""
        if package_index > 0:
            i = package_index - 1
            return self.exports[i].object_name if i < len(self.exports) else ""
        return ""

    def class_of(self, export: Export420) -> str:
        return self.resolve(export.class_index)

    def import_package(self, package_index: int) -> str:
        """The outermost package path of an import."""
        if package_index >= 0:
            return ""
        entry = self.imports[-package_index - 1]
        while entry.outer_index < 0:
            entry = self.imports[-entry.outer_index - 1]
        return entry.object_name


class _Cur:
    def __init__(self, data: bytes, p: int = 0):
        self.d = data
        self.p = p

    def skip(self, n: int) -> None:
        self.p += n

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.d, self.p)[0]
        self.p += 4
        return v

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.d, self.p)[0]
        self.p += 4
        return v

    def i64(self) -> int:
        v = struct.unpack_from("<q", self.d, self.p)[0]
        self.p += 8
        return v

    def fstring(self) -> str:
        text, used = upackage.decode_fstring(self.d, self.p)
        self.p += used
        return text


def read_package_420(uasset: bytes, uexp: bytes = b"", ubulk: bytes = b"") -> Package420:
    """Parse a cooked, unversioned UE 4.20 package split into .uasset/.uexp."""
    if len(uasset) < 64 or struct.unpack_from("<I", uasset, 0)[0] != PACKAGE_FILE_TAG:
        raise PG2Error("not an Unreal package")
    c = _Cur(uasset)
    c.u32()
    legacy = c.i32()
    if legacy > -7:
        raise PG2Error(f"legacy version {legacy} is older than UE 4.20 packages")
    if legacy != -4:
        c.i32()                               # LegacyUE3Version
    c.i32(); c.i32()                          # FileVersionUE4 / licensee (0 when unversioned)
    custom = c.i32()
    if not 0 <= custom <= 4096:
        raise PG2Error("implausible custom version count")
    c.p += custom * 20
    v: dict = {}
    v["total_header_size"] = c.i32()
    c.fstring()                               # FolderName
    v["package_flags"] = c.u32()
    v["name_count"], v["name_offset"] = c.i32(), c.i32()
    v["gatherable_count"], v["gatherable_offset"] = c.i32(), c.i32()
    v["export_count"], v["export_offset"] = c.i32(), c.i32()
    v["import_count"], v["import_offset"] = c.i32(), c.i32()
    v["depends_offset"] = c.i32()
    v["soft_refs_count"], v["soft_refs_offset"] = c.i32(), c.i32()
    v["searchable_names_offset"] = c.i32()
    v["thumbnail_offset"] = c.i32()
    c.p += 16                                 # guid
    gens = c.i32()
    c.p += 8 * max(gens, 0)
    for _ in range(2):                        # saved-by / compatible engine version
        c.p += 2 + 2 + 2 + 4
        c.fstring()
    c.u32()                                   # compression flags
    chunks = c.i32()                          # compressed chunks (always 0 when cooked)
    c.p += 16 * chunks
    v["package_source"] = c.u32()
    for _ in range(c.i32()):
        c.fstring()
    v["asset_registry_offset"] = c.i32()
    v["bulk_data_start_offset"] = c.i64()
    v["world_tile_offset"] = c.i32()
    chunk_ids = c.i32()
    c.p += 4 * chunk_ids
    v["preload_count"], v["preload_offset"] = c.i32(), c.i32()
    if c.p != v["name_offset"]:
        raise PG2Error(f"summary ends at {c.p}, name table starts at {v['name_offset']}")

    names: list[str] = []
    q = v["name_offset"]
    for _ in range(v["name_count"]):
        text, used = upackage.decode_fstring(uasset, q)
        q += used + 4
        names.append(text)

    def fname(i: int, n: int) -> str:
        base = names[i] if 0 <= i < len(names) else f"?{i}"
        return base if n == 0 else f"{base}_{n - 1}"

    imports = []
    for i in range(v["import_count"]):
        b = v["import_offset"] + i * IMPORT_ENTRY_SIZE
        cp0, cp1, cn0, cn1, outer, on0, on1 = struct.unpack_from("<iiiiiii", uasset, b)
        imports.append(Import420(fname(cp0, cp1), fname(cn0, cn1), outer, fname(on0, on1)))

    exports = []
    for i in range(v["export_count"]):
        b = v["export_offset"] + i * EXPORT_ENTRY_SIZE_420
        cls, sup, tmpl, outer, n0, n1 = struct.unpack_from("<iiiiii", uasset, b)
        flags = struct.unpack_from("<I", uasset, b + 24)[0]
        size, offset = struct.unpack_from("<qq", uasset, b + 28)
        exports.append(Export420(cls, sup, tmpl, outer, fname(n0, n1), flags, size, offset))

    header = v["total_header_size"]
    data = uasset[:header] + uexp if uexp else uasset
    for e in exports:
        if e.serial_offset < header or e.serial_offset + e.serial_size > len(data):
            if uexp or e.serial_size:
                raise PG2Error(f"export {e.object_name} lies outside the package data")
    return Package420(names, imports, exports, data, ubulk, header,
                      v["bulk_data_start_offset"], v["package_flags"], v)


# --------------------------------------------------------------------------
# the archive
# --------------------------------------------------------------------------

class PG2Archive:
    """The PG2 paks as one read-only namespace, addressed by content path.

    Paths are relative to `NBAPlaygrounds2/Content/` and carry no extension:
    `Characters/Models/Players/007_Bill_Russell/007_Bill_Russell_Head`.
    """

    def __init__(self, root: str | os.PathLike):
        found = normalise_pg2_root(root)
        if found is None:
            raise PG2Error(f"{root} is not an NBA Playgrounds 2 install")
        self.root = found
        self.pak_paths = pg2_pak_files(found)
        # Each PG2 pak has its own mount point ("../../../" for chunk 0,
        # "../../../NBAPlaygrounds2/Content/" for chunk 1), so the paks are
        # indexed one by one rather than through upak.PakArchive, which
        # assumes a single mount.
        self.files: dict[str, tuple[str, upak.PakEntry]] = {}
        for pak in self.pak_paths:
            mount, entries = upak.read_index(pak)
            for name, entry in entries.items():
                full = mount + name
                if full.startswith(PG2_MOUNT_PREFIX):
                    self.files[full[len(PG2_MOUNT_PREFIX):]] = (pak, entry)
        self._handles: dict[str, object] = {}
        self._players: list[PG2Player] | None = None

    def close(self) -> None:
        for fh in self._handles.values():
            fh.close()
        self._handles.clear()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def has(self, path: str) -> bool:
        return path + ".uasset" in self.files

    def read_file(self, rel: str) -> bytes:
        pak, entry = self.files[rel]
        fh = self._handles.get(pak)
        if fh is None:
            fh = self._handles[pak] = open(pak, "rb")   # read-only, always
        return upak.read_entry(fh, entry)

    def package(self, path: str) -> Package420:
        if not self.has(path):
            raise PG2Error(f"{path} is not in the PG2 paks")
        uasset = self.read_file(path + ".uasset")
        uexp = self.read_file(path + ".uexp") if path + ".uexp" in self.files else b""
        ubulk = self.read_file(path + ".ubulk") if path + ".ubulk" in self.files else b""
        return read_package_420(uasset, uexp, ubulk)

    def texture(self, path: str) -> Image.Image:
        return decode_texture_420(self.package(path))

    # ------------------------------------------------------------- players

    def players(self) -> list["PG2Player"]:
        if self._players is None:
            self._players = list_players(self)
        return self._players


# --------------------------------------------------------------------------
# Texture2D
# --------------------------------------------------------------------------

PIXEL_FORMATS = ("PF_DXT1", "PF_DXT3", "PF_DXT5", "PF_BC4", "PF_BC5",
                 "PF_B8G8R8A8", "PF_G8")


@dataclass
class Mip420:
    width: int
    height: int
    flags: int
    size: int
    payload: bytes


@dataclass
class Texture420:
    pixel_format: str
    width: int
    height: int
    mips: list[Mip420]


def parse_texture_420(pkg: Package420) -> Texture420:
    """Find the Texture2D export and read its first cooked platform data."""
    for i, e in enumerate(pkg.exports):
        if pkg.class_of(e) not in ("Texture2D", "TextureCube", "LightMapTexture2D"):
            continue
        blob = pkg.export_blob(i)
        for fmt in PIXEL_FORMATS:
            needle = struct.pack("<i", len(fmt) + 1) + fmt.encode() + b"\x00"
            at = blob.find(needle)
            while at >= 0:
                tex = (_try_platform_data(pkg, blob, at, fmt, True)
                       or _try_platform_data(pkg, blob, at, fmt, False))
                if tex is not None:
                    return tex
                at = blob.find(needle, at + 1)
    raise PG2Error("no Texture2D platform data found")


def _try_platform_data(pkg: Package420, blob: bytes, at: int, fmt: str,
                       has_depth: bool) -> Texture420 | None:
    """Mips in PG2's 4.20 build also carry SizeZ after SizeX/SizeY."""
    if at < 12:
        return None
    sx, sy, slices = struct.unpack_from("<iii", blob, at - 12)
    if not (0 < sx <= 16384 and 0 < sy <= 16384 and slices == 1):
        return None
    c = _Cur(blob, at + 4 + len(fmt) + 1)
    try:
        c.i32()                                    # FirstMipToSerialize
        count = c.i32()
        if not 0 < count <= 16:
            return None
        mips = []
        for _ in range(count):
            c.i32()                                # bCooked
            flags = c.u32()
            c.i32()                                # element count
            size = c.i32()
            offset = c.i64()
            if flags & BULKDATA_UNUSED or size <= 0:
                payload = b""
            elif flags & BULKDATA_PAYLOAD_IN_SEPARATE_FILE:
                # Stored relative to BulkDataStartOffset, so the first .ubulk
                # mip reads as -BulkDataStartOffset (checked on shipped textures).
                start = offset + pkg.bulk_data_start
                payload = pkg.bulk[start:start + size]
            elif flags & BULKDATA_PAYLOAD_AT_END_OF_FILE:
                start = offset + pkg.bulk_data_start
                payload = pkg.data[start:start + size]
            else:
                payload = blob[c.p:c.p + size]
                c.p += size
            w, h = c.i32(), c.i32()
            if has_depth and c.i32() != 1:
                return None
            if w <= 0 or h <= 0:
                return None
            mips.append(Mip420(w, h, flags, size, payload))
    except struct.error:
        return None
    from . import uasset
    if any(fmt in uasset.PIXEL_FORMATS and m.size != uasset.expected_size(fmt, m.width, m.height)
           for m in mips if m.size > 0):
        return None
    usable = [m for m in mips if m.payload and len(m.payload) == m.size]
    if not usable:
        return None
    return Texture420(fmt, sx, sy, usable)


def decode_mip_420(fmt: str, mip: Mip420) -> Image.Image:
    from . import uasset
    if fmt == "PF_G8":
        return Image.frombytes("L", (mip.width, mip.height), mip.payload).convert("RGBA")
    fake = uasset.Texture(fmt, mip.width, mip.height, 0,
                          [uasset.Mip(0, 0, mip.size, 0, mip.width, mip.height, 0)],
                          0, mip.size)
    return uasset.decode_mip(mip.payload, fake, fake.mips[0])


def decode_texture_420(pkg: Package420, max_size: int | None = None) -> Image.Image:
    """Top mip (or the largest one not wider than `max_size`) as RGBA."""
    tex = parse_texture_420(pkg)
    mips = tex.mips
    if max_size:
        small = [m for m in mips if max(m.width, m.height) <= max_size]
        if small:
            mips = small
    return decode_mip_420(tex.pixel_format, mips[0])


# --------------------------------------------------------------------------
# tagged properties
# --------------------------------------------------------------------------

def read_properties(pkg: Package420, export_index: int) -> dict[str, object]:
    """Best-effort flat read of an export's simple tagged properties.

    Ints, floats, bools, bytes/enums, names and strings are decoded; text
    properties yield their source string; anything else is skipped by size.
    Array indices other than 0 are stored as `Name[i]`.
    """
    out: dict[str, object] = {}
    try:
        _parse_tags(pkg, pkg.export_blob(export_index), 0, out)
    except (struct.error, IndexError, PG2Error):
        pass                     # keep whatever was read before the problem
    return out


# Structs serialised natively (no tags inside), and how to read them.
_NATIVE_STRUCTS = {
    "LinearColor": "<4f",
    "Vector": "<3f",
    "Vector2D": "<2f",
    "Rotator": "<3f",
    "Color": "<4B",
    "Guid": None,
    "IntPoint": "<2i",
}


def _parse_tags(pkg: Package420, blob: bytes, p: int, out: dict) -> int:
    """Read a tag list into `out` (nested dicts/lists); returns end offset."""
    names = pkg.names

    def fname(off: int) -> str:
        i, n = struct.unpack_from("<ii", blob, off)
        if not 0 <= i < len(names):
            raise PG2Error("bad name index")
        return names[i] if n == 0 else f"{names[i]}_{n - 1}"

    while p + 8 <= len(blob):
        name = fname(p)
        p += 8
        if name == "None":
            return p
        kind = fname(p)
        p += 8
        size, index = struct.unpack_from("<ii", blob, p)
        p += 8
        extra = None
        if kind == "StructProperty":
            extra = fname(p)
            p += 8 + 16
        elif kind == "BoolProperty":
            extra = blob[p] != 0
            p += 1
        elif kind in ("ByteProperty", "EnumProperty", "ArrayProperty", "SetProperty"):
            extra = fname(p)
            p += 8
        elif kind == "MapProperty":
            p += 16
        has_guid = blob[p]
        p += 1 + (16 if has_guid else 0)
        value_at = p
        p += size
        key = name if index == 0 else f"{name}[{index}]"
        value = _tag_value(pkg, blob, kind, extra, value_at, size, fname)
        if value is not None:
            out[key] = value
    return p


def _struct_value(pkg, blob, struct_name, at, size):
    fmt = _NATIVE_STRUCTS.get(struct_name, "tagged")
    if fmt is None:
        return None
    if fmt != "tagged":
        return struct.unpack_from(fmt, blob, at)
    inner: dict = {}
    _parse_tags(pkg, blob, at, inner)
    return inner


def _tag_value(pkg, blob, kind, extra, at, size, fname):
    if kind == "IntProperty":
        return struct.unpack_from("<i", blob, at)[0]
    if kind == "FloatProperty":
        return struct.unpack_from("<f", blob, at)[0]
    if kind == "BoolProperty":
        return extra
    if kind in ("ByteProperty", "EnumProperty"):
        return blob[at] if size == 1 else fname(at)
    if kind == "NameProperty":
        return fname(at)
    if kind == "StrProperty":
        return upackage.decode_fstring(blob, at)[0]
    if kind == "SoftObjectProperty":
        # 4.20 FSoftObjectPath: asset path FName + sub-path FString.
        return fname(at)
    if kind == "TextProperty":
        return _text_source(blob, at, size)
    if kind == "ObjectProperty":
        return pkg.resolve(struct.unpack_from("<i", blob, at)[0])
    if kind == "StructProperty":
        return _struct_value(pkg, blob, extra, at, size)
    if kind == "ArrayProperty" and extra == "StructProperty":
        count = struct.unpack_from("<i", blob, at)[0]
        q = at + 4
        q += 8 + 8 + 8                    # inner tag: name, type, size+index
        inner_struct = fname(q)
        q += 8 + 16 + 1
        items = []
        for _ in range(max(count, 0)):
            if inner_struct in _NATIVE_STRUCTS:
                fmt = _NATIVE_STRUCTS[inner_struct]
                if fmt is None:
                    q += 16
                    continue
                items.append(struct.unpack_from(fmt, blob, q))
                q += struct.calcsize(fmt)
            else:
                element: dict = {}
                q = _parse_tags(pkg, blob, q, element)
                items.append(element)
        return items
    if kind == "ArrayProperty" and extra in ("IntProperty", "FloatProperty", "ObjectProperty"):
        count = struct.unpack_from("<i", blob, at)[0]
        fmt = "<f" if extra == "FloatProperty" else "<i"
        vals = [struct.unpack_from(fmt, blob, at + 4 + 4 * i)[0] for i in range(count)]
        return [pkg.resolve(v) for v in vals] if extra == "ObjectProperty" else vals
    return None


def material_parameters(pkg: Package420) -> dict[str, object]:
    """A material instance's vector, scalar and texture parameters by name.

    Vectors come back as linear (r, g, b, a), textures as content paths.
    """
    props = read_properties(pkg, 0) if pkg.exports else {}
    out: dict[str, object] = {}
    for array, value_key in (("ScalarParameterValues", "ParameterValue"),
                             ("VectorParameterValues", "ParameterValue"),
                             ("TextureParameterValues", "ParameterValue")):
        for element in props.get(array, []) or []:
            if not isinstance(element, dict):
                continue
            info = element.get("ParameterInfo") or {}
            name = info.get("Name") if isinstance(info, dict) else None
            name = name or element.get("ParameterName")
            if name and value_key in element:
                out[name] = element[value_key]
    parent = props.get("Parent")
    if parent:
        out["__parent__"] = parent
    return out


def _text_source(blob: bytes, at: int, size: int) -> str:
    """FText: flags(4) history(1) [namespace key source] - take the last string."""
    try:
        history = struct.unpack_from("<b", blob, at + 4)[0]
        if history == -1:
            has = struct.unpack_from("<i", blob, at + 5)[0]
            return upackage.decode_fstring(blob, at + 9)[0] if has else ""
        if history == 0:
            p = at + 5
            parts = []
            for _ in range(3):
                text, used = upackage.decode_fstring(blob, p)
                parts.append(text)
                p += used
            return parts[2]
    except struct.error:
        pass
    return ""


# --------------------------------------------------------------------------
# players
# --------------------------------------------------------------------------

def normalise_name(name: str) -> str:
    """`007_Bill_Russell` / "Bill Russell" -> "billrussell"."""
    name = re.sub(r"^\d{3}_", "", name)
    return re.sub(r"[^a-z0-9]", "", name.lower())


def pretty_name(folder: str) -> str:
    return re.sub(r"^\d{3}_", "", folder).replace("_", " ").strip()


@dataclass
class PG2Player:
    folder: str                 # "521_Michael_Jordan"
    index: int                  # 521
    name: str                   # "Michael Jordan"
    first_name: str = ""
    last_name: str = ""
    short_name: str = ""
    textures: dict[str, str] = field(default_factory=dict)   # role -> content path
    head_mesh: str = ""
    head_material: str = ""   # the skin material instance worn by the head
    parameters: str = ""        # content path of the Parameters blueprint, if any
    in_pg1: bool = False

    @property
    def key(self) -> str:
        return normalise_name(self.name)


# Role of each PG2 texture, by suffix. PG2 uses several spellings.
TEXTURE_ROLES = (
    ("albedo", re.compile(r"(?i)(_head)?(_new)?_(a|d|albedo|diffuse|basecolor)$")),
    ("normal", re.compile(r"(?i)(_head)?(_new)?_n$")),
    ("mask", re.compile(r"(?i)(_head)?(_new)?_masks?$")),
    ("ao", re.compile(r"(?i)(_head)?(_new)?_ao$")),
)


def classify_texture(stem: str) -> str:
    for role, pattern in TEXTURE_ROLES:
        if pattern.search(stem):
            return role
    return ""


def list_players(archive: PG2Archive) -> list[PG2Player]:
    """Every PG2 player folder with the face textures it ships."""
    folders: dict[str, dict[str, str]] = {}
    for rel in archive.files:
        if not rel.startswith(PLAYERS_DIR) or not rel.endswith(".uasset"):
            continue
        parts = rel[len(PLAYERS_DIR):].split("/")
        if len(parts) != 2 or not re.match(r"^\d{3}_", parts[0]):
            continue
        folders.setdefault(parts[0], {})[parts[1].removesuffix(".uasset")] = \
            rel.removesuffix(".uasset")

    params = {normalise_name(rel.rsplit("/", 1)[-1].removesuffix(".uasset")):
              rel.removesuffix(".uasset")
              for rel in archive.files
              if rel.startswith(PARAMETERS_DIR) and rel.endswith(".uasset")}

    players = []
    for folder, stems in sorted(folders.items()):
        player = PG2Player(folder=folder, index=int(folder[:3]), name=pretty_name(folder))
        for stem, path in stems.items():
            low = stem.lower()
            if re.search(r"_head(_?skel\w*|_?mesh|_medium)?$", low):
                player.head_mesh = path
                continue
            if ("head_mat" in low or (low.startswith("m_char_skin_") and "_body_" not in low)
                    or low == folder.lower() + "_mat"):
                if not player.head_material or "head" in low:
                    player.head_material = path
                continue
            # Jersey and shoe art share the folder; only the face is wanted.
            if any(word in low for word in ("shirt", "short", "shoe", "cloth", "_icon",
                                            "_assoc", "_city", "_statement", "_mat",
                                            "_inst", "eyes")):
                continue
            role = classify_texture(stem)
            if role and role not in player.textures:
                player.textures[role] = path
        player.parameters = params.get(normalise_name(folder), "")
        if not player.textures and not player.head_mesh:
            continue
        # The folder name is sometimes mangled ("035_KevinGarnett",
        # "052_Spudd_Webb"); the blueprint's CharacterName is the real one.
        details = player_details(archive, player)
        if isinstance(details.get("CharacterName"), str) and details["CharacterName"].strip():
            player.name = details["CharacterName"].strip()
        player.short_name = str(details.get("ShortCharacterName") or "")
        first, _, last = player.name.partition(" ")
        player.first_name, player.last_name = first, last
        players.append(player)
    return players


def mark_in_pg1(players: list[PG2Player], pg1_names) -> None:
    """Flag players whose name already appears in PG1's roster."""
    known = {normalise_name(n) for n in pg1_names}
    for p in players:
        p.in_pg1 = p.key in known


# PG2 card ratings are 0-100 (Bill Russell: SPD 62, BLK 75); PG1's card shows
# 0-10 and keeps separate 0-100 gameplay ratings. Both are filled from PG2's
# card value: card = round(value / 10), gameplay = value. The gameplay link is
# an inference by name (DNK -> DunkStat, ...), not something PG2 states.
CARD_TO_GAMEPLAY = {
    "DNK": ("DunkStat",),
    "PT2": ("TwoPointShotStat",),
    "PT3": ("OtherSideShotStat", "ThreePointContest"),
    "STL": ("StealStat",),
    "BLK": ("BlockStat",),
    "RBD": ("ReboundStat",),
    "SPD": (),
    "STM": (),
}

# Same meaning in both games; PG1 spells one of them "RebundsPerGame".
DIRECT_FIELDS = {
    "HeightFeet": "HeightFeet", "HeightInches": "HeightInches", "Weight": "Weight",
    "MinutesPerGame": "MinutesPerGame", "PointsPerGame": "PointsPerGame",
    "ReboundsPerGame": "RebundsPerGame", "Assits": "Assits", "Blocks": "Blocks",
    "FieldGoalPercent": "FieldGoalPercent", "ThreePointPercent": "ThreePointPercent",
    "FreeThrowPercent": "FreeThrowPercent",
}


def pg1_stat_edits(details: dict) -> dict[str, float]:
    """PG1 field edits derived from a PG2 Parameters blueprint's properties."""
    edits: dict[str, float] = {}
    for card, gameplay in CARD_TO_GAMEPLAY.items():
        value = details.get(card)
        if isinstance(value, (int, float)) and value >= 0:
            edits[card] = max(0, min(10, round(value / 10)))
            for key in gameplay:
                edits[key] = max(0, min(100, int(value)))
    for src, dst in DIRECT_FIELDS.items():
        value = details.get(src)
        if isinstance(value, (int, float)) and value >= 0:     # PG2 uses -1 for "n/a"
            edits[dst] = value
    feet, inches, weight = (details.get(k) for k in ("HeightFeet", "HeightInches", "Weight"))
    if isinstance(feet, int) and isinstance(inches, int):
        cm = round((feet * 12 + inches) * 2.54)
        edits["DisplayHeightFeet"], edits["DisplayHeightInches"] = cm // 100, cm % 100
    if isinstance(weight, (int, float)) and weight > 0:
        edits["DisplayWeight"] = round(weight * 0.4536)
    return edits

def player_details(archive: PG2Archive, player: PG2Player) -> dict[str, object]:
    """Name and simple numeric properties from the PG2 Parameters blueprint.

    Best effort: returns {} if the blueprint is missing or unreadable.
    """
    if not player.parameters:
        return {}
    try:
        pkg = archive.package(player.parameters)
    except Exception:
        return {}
    out: dict[str, object] = {}
    for i, e in enumerate(pkg.exports):
        if e.object_name.startswith("Default__"):
            out.update(read_properties(pkg, i))
    return out


def resolved_material_parameters(archive: "PG2Archive", path: str,
                                 max_hops: int = 6) -> dict[str, object]:
    """Material parameters with the parent chain filled in (child wins)."""
    merged: dict[str, object] = {}
    current = path
    for _ in range(max_hops):
        if not current or not archive.has(current):
            break
        pkg = archive.package(current)
        params = material_parameters(pkg)
        for key, value in params.items():
            merged.setdefault(key, value)
        parent = params.get("__parent__")
        current = ""
        if parent:
            for imp in pkg.imports:
                if imp.object_name == parent and imp.class_name != "Package":
                    i = pkg.imports.index(imp)
                    package = pkg.import_package(-(i + 1))
                    if package.startswith("/Game/"):
                        current = package[len("/Game/"):]
                    break
    merged.pop("__parent__", None)
    return merged


# --------------------------------------------------------------------------
# SkeletalMesh LOD0 (experimental, heuristic)
# --------------------------------------------------------------------------

@dataclass
class Section420:
    material_index: int
    first_triangle: int
    num_triangles: int
    base_vertex: int
    num_vertices: int
    bone_map: list
    max_influences: int


@dataclass
class HeadMesh420:
    positions: "object"      # (V, 3) float32
    uvs: "object"            # (V, 2) float32
    indices: "object"        # (T, 3) uint32
    # Filled by the full LOD parse (None when only the heuristic one worked):
    normals: "object" = None         # (V, 3) float32, outward
    tangents: "object" = None        # (V, 3) float32
    tangent_sign: "object" = None    # (V,) +1 / -1 (binormal sign)
    bones: "object" = None           # (V, 4) int, skeleton bone indices
    weights: "object" = None         # (V, 4) uint8, rows sum to 255
    sections: list = field(default_factory=list)          # [Section420]
    bone_names: list = field(default_factory=list)
    material_slots: list = field(default_factory=list)    # [(slot name, material object)]


def _parse_lod0_420(pkg: Package420, blob: bytes) -> HeadMesh420:
    """Forward parse of a 4.20 cooked SkeletalMesh's first LOD.

    Layout (lands exactly on every buffer header of the PG2 heads checked):

        ... FReferenceSkeleton: TArray<FMeshBoneInfo (FName, i32 parent)>,
            TArray<FTransform (quat, vec3, vec3 floats)>, TMap<FName, i32>
        i32 bCooked, i32 NumLODs
        FSkeletalMeshLODRenderData:
          strip(2) TArray<FSkelMeshRenderSection>:
              strip(2) u16 Material, u32 BaseIndex, u32 NumTriangles,
              i32 bRecomputeTangent, i32 bCastShadow, u32 BaseVertexIndex,
              TArray<64-byte cloth mapping>, TArray<u16> BoneMap,
              i32 NumVertices, i32 MaxBoneInfluences, i16 ClothAssetIndex,
              FGuid + i32 (clothing data), TArray<u32> DupVertData,
              TArray<(u32, u32)> DupVertIndexData, i32 bDisabled
          u8 DataTypeSize + bulk indices
          TArray<u16> ActiveBoneIndices, TArray<u16> RequiredBones
          FPositionVertexBuffer: i32 Stride, i32 N, bulk (12, N)
          FStaticMeshVertexBuffer: strip(2) i32 NumTexCoords, i32 N,
              i32 bFullPrecisionUVs, i32 bHighPrecisionTangents,
              bulk tangents (int8 x4 TangentX, int8 x4 TangentZ), bulk UVs
          FSkinWeightVertexBuffer: strip(2) i32 bExtraBoneInfluences, i32 N,
              bulk (u8 x4 section-local bone, u8 x4 weight)

    PG2 packs normals as *signed* bytes (x / 127); PG1 (4.14) as unsigned
    (x / 127.5 - 1).
    """
    import numpy as np

    root = pkg.names.index("Root") if "Root" in pkg.names else -1
    at = -1
    for p in range(0, len(blob) - 16):
        count, name, number, parent = struct.unpack_from("<iiii", blob, p)
        if name == root and number == 0 and parent == -1 and 1 <= count <= 1024:
            at = p
            break
    if at < 0:
        raise PG2Error("reference skeleton not found")
    c = _Cur(blob, at)
    bone_names = []
    for _ in range(c.i32()):
        bone_names.append(pkg.names[c.i32()])
        c.i32()
        c.i32()
    nb = len(bone_names)
    if c.i32() != nb:
        raise PG2Error("reference pose does not match the bone list")
    c.p += 40 * nb
    c.skip(12 * c.i32())

    slots = []
    for k in range(1, 33):
        q = at - 4 - 36 * k
        if q >= 0 and struct.unpack_from("<i", blob, q)[0] == k:
            for j in range(k):
                ref, name = struct.unpack_from("<ii", blob, q + 4 + 36 * j)
                slots.append((pkg.names[name] if 0 <= name < len(pkg.names) else "",
                              pkg.resolve(ref)))
            break

    if c.i32() != 1:
        raise PG2Error("not a cooked mesh")
    if not 1 <= c.i32() <= 16:
        raise PG2Error("implausible LOD count")
    c.p += 2
    sections = []
    for _ in range(c.i32()):
        c.p += 2
        material = struct.unpack_from("<H", blob, c.p)[0]
        c.p += 2
        base_index, num_tris = c.u32(), c.u32()
        c.i32()
        c.i32()
        base_vertex = c.u32()
        c.skip(64 * c.i32())
        nmap = c.i32()
        bone_map = list(struct.unpack_from(f"<{nmap}H", blob, c.p))
        c.p += 2 * nmap
        num_vertices, max_inf = c.i32(), c.i32()
        c.p += 2 + 16 + 4
        c.skip(4 * c.i32())
        c.skip(8 * c.i32())
        c.i32()
        sections.append(Section420(material, base_index // 3, num_tris, base_vertex,
                                   num_vertices, bone_map, max_inf))
    size = blob[c.p]
    c.p += 1
    es, count = c.i32(), c.i32()
    if es != size or es not in (2, 4):
        raise PG2Error("index buffer header mismatch")
    indices = np.frombuffer(blob, "<u2" if es == 2 else "<u4", count, c.p).astype(np.uint32)
    c.p += es * count
    c.skip(2 * c.i32())                  # ActiveBoneIndices
    c.skip(2 * c.i32())                  # RequiredBones
    stride, n = c.i32(), c.i32()
    if (stride, c.i32(), c.i32()) != (12, 12, n):
        raise PG2Error("position buffer header mismatch")
    positions = np.frombuffer(blob, "<f4", 3 * n, c.p).reshape(n, 3).copy()
    c.p += 12 * n
    c.p += 2
    _num_tex, n2, full_uv, high_tan = c.i32(), c.i32(), c.i32(), c.i32()
    if n2 != n:
        raise PG2Error("vertex buffer header mismatch")
    t_size, t_count = c.i32(), c.i32()
    tan = np.frombuffer(blob, np.int8, t_size * t_count, c.p).reshape(n, t_size)
    c.p += t_size * t_count
    if high_tan:
        words = tan.copy().view("<i2").astype(np.float32) / 32767.0
        tx, tz = words[:, 0:3], words[:, 4:7]
        sign = np.where(words[:, 7] < 0, -1, 1)
    else:
        tx = tan[:, 0:3].astype(np.float32) / 127.0
        tz = tan[:, 4:7].astype(np.float32) / 127.0
        sign = np.where(tan[:, 7] < 0, -1, 1)
    uv_size, uv_count = c.i32(), c.i32()
    rows = np.frombuffer(blob, np.uint8, uv_size * uv_count, c.p).reshape(n, -1)
    c.p += uv_size * uv_count
    width = 8 if full_uv else 4
    uvs = np.frombuffer(rows[:, :width].tobytes(), "<f4" if full_uv else "<f2"
                        ).reshape(n, 2).astype(np.float32)
    c.p += 2
    _extra, n3 = c.i32(), c.i32()
    w_size, w_count = c.i32(), c.i32()
    if n3 != n or w_count != n or w_size not in (8, 16):
        raise PG2Error("skin weight buffer header mismatch")
    inf = w_size // 2
    raw = np.frombuffer(blob, np.uint8, w_size * n, c.p).reshape(n, w_size)
    local, weights = raw[:, :inf].astype(np.int64), raw[:, inf:].copy()
    bones = np.zeros_like(local)
    for s in sections:
        lo, hi = s.base_vertex, s.base_vertex + s.num_vertices
        bm = np.array(s.bone_map or [0], np.int64)
        bones[lo:hi] = bm[np.clip(local[lo:hi], 0, len(bm) - 1)]
    if inf > 4:                          # keep the four strongest influences
        order = np.argsort(-weights.astype(np.int64), axis=1, kind="stable")[:, :4]
        bones = np.take_along_axis(bones, order, 1)
        w4 = np.take_along_axis(weights, order, 1).astype(np.int64)
        w4[:, 0] += 255 - w4.sum(1)
        weights = w4.astype(np.uint8)

    def unit(v):
        return (v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-8)
                ).astype(np.float32)

    return HeadMesh420(positions, uvs, indices.reshape(-1, 3), unit(tz), unit(tx),
                       sign.astype(np.int8), bones, weights.astype(np.uint8), sections,
                       bone_names, slots)


def read_skeletal_lod0(pkg: Package420) -> HeadMesh420:
    """Geometry, skinning and sections of the first LOD of a 4.20 SkeletalMesh.

    Parsed forward from the reference skeleton (`_parse_lod0_420`), then
    validated: every index in range, UVs in 0..1, weights summing to 255, bone
    indices inside the skeleton, section triangle counts adding up. When that
    fails, the older heuristic reader locates the position / UV / index
    buffers by their own headers and returns geometry only (no skinning).
    """
    import numpy as np

    index = next((i for i, e in enumerate(pkg.exports)
                  if pkg.class_of(e) == "SkeletalMesh"), None)
    if index is None:
        raise PG2Error("no SkeletalMesh export")
    blob = pkg.export_blob(index)
    try:
        mesh = _parse_lod0_420(pkg, blob)
        n = len(mesh.positions)
        if (mesh.indices.size and int(mesh.indices.max()) < n
                and float(mesh.uvs.min()) >= -0.01 and float(mesh.uvs.max()) <= 1.01
                and bool(np.all(mesh.weights.astype(int).sum(1) == 255))
                and int(mesh.bones.max()) < len(mesh.bone_names)
                and sum(s.num_triangles for s in mesh.sections) == len(mesh.indices)):
            return mesh
    except (PG2Error, struct.error, ValueError, IndexError):
        pass
    return _read_skeletal_lod0_heuristic(blob)


def _read_skeletal_lod0_heuristic(blob: bytes) -> HeadMesh420:
    """Positions, UV0 and triangles located by their self-describing headers.

    * position buffer: `Stride=12, NumVertices=N` then a bulk array
      `ElementSize=12, Count=N`; the first such run in the export is LOD0;
    * static vertex buffer right after it: strip flags (2 bytes),
      `NumTexCoords, NumVertices, bFullPrecisionUVs, bHighPrecisionTangents`,
      the tangent bulk array, then the UV bulk array;
    * index buffer shortly before the positions: `DataTypeSize(u8)` followed by
      a bulk array of 2- or 4-byte indices, all below N.
    """
    import numpy as np


    pos_at = n = -1
    for p in range(0, len(blob) - 16):
        if blob[p] != 12:
            continue
        s, count, s2, count2 = struct.unpack_from("<iiii", blob, p)
        if s == 12 and s2 == 12 and count == count2 and 3 <= count < 1_000_000 \
                and p + 16 + 12 * count <= len(blob):
            pos_at, n = p, count
            break
    if pos_at < 0:
        raise PG2Error("position buffer not found")
    positions = np.frombuffer(blob, "<f4", 3 * n, pos_at + 16).reshape(n, 3).copy()

    q = pos_at + 16 + 12 * n + 2
    num_tex, verts, full_uv, _high = struct.unpack_from("<iiii", blob, q)
    if verts != n or not 1 <= num_tex <= 8:
        raise PG2Error("vertex buffer header does not match the positions")
    q += 16
    tan_size, tan_count = struct.unpack_from("<ii", blob, q)
    q += 8 + tan_size * tan_count
    uv_size, uv_count = struct.unpack_from("<ii", blob, q)
    q += 8
    raw = blob[q:q + uv_size * uv_count]
    per_vertex = len(raw) // n
    if per_vertex <= 0:
        raise PG2Error("UV buffer is empty")
    rows = np.frombuffer(raw[:per_vertex * n], np.uint8).reshape(n, per_vertex)
    dtype = "<f4" if full_uv else "<f2"
    width = 8 if full_uv else 4
    uvs = np.frombuffer(rows[:, :width].tobytes(), dtype).reshape(n, 2).astype(np.float32)

    indices = None
    for o in range(pos_at - 9, max(pos_at - 4096, 0), -1):
        size = blob[o]
        if size not in (2, 4):
            continue
        es, count = struct.unpack_from("<ii", blob, o + 1)
        end = o + 9 + es * count
        if es == size and count > 0 and count % 3 == 0 and end <= pos_at \
                and pos_at - end < 1024:
            arr = np.frombuffer(blob, "<u2" if es == 2 else "<u4", count, o + 9)
            if arr.max() < n:
                indices = arr.astype(np.uint32).reshape(-1, 3)
                break
    if indices is None:
        # Wider search: the index buffer can sit further back.
        for o in range(0, pos_at - 9):
            size = blob[o]
            if size not in (2, 4):
                continue
            es, count = struct.unpack_from("<ii", blob, o + 1)
            if es == size and count > 0 and count % 3 == 0 and o + 9 + es * count <= pos_at:
                arr = np.frombuffer(blob, "<u2" if es == 2 else "<u4", count, o + 9)
                if arr.max() == n - 1:
                    indices = arr.astype(np.uint32).reshape(-1, 3)
    if indices is None:
        raise PG2Error("index buffer not found")
    return HeadMesh420(positions, uvs, indices)
