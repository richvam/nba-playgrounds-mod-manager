"""Cooked UE 4.14 Texture2D parsing, decoding and in-place rebuilding.

UE 4.14 has no .uexp/.ubulk split, so a texture's header, mip descriptors and
every mip payload live in the single .uasset. Layout of the part we care about:

    ... SizeX(i32) SizeY(i32) NumSlices(i32) FString("PF_DXT1")
        FirstMipToSerialize(i32) NumMips(i32)
        per mip: bCooked(i32) BulkDataFlags(i32) ElementCount(i32)
                 SizeOnDisk(i32) OffsetInFile(i64)
                 [inline payload if the flags say so]
                 SizeX(i32) SizeY(i32)
        trailer(i32, i32)
        [streamed mip blob]
        PACKAGE_FILE_TAG(4 bytes)

The trailing 4-byte package tag is the detail that matters: the streamed blob
ends 4 bytes before EOF, not at EOF. Getting that wrong shifts every BC block
by half a block and decodes as colour noise over correct-looking geometry.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

from PIL import Image

PACKAGE_FILE_TAG = 0x9E2A83C1
BULKDATA_PAYLOAD_AT_END_OF_FILE = 0x1

# name -> (bytes per block, block width, block height); None block size = uncompressed
PIXEL_FORMATS: dict[str, tuple[int, int, int] | None] = {
    "PF_DXT1": (8, 4, 4),
    "PF_DXT3": (16, 4, 4),
    "PF_DXT5": (16, 4, 4),
    "PF_BC4": (8, 4, 4),
    "PF_BC5": (16, 4, 4),
    "PF_B8G8R8A8": None,
}

# Formats we can write back. DXT3 has no encoder; it does not appear in this title.
ENCODABLE = {"PF_DXT1", "PF_DXT5", "PF_BC4", "PF_BC5", "PF_B8G8R8A8"}


@dataclass
class Mip:
    index: int
    flags: int
    size_on_disk: int
    bulk_offset: int
    width: int
    height: int
    at: int  # absolute offset of this mip's payload within the .uasset

    @property
    def streamed(self) -> bool:
        return bool(self.flags & BULKDATA_PAYLOAD_AT_END_OF_FILE)


@dataclass
class Texture:
    pixel_format: str
    width: int          # source dimensions recorded at cook time
    height: int
    first_mip: int      # cooked chains often drop the top level(s)
    mips: list[Mip]
    blob_base: int
    file_size: int

    @property
    def encodable(self) -> bool:
        return self.pixel_format in ENCODABLE

    @property
    def top_width(self) -> int:
        """Width of the largest mip actually shipped - what the user edits."""
        return self.mips[0].width

    @property
    def top_height(self) -> int:
        return self.mips[0].height

    def mip_payload(self, data: bytes, mip: Mip) -> bytes:
        return data[mip.at:mip.at + mip.size_on_disk]


def expected_size(pixel_format: str, width: int, height: int) -> int:
    """Payload size of one mip level, matching how UE cooked it."""
    spec = PIXEL_FORMATS[pixel_format]
    if spec is None:
        return width * height * 4
    block_bytes, bw, bh = spec
    return ((width + bw - 1) // bw) * ((height + bh - 1) // bh) * block_bytes


def _try_parse(data: bytes, i: int, fmt: str) -> Texture | None:
    """Attempt to read a texture whose pixel-format FString text starts at `i`."""
    # The FString length prefix sits immediately before the text.
    if i < 16:
        return None
    if struct.unpack_from("<i", data, i - 4)[0] != len(fmt) + 1:
        return None
    size_x, size_y, num_slices = struct.unpack_from("<iii", data, i - 16)
    if not (0 < size_x <= 16384 and 0 < size_y <= 16384 and num_slices == 1):
        return None

    p = i + len(fmt) + 1
    try:
        first_mip, num_mips = struct.unpack_from("<ii", data, p)
    except struct.error:
        return None
    p += 8
    if not (0 < num_mips <= 16) or not (0 <= first_mip <= 15):
        return None

    mips: list[Mip] = []
    streamed_total = 0
    try:
        for k in range(num_mips):
            _cooked, flags, _elements, sod = struct.unpack_from("<iiii", data, p)
            bulk_offset = struct.unpack_from("<q", data, p + 16)[0]
            p += 24
            at = -1
            if flags & BULKDATA_PAYLOAD_AT_END_OF_FILE:
                streamed_total += sod
            else:
                at = p
                p += sod
            w, h = struct.unpack_from("<ii", data, p)
            p += 8
            if sod <= 0 or w <= 0 or h <= 0 or sod != expected_size(fmt, w, h):
                return None
            mips.append(Mip(k, flags, sod, bulk_offset, w, h, at))
        p += 8  # trailer
    except struct.error:
        return None

    blob_base = p
    # The decisive check: streamed blob + 4-byte package tag must land on EOF.
    if blob_base + streamed_total + 4 != len(data):
        return None
    if struct.unpack_from("<I", data, len(data) - 4)[0] != PACKAGE_FILE_TAG:
        return None

    for mip in mips:
        if mip.streamed:
            mip.at = blob_base + mip.bulk_offset

    return Texture(fmt, size_x, size_y, first_mip, mips, blob_base, len(data))


def parse_texture(data: bytes) -> Texture | None:
    """Parse a cooked Texture2D .uasset, or return None if it is not one."""
    candidates: list[tuple[int, str]] = []
    for fmt in PIXEL_FORMATS:
        needle = fmt.encode() + b"\x00"
        start = 0
        while True:
            i = data.find(needle, start)
            if i < 0:
                break
            candidates.append((i, fmt))
            start = i + 1
    candidates.sort()
    for i, fmt in candidates:
        tex = _try_parse(data, i, fmt)
        if tex is not None:
            return tex
    return None


def peek_texture(head: bytes) -> tuple[str, int, int] | None:
    """Identify format and dimensions from only the first chunk of a .uasset.

    Used to index 21k assets without inflating gigabytes of mip payloads. The
    full mip chain is not validated here, so this is a classifier, not a parser.
    """
    if b"Texture2D" not in head:
        return None
    best: tuple[int, str] | None = None
    for fmt in PIXEL_FORMATS:
        needle = fmt.encode() + b"\x00"
        start = 0
        while True:
            i = head.find(needle, start)
            if i < 0:
                break
            if i >= 16 and struct.unpack_from("<i", head, i - 4)[0] == len(fmt) + 1:
                size_x, size_y, slices = struct.unpack_from("<iii", head, i - 16)
                if 0 < size_x <= 16384 and 0 < size_y <= 16384 and slices == 1:
                    if best is None or i < best[0]:
                        best = (i, fmt)
                    break
            start = i + 1
    if best is None:
        return None
    i, fmt = best
    size_x, size_y, _ = struct.unpack_from("<iii", head, i - 16)
    try:
        first_mip = struct.unpack_from("<i", head, i + len(fmt) + 1)[0]
    except struct.error:
        first_mip = 0
    if not 0 <= first_mip <= 15:
        first_mip = 0
    # Report the largest mip actually shipped, not the pre-cook source size.
    return fmt, max(size_x >> first_mip, 1), max(size_y >> first_mip, 1)


# --------------------------------------------------------------------------
# decoding
# --------------------------------------------------------------------------

def _bgra_to_image(raw: bytes, w: int, h: int) -> Image.Image:
    img = Image.frombytes("RGBA", (w, h), raw)
    b, g, r, a = img.split()
    return Image.merge("RGBA", (r, g, b, a))


def decode_mip(data: bytes, tex: Texture, mip: Mip) -> Image.Image:
    """Decode one mip level to an RGBA image."""
    payload = tex.mip_payload(data, mip)
    if tex.pixel_format == "PF_B8G8R8A8":
        return _bgra_to_image(payload, mip.width, mip.height)

    import texture2ddecoder

    # Function names vary slightly between texture2ddecoder builds.
    fn_names = {
        "PF_DXT1": ("decode_bc1", "decode_dxt1"),
        "PF_DXT3": ("decode_bc2", "decode_dxt3"),
        "PF_DXT5": ("decode_bc3", "decode_dxt5"),
        "PF_BC4": ("decode_bc4",),
        "PF_BC5": ("decode_bc5",),
    }[tex.pixel_format]
    decoder = next((getattr(texture2ddecoder, n) for n in fn_names
                    if hasattr(texture2ddecoder, n)), None)
    if decoder is None:
        raise ValueError(f"texture2ddecoder cannot decode {tex.pixel_format}")
    raw = decoder(payload, mip.width, mip.height)
    img = _bgra_to_image(raw, mip.width, mip.height)
    if tex.pixel_format in ("PF_DXT1", "PF_BC4", "PF_BC5"):
        # These carry no usable alpha; force opaque so previews are not blank.
        img.putalpha(255)
    return img


def decode_texture(data: bytes, tex: Texture | None = None) -> Image.Image:
    """Decode the top mip of a Texture2D .uasset."""
    tex = tex or parse_texture(data)
    if tex is None:
        raise ValueError("not a cooked Texture2D asset")
    return decode_mip(data, tex, tex.mips[0])


# --------------------------------------------------------------------------
# rebuilding
# --------------------------------------------------------------------------

def encode_mips(img: Image.Image, tex: Texture) -> dict[int, bytes]:
    """Encode `img` into payloads for every mip level of `tex`.

    Every payload keeps its original byte length, so the rebuilt .uasset is the
    same size as the original and no offsets need fixing up.
    """
    from . import bcenc

    if not tex.encodable:
        raise ValueError(f"{tex.pixel_format} textures cannot be re-encoded")

    source = img.convert("RGBA")
    out: dict[int, bytes] = {}
    for mip in tex.mips:
        level = source if (source.width, source.height) == (mip.width, mip.height) \
            else source.resize((mip.width, mip.height), Image.LANCZOS)
        payload = bcenc.encode(tex.pixel_format, level)
        if len(payload) != mip.size_on_disk:
            raise ValueError(
                f"mip {mip.index} encoded to {len(payload)} bytes, expected {mip.size_on_disk}")
        out[mip.index] = payload
    return out


def rebuild(data: bytes, tex: Texture, payloads: dict[int, bytes]) -> bytes:
    """Splice new mip payloads into a copy of the original .uasset bytes."""
    buf = bytearray(data)
    for mip in tex.mips:
        payload = payloads.get(mip.index)
        if payload is None:
            continue
        if len(payload) != mip.size_on_disk:
            raise ValueError(f"mip {mip.index} payload size mismatch")
        buf[mip.at:mip.at + mip.size_on_disk] = payload
    if len(buf) != len(data):
        raise ValueError("rebuild changed the asset size")
    return bytes(buf)


def restore_offsets(data: bytes) -> bytes:
    """A texture whose inline mips say where they really are in the file.

    Each inline mip records its absolute position, and the game goes back to it
    for some draws (a card in the player picker, a small mip on court). A package
    whose name table changed length has moved them all, so a copy under a longer
    name was read a few bytes off: its colours came out shifted. Anything that is
    not a texture, or is right already, comes back as it is.
    """
    tex = parse_texture(data)
    wrong = [m for m in tex.mips if not m.streamed and m.bulk_offset != m.at] if tex else []
    if not wrong:
        return data
    buf = bytearray(data)
    for mip in wrong:
        struct.pack_into("<q", buf, mip.at - 8, mip.at)
    return bytes(buf)


def replace_texture(data: bytes, img: Image.Image) -> bytes:
    """Full pipeline: parse original, encode the image into it, return new bytes."""
    tex = parse_texture(data)
    if tex is None:
        raise ValueError("not a cooked Texture2D asset")
    return rebuild(data, tex, encode_mips(img, tex))
