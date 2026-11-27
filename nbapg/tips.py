"""The loading-screen tips: `NBDefaultContent`'s `LoadingTips` array.

Thirty FText values, stored back to back with no per-element tag. An edited tip
gets a key of its own (`NBPG_TIP_<n>`) so the game cannot look the shipped
wording up again in its translation table.
"""

from __future__ import annotations

import struct

from . import roster, upackage
from .rosteradd import read_roster_list

TIPS_ARRAY = "LoadingTips"
MAX_LENGTH = 300


class TipsError(ValueError):
    pass


def _read_text(blob: bytes, at: int) -> tuple[tuple, int]:
    flags = struct.unpack_from("<i", blob, at)[0]
    history = struct.unpack_from("<b", blob, at + 4)[0]
    p = at + 5
    if history != 0:
        return (flags, history, "", "", ""), p
    namespace, n = upackage.decode_fstring(blob, p); p += n
    key, n = upackage.decode_fstring(blob, p); p += n
    source, n = upackage.decode_fstring(blob, p); p += n
    return (flags, history, namespace, key, source), p


def _locate(data: bytes):
    listing = read_roster_list(data)
    prop = next((p for p in listing.properties if p.name == TIPS_ARRAY), None)
    if prop is None or prop.extra != "TextProperty":
        raise TipsError("NBDefaultContent has no LoadingTips array")
    return listing, prop


def read_tips_raw(data: bytes) -> list[tuple]:
    listing, prop = _locate(data)
    blob = listing.blob
    count = struct.unpack_from("<i", blob, prop.value_at)[0]
    p, out = prop.value_at + 4, []
    for _ in range(count):
        text, p = _read_text(blob, p)
        out.append(text)
    if p != prop.value_at + prop.size:
        raise TipsError("the tips array did not decode to its stored length")
    return out


def read_tips(data: bytes) -> list[str]:
    return [t[4] for t in read_tips_raw(data)]


def clean_edits(edits: dict, count: int) -> dict[int, str]:
    out = {}
    for k, v in edits.items():
        i = int(k)
        text = " ".join(str(v).split())
        if not 0 <= i < count:
            raise TipsError(f"there is no tip {i + 1}")
        if not text:
            raise TipsError(f"tip {i + 1} is empty")
        if len(text) > MAX_LENGTH:
            raise TipsError(f"tip {i + 1} is longer than {MAX_LENGTH} characters")
        out[i] = text
    return out


def build_tips(data: bytes, edits: dict[int, str]) -> bytes:
    """`data` (an NBDefaultContent) with tips replaced by index."""
    if not edits:
        return data
    listing, prop = _locate(data)
    tips = read_tips_raw(data)
    edits = clean_edits(edits, len(tips))
    body = struct.pack("<i", len(tips))
    for i, (flags, history, namespace, key, source) in enumerate(tips):
        if i in edits:
            body += roster.encode_text(flags, 0, namespace, f"NBPG_TIP_{i + 1}", edits[i])
        else:
            body += roster.encode_text(flags, history, namespace, key, source)
    blob, parts = listing.blob, []
    for p in listing.properties:
        payload = body if p is prop else blob[p.value_at:p.value_at + p.size]
        head = bytearray(blob[p.tag_at:p.value_at])
        struct.pack_into("<i", head, 16, len(payload))
        parts += [bytes(head), payload]
    last = listing.properties[-1]
    parts.append(blob[last.value_at + last.size:])
    listing.package.set_export_blob(listing.cdo_index, b"".join(parts))
    return listing.package.to_bytes()
