"""PG2's loading-screen tips: the string table `Loc_Tips`.

PG1 keeps its tips as an array of texts; PG2 as key/text pairs in a cooked
StringTable. An edit keeps the key, which is what the game's widgets refer to,
and changes the text.

The game's translations are looked up by key and checked against a hash of the
original text, so an edited tip should show as typed in every language. That
is how the engine works in general and has not been watched in PG2.
"""

from __future__ import annotations

import struct

from . import pg2pkg, upackage
from .pg2gameplay import Pair

TIPS_ASSET = "Localization/StringTables/Game/Loc_Tips"
MAX_LENGTH = 300


class TipsError(ValueError):
    pass


def _parse(pair: Pair) -> tuple[pg2pkg.Package, int, int, list[tuple[str, str]], int]:
    """(package, export, offset of the count, entries, offset after them)."""
    package = pg2pkg.Package.from_parts(*pair)
    export = package.find_export(class_name="StringTable")
    if export < 0:
        raise TipsError("this package holds no string table")
    blob = package.payload(export)
    try:
        at = pg2pkg.property_list_end(package, export)
        if struct.unpack_from("<i", blob, at)[0]:       # an object guid follows
            at += 16
        at += 4
        at += upackage.decode_fstring(blob, at)[1]      # the table's namespace
        start, count = at, struct.unpack_from("<i", blob, at)[0]
        at, entries = at + 4, []
        for _ in range(count):
            key, used = upackage.decode_fstring(blob, at)
            at += used
            text, used = upackage.decode_fstring(blob, at)
            at += used
            entries.append((key, text))
    except (struct.error, IndexError, ValueError) as exc:
        raise TipsError(f"the string table did not decode: {exc}") from exc
    return package, export, start, entries, at


def read_tips(pair: Pair) -> dict[str, str]:
    """{key: text}, in the table's own order."""
    return dict(_parse(pair)[3])


def clean_edits(edits: dict[str, str], tips: dict[str, str]) -> dict[str, str]:
    out = {}
    for key, value in edits.items():
        text = " ".join(str(value).split())
        if key not in tips:
            raise TipsError(f"there is no tip {key}")
        if not text:
            raise TipsError(f"tip {key} is empty")
        if len(text) > MAX_LENGTH:
            raise TipsError(f"tip {key} is longer than {MAX_LENGTH} characters")
        if text != " ".join(tips[key].split()):
            out[key] = text
    return out


def build_tips(pair: Pair, edits: dict[str, str]) -> Pair:
    """The package with tips replaced by key; `pair` itself if none changed."""
    package, export, start, entries, end = _parse(pair)
    edits = clean_edits(edits, dict(entries))
    if not edits:
        return pair
    body = struct.pack("<i", len(entries)) + b"".join(
        upackage.encode_fstring(key) + upackage.encode_fstring(edits.get(key, text))
        for key, text in entries)
    package.splice(export, start, end, body)
    return package.to_parts()
