"""Decoding and replacing NBA Playgrounds 2 (UE 4.20) textures.

A cooked texture's payload, after its tagged properties:

    FName PF_xxx, int64 skip offset
    int32 SizeX, SizeY, slices (6 for a cube)
    FString "PF_xxx", int32 first mip to serialise, int32 mip count
    per mip: int32 cooked, bulk record (flags, count, size, int64 offset),
             [payload when inline], int32 width, height, depth
    FName None

The 191 texture assets that only the base paks hold (never a patch pak) were cooked
by an older engine: int32 skip offset and no mip depth. They are read and
written in that layout, but a 4.20 loader does not expect it, so they are most
likely left-overs the game never loads. `old_format` marks them.

Bigger mips sit in the package's `.ubulk`, those of 64 pixels and less (and all
of them when the texture does not stream) inline in the `.uexp`. A
replacement keeps the size, format and mip layout of the original - the image is
resized to fit - so nothing in the package moves.

Formats in the shipped paks, all of which can be read and written:
B8G8R8A8, DXT1, DXT5, BC4, BC5, G8 and FloatRGBA (16-bit floats: HDR cube maps
and the crowd's vertex-animation tables, which hold data rather than a picture).
"""

from __future__ import annotations

import struct
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

import numpy as np
from PIL import Image

from . import bcenc, uasset, upak
from .pg2pkg import (BULK_INLINE, BULK_SEPARATE, Package, PackageError)

TEXTURE_CLASSES = ("Texture2D", "TextureCube", "LightMapTexture2D", "ShadowMapTexture2D")
# (bytes per block, block edge)
FORMATS = {
    "PF_B8G8R8A8": (4, 1), "PF_G8": (1, 1), "PF_FloatRGBA": (8, 1),
    "PF_DXT1": (8, 4), "PF_DXT5": (16, 4), "PF_BC4": (8, 4), "PF_BC5": (16, 4),
}
_STRIP = 512                  # rows encoded at a time, a multiple of the block edge


class TextureError(PackageError):
    pass


@dataclass
class Mip:
    index: int
    width: int
    height: int
    size: int                 # bytes, all slices together
    separate: bool            # payload in .ubulk rather than in the export
    at: int                   # offset in the .ubulk, or in the export's payload


@dataclass
class Texture:
    export: int
    name: str
    class_name: str
    pixel_format: str
    source_width: int         # as authored; the largest mips are often not shipped
    source_height: int
    slices: int
    first_mip: int
    srgb: bool
    mips: list[Mip]
    old_format: bool = False  # see the module's docstring

    @property
    def width(self) -> int:
        """Width of the largest mip shipped, which is what gets edited."""
        return self.mips[0].width

    @property
    def height(self) -> int:
        return self.mips[0].height

    @property
    def uses_bulk(self) -> bool:
        return any(m.separate for m in self.mips)


