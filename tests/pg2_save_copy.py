"""A copy of the user's PG2 save for the suites, without his added players.

The suites add players of their own. If the real save already holds one the
user added, the app rightly refuses to remove a player with that ID, so the
copy gives such players an ID no suite uses.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from nbapg import pg2, pg2roster, pg2save

_known: set[str] = set()


def copy_save(source: Path, target: Path) -> None:
    """Same size and layout as `source`, which is only read."""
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
    target.write_bytes(hashlib.sha1(body).digest() + data[20:pg2save.HEADER] + body)
