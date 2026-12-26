"""A copy of the user's PG2 save for the suites, without his added players.

The suites add players of their own. If the real save already holds one the
user added, the app rightly refuses to remove a player with that ID, so the
copy gives such players an ID no suite uses.
"""

from __future__ import annotations

import hashlib
import re
import struct
from pathlib import Path

from nbapg import pg2, pg2roster, pg2save

_known: set[str] = set()


def _keep_first(data: bytes, count: int) -> bytes:
    """The save with only its first `count` players, the rest locked again."""
    save, head = pg2save.PG2Save(data), b"\x0c\0\0\0CharacterID\0"
    if len(save.characters) <= count:
        return data
    start, end, sizes = save._lists["UnlockedCharacters"]
    at = start
    for _ in range(count + 1):
        at = data.index(head, at + 1)
    out, cut = bytearray(data), end - at
    struct.pack_into("<i", out, start, count)
    for size_at in sizes:
        struct.pack_into("<q", out, size_at, struct.unpack_from("<q", out, size_at)[0] - cut)
    del out[at:end]
    struct.pack_into("<i", out, 20, len(out) - pg2save.HEADER)
    out[:20] = hashlib.sha1(out[pg2save.HEADER:]).digest()
    return bytes(out)


def copy_save(source: Path, target: Path, keep: int | None = None) -> None:
    """Same layout as `source`, which is only read; `keep` leaves that many players."""
    if not source.is_file():
        return
    data = source.read_bytes()
    if not _known:
        archive = pg2.PG2Archive(pg2.resolve_pg2_root())
        _known.update(p.uid for p in pg2roster.PG2Roster(archive).players())
        archive.close()
    body = data[pg2save.HEADER:]
    for found in pg2save.PG2Save(data).unknown_characters(_known):
        old = found.character_id
        body = re.sub(re.escape(old.encode()) + rb"(?=\0)", b"99" + old[2:].encode(), body)
    data = hashlib.sha1(body).digest() + data[20:pg2save.HEADER] + body
    target.write_bytes(data if keep is None else _keep_first(data, keep))