def mip_size(pixel_format: str, width: int, height: int, slices: int = 1) -> int:
    unit, edge = FORMATS[pixel_format]
    return -(-width // edge) * -(-height // edge) * unit * slices


# --------------------------------------------------------------------------
# parsing
# --------------------------------------------------------------------------

def texture_exports(pkg: Package) -> list[int]:
    return [i for i in range(len(pkg.exports)) if pkg.class_of(i) in TEXTURE_CLASSES]


def parse(pkg: Package, export: int | None = None, *, _partial: bool = False) -> Texture:
    """Read a texture's layout. `export` defaults to the package's first texture."""
    if export is None:
        found = texture_exports(pkg)
        if not found:
            raise TextureError("this package holds no texture")
        export = found[0]
    try:
        spans = pkg.platform_data_spans(export) if not _partial \
            else [_first_span(pkg, export)]
        if not spans:
            raise TextureError("the texture has no cooked data")
        start, end, width = spans[0]
        blob = pkg.payload(export)
        fmt = pkg.text(struct.unpack_from("<ii", blob, start))
        if fmt not in FORMATS:
            raise TextureError(f"unsupported pixel format {fmt}")
        p = start + 8 + width
        sx, sy, slices, length = struct.unpack_from("<4i", blob, p)
        p += 16
        if blob[p:p + length] != fmt.encode() + b"\x00":
            raise TextureError("the pixel format is not repeated in the platform data")
        p += length
        first, count = struct.unpack_from("<ii", blob, p)
        p += 8
        if not 0 < count <= 16 or slices not in (1, 6):
            raise TextureError("implausible mip chain")
        mips = []
        for k in range(count):
            _cooked, flags, elements, size, offset = struct.unpack_from("<iIiiq", blob, p)
            p += 24
            if elements != size or flags not in (BULK_SEPARATE, BULK_INLINE):
                raise TextureError(f"unexpected bulk data record (flags {flags:#x})")
            separate = flags == BULK_SEPARATE
            at = offset + pkg._bulk_base if separate else p
            if not separate:
                p += size
            if _partial and p + 12 > len(blob):
                # The dimensions follow the payload, which was not read.
                w, h = max(sx >> (first + k), 1), max(sy >> (first + k), 1)
                if not mips and size == mip_size(fmt, w, h, slices):
                    mips.append(Mip(k, w, h, size, separate, at))
                break
            w, h, depth = struct.unpack_from("<3i", blob, p) if width == 8 \
                else (*struct.unpack_from("<2i", blob, p), 1)
            p += 12 if width == 8 else 8
            if depth != 1 or size != mip_size(fmt, w, h, slices):
                raise TextureError("a mip's size does not match its dimensions")
            mips.append(Mip(k, w, h, size, separate, at))
        if not mips:
            raise TextureError("the largest mip has an unexpected size")
        if not _partial and p != end:
            raise TextureError("platform data does not end where it says")
    except struct.error as exc:
        raise TextureError(f"truncated texture: {exc}") from exc
    # SRGB is only stored when it differs from the class default, which is on.
    srgb = True
    try:
        srgb = bool(pkg.properties(export).get("SRGB", True))
    except PackageError:
        pass
    return Texture(export, pkg.export_name(export), pkg.class_of(export), fmt, sx, sy,
                   slices, first, srgb, mips, width == 4)


def _first_span(pkg: Package, export: int) -> tuple[int, int, int]:
    """The first platform data of a payload read only in part (for the index)."""
    from .pg2pkg import property_list_end
    blob = pkg.payload(export)
    at = property_list_end(pkg, export) + 12
    # The format's FString follows the skip offset and three int32s.
    for width in (8, 4):
        if blob[at + 8 + width + 16:at + 8 + width + 19] == b"PF_":
            return at, len(blob), width
    raise TextureError("no pixel format where the platform data should be")


# --------------------------------------------------------------------------
# decoding
# --------------------------------------------------------------------------

def _payload(pkg: Package, ubulk: bytes, tex: Texture, mip: Mip) -> bytes:
    source = ubulk if mip.separate else pkg.payload(tex.export)
    data = source[mip.at:mip.at + mip.size]
    if len(data) != mip.size:
        raise TextureError(f"{tex.name}: mip {mip.index} lies outside the "
                           + (".ubulk file" if mip.separate else "package"))
    return data


def decode_floats(pkg: Package, ubulk: bytes, tex: Texture | None = None,
                  mip: int = 0, slice_index: int = 0) -> np.ndarray:
    """A FloatRGBA mip as an (H, W, 4) float16 array, exactly as stored."""
    tex = tex or parse(pkg)
    if tex.pixel_format != "PF_FloatRGBA":
        raise TextureError(f"{tex.pixel_format} does not hold floats")
    m = tex.mips[mip]
    face = m.size // tex.slices
    raw = _payload(pkg, ubulk, tex, m)[face * slice_index:face * (slice_index + 1)]
    return np.frombuffer(raw, "<f2").reshape(m.height, m.width, 4).copy()


def decode(pkg: Package, ubulk: bytes = b"", tex: Texture | None = None, mip: int = 0,
           slice_index: int = 0) -> Image.Image:
    """One mip (and cube face) as an RGBA image.

    Float textures are shown with values above 1 clipped; see `decode_floats`.
    """
    tex = tex or parse(pkg)
    m = tex.mips[mip]
    if not 0 <= slice_index < tex.slices:
        raise TextureError("no such slice")
    if tex.pixel_format == "PF_FloatRGBA":
        return _floats_to_image(decode_floats(pkg, ubulk, tex, mip, slice_index))
    face = m.size // tex.slices
    raw = _payload(pkg, ubulk, tex, m)[face * slice_index:face * (slice_index + 1)]
    return decode_raw(tex.pixel_format, raw, m.width, m.height)


def decode_raw(pixel_format: str, raw: bytes, width: int, height: int) -> Image.Image:
    if pixel_format == "PF_G8":
        return Image.frombytes("L", (width, height), raw).convert("RGBA")
    fake = uasset.Texture(pixel_format, width, height, 0,
                          [uasset.Mip(0, 0, len(raw), 0, width, height, 0)], 0, len(raw))
    img = uasset.decode_mip(raw, fake, fake.mips[0])
    if pixel_format == "PF_BC4":
        r = img.getchannel(0)
        return Image.merge("RGBA", (r, r, r, Image.new("L", r.size, 255)))
    if pixel_format == "PF_BC5":
        # Normal maps store x and y; z follows from them.
        a = np.asarray(img).copy()
        xy = a[:, :, :2].astype(np.float32) / 127.5 - 1.0
        z = np.sqrt(np.clip(1.0 - (xy * xy).sum(2), 0.0, 1.0))
        a[:, :, 2] = np.rint((z + 1.0) * 127.5).astype(np.uint8)
        return Image.fromarray(a, "RGBA")
    return img


def _floats_to_image(values: np.ndarray) -> Image.Image:
    v = np.nan_to_num(values.astype(np.float32), nan=0.0, posinf=1.0, neginf=0.0)
    v = np.clip(v, 0.0, 1.0)
    v[:, :, :3] = np.where(v[:, :, :3] <= 0.0031308, v[:, :, :3] * 12.92,
                           1.055 * np.maximum(v[:, :, :3], 1e-9) ** (1 / 2.4) - 0.055)
    return Image.fromarray(np.rint(v * 255.0).astype(np.uint8), "RGBA")


def _image_to_floats(img: Image.Image) -> np.ndarray:
    v = np.asarray(img.convert("RGBA")).astype(np.float32) / 255.0
    v[:, :, :3] = np.where(v[:, :, :3] <= 0.04045, v[:, :, :3] / 12.92,
                           ((v[:, :, :3] + 0.055) / 1.055) ** 2.4)
    return v


# --------------------------------------------------------------------------
# encoding
# --------------------------------------------------------------------------

def resize(img: Image.Image, width: int, height: int, data_alpha: bool = False) -> Image.Image:
    """Resize RGBA without letting transparent pixels bleed into opaque ones.

    With `data_alpha` the four channels are unrelated values (a packed mask) and
    each is resized alone. Otherwise colour is weighted by alpha, falling back to
    the plain average where a pixel ends up fully transparent, so colour stored
    under zero alpha is not lost.
    """
    if img.size == (width, height):
        return img
    a = np.asarray(img.convert("RGBA")).astype(np.float32)

    def scale(channel: np.ndarray) -> np.ndarray:
        return np.asarray(Image.fromarray(channel).resize((width, height), Image.LANCZOS))

    alpha = scale(a[:, :, 3])
    weighted = not data_alpha and a[:, :, 3].min() < 255
    out = np.empty((height, width, 4), np.float32)
    out[:, :, 3] = alpha
    for c in range(3):
        plain = scale(a[:, :, c])
        if weighted:
            by_alpha = scale(a[:, :, c] * a[:, :, 3])
            plain = np.where(alpha > 4.0, by_alpha / np.maximum(alpha, 4.0), plain)
        out[:, :, c] = plain
    return Image.fromarray(np.rint(np.clip(out, 0, 255)).astype(np.uint8), "RGBA")


def encode_raw(pixel_format: str, img: Image.Image) -> bytes:
    """One mip of one slice, from an image that already has its size."""
    if pixel_format == "PF_G8":
        return img.convert("RGBA").convert("L").tobytes()
    if pixel_format == "PF_FloatRGBA":
        return _image_to_floats(img).astype("<f2").tobytes()
    if pixel_format not in FORMATS:
        raise TextureError(f"no encoder for {pixel_format}")
    img = img.convert("RGBA")
    parts = [bcenc.encode(pixel_format, img.crop((0, y, img.width, min(y + _STRIP, img.height))))
             for y in range(0, img.height, _STRIP)]
    return b"".join(parts)


def _encode_floats(values: np.ndarray, mips: list[Mip]) -> list[bytes]:
    values = np.asarray(values, np.float32)
    if values.shape != (mips[0].height, mips[0].width, 4):
        raise TextureError(f"float data must be {mips[0].height}x{mips[0].width}x4")
    out = []
    for m in mips:
        level = values
        if values.shape[:2] != (m.height, m.width):
            level = np.stack([np.asarray(Image.fromarray(values[:, :, c]).resize(
                (m.width, m.height), Image.BOX)) for c in range(4)], axis=2)
        out.append(np.clip(level, -65504, 65504).astype("<f2").tobytes())
    return out


def replace_in(pkg: Package, ubulk: bytes, image, tex: Texture | None = None) -> bytes:
    """Put `image` into a texture of `pkg`, all mips; returns the new .ubulk.

    `image` is a PIL image of any size, a sequence of six for a cube map, or,
    for float textures, an (H, W, 4) float array of the exact size (needed to
    keep vertex-animation data or HDR values above 1).
    """
    tex = tex or parse(pkg)
    slices = list(image) if isinstance(image, Sequence) else [image]
    if len(slices) != tex.slices:
        raise TextureError(f"{tex.name} needs {tex.slices} image(s), got {len(slices)}")
    levels: list[list[bytes]] = [[] for _ in tex.mips]
    for source in slices:
        if isinstance(source, np.ndarray):
            if tex.pixel_format != "PF_FloatRGBA":
                raise TextureError("float data only fits a FloatRGBA texture")
            for k, raw in enumerate(_encode_floats(source, tex.mips)):
                levels[k].append(raw)
            continue
        source = source.convert("RGBA")
        for k, m in enumerate(tex.mips):
            level = resize(source, m.width, m.height, data_alpha=not tex.srgb)
            levels[k].append(encode_raw(tex.pixel_format, level))
    bulk, inline = bytearray(ubulk), []
    for m, parts in zip(tex.mips, levels):
        data = b"".join(parts)
        if len(data) != m.size:
            raise TextureError(f"mip {m.index} encoded to {len(data)} bytes, not {m.size}")
        if m.separate:
            if m.at + m.size > len(bulk):
                raise TextureError("the .ubulk file is missing or too short")
            bulk[m.at:m.at + m.size] = data
        else:
            inline.append((m.at, data))
    pkg.overwrite(tex.export, inline)
    return bytes(bulk)


def replace(uasset_bytes: bytes, uexp: bytes, ubulk: bytes, image,
            export: int | None = None) -> tuple[bytes, bytes, bytes]:
    """The texture's files with `image` in it: (.uasset, .uexp, .ubulk).

    The .uasset comes back unchanged and every file keeps its size. The .ubulk is
    b"" when the texture has none; otherwise it must be shipped too.
    """
    pkg = Package.from_parts(uasset_bytes, uexp)
    bulk = replace_in(pkg, ubulk, image, parse(pkg, export))
    return (*pkg.to_parts(), bulk)


# --------------------------------------------------------------------------
# the index
# --------------------------------------------------------------------------

INDEX_VERSION = 1
_HEAD = 65536                 # one compression block of the .uexp

# Path fragment -> category, first match wins.
_CATEGORIES = (
    ("/Characters/Models/Players/", "Player Models"),
    ("/UI/Textures/Character_Cards", "Character Cards"),
    ("/UI/Textures/NameCharacters", "Name Plates"),
    ("/UI/Textures/Lobby/CharacterIcons", "Name Plates"),
    ("/UI/Textures/Rounds_Characters", "Round Portraits"),
    ("/UI/Textures/CustumizeBalls", "Ball Skins"),
    ("/Enviroment/Balls/", "Ball Skins"),
    ("/UI/Textures/CardsCollection", "Card Collection"),
    ("/UI/Textures/Arena_Editor", "Arena Editor"),
    ("/UI/Textures/Arena_Cards", "Arena Cards"),
    ("/UI/Textures/TeamLogo", "Team Logos"),
    ("/UI/Textures/Team_Cards", "Team Cards"),
    ("/UI/Textures/Platform_LoadingScreens", "Loading Screens"),
    ("/VanityItems/", "Clothing"),
    ("/Vanity_Items/", "Clothing"),
    ("/Player/Outfits/", "Clothing"),
    ("/UI/", "UI"),
    ("/Maps/", "Environments"),
    ("/Enviroment/", "Environments"),
    ("/Actors/", "Environments"),
    ("/Characters/", "Characters"),
    ("/character/", "Characters"),
    ("/Effects", "Effects"),
)


def categorise(path: str) -> str:
    haystack = "/" + path.lower()
    for fragment, label in _CATEGORIES:
        if fragment.lower() in haystack:
            return label
    return "Other"


@dataclass
class TextureEntry:
    path: str                 # content path without extension, as pg2.PG2Archive uses
    name: str
    category: str
    pixel_format: str
    width: int                # of the largest shipped mip
    height: int
    size: int                 # bytes in the pak: .uexp + .ubulk
    slices: int = 1           # 6 for cube maps
    old_format: bool = False  # cooked by an older engine; the game may not load it

    def to_row(self) -> dict:
        return asdict(self)


def peek(uasset_bytes: bytes, uexp_head: bytes, uexp_size: int) -> Texture | None:
    """Format and size from the start of the .uexp; None if not a texture."""
    if b"Texture2D\x00" not in uasset_bytes and b"TextureCube\x00" not in uasset_bytes:
        return None
    pad = uexp_size - len(uexp_head) - 4
    if pad >= 0:
        uexp_head = b"".join((uexp_head, bytes(pad), uasset_bytes[:4]))
    pkg = Package.from_parts(uasset_bytes, uexp_head)
    for i in range(len(pkg.exports)):
        if pkg.class_of(i) in ("Texture2D", "TextureCube"):
            # Only what was really read counts as payload.
            limit = max(_HEAD - (pkg.exports[i].serial_offset - len(uasset_bytes)), 0)
            pkg._payloads[i] = pkg._payloads[i][:limit]
            return parse(pkg, i, _partial=True)
    return None


def build_index(archive, progress: Callable[[int, int, int], bool | None] | None = None
                ) -> list[TextureEntry]:
    """Every Texture2D and TextureCube asset of a `pg2.PG2Archive`.

    `progress(done, total, found)` may return False to cancel, which raises
    KeyboardInterrupt. Light maps, which live inside maps, are left out.
    """
    files = [f for f in archive.files if f.endswith(".uasset")]
    files.sort(key=lambda f: (archive.files[f][0], archive.files[f][1].offset))
    out: list[TextureEntry] = []
    handles: dict[str, object] = {}
    try:
        for n, rel in enumerate(files):
            path = rel[:-len(".uasset")]
            header = archive.read_file(rel)
            if (b"Texture2D\x00" in header or b"TextureCube\x00" in header) \
                    and path + ".uexp" in archive.files:
                pak, entry = archive.files[path + ".uexp"]
                if pak not in handles:
                    handles[pak] = open(pak, "rb")
                head = upak.read_entry(handles[pak], entry, _HEAD)
                try:
                    tex = peek(header, head, entry.uncompressed_size)
                except PackageError:
                    # The texture can sit behind a large export: read it all.
                    pkg = Package.from_parts(header, upak.read_entry(handles[pak], entry))
                    tex = next((parse(pkg, i) for i in texture_exports(pkg)), None)
                if tex is not None:
                    size = entry.uncompressed_size
                    if tex.uses_bulk and path + ".ubulk" in archive.files:
                        size += archive.files[path + ".ubulk"][1].uncompressed_size
                    out.append(TextureEntry(path, path.rsplit("/", 1)[-1], categorise(path),
                                            tex.pixel_format, tex.width, tex.height, size,
                                            tex.slices, tex.old_format))
            if progress is not None and (n % 200 == 0 or n == len(files) - 1):
                if progress(n + 1, len(files), len(out)) is False:
                    raise KeyboardInterrupt("index scan cancelled")
    finally:
        for fh in handles.values():
            fh.close()
    out.sort(key=lambda t: (t.name.lower(), t.path))
    return out


def index_to_json(entries: list[TextureEntry]) -> dict:
    """A JSON-ready form; the caller stores it with a signature of the paks."""
    return {"version": INDEX_VERSION, "textures": [e.to_row() for e in entries]}


def index_from_json(blob: dict) -> list[TextureEntry] | None:
    """The entries, or None when the data is from another version or damaged."""
    try:
        if blob["version"] != INDEX_VERSION:
            return None
        return [TextureEntry(**row) for row in blob["textures"]]
    except (KeyError, TypeError):
        return None
