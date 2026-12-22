"""PG1's "unlock players" option: card packs that never repeat a player.

A PG1 save the app adds players to is not read by the game (it opens on the
licence screen; tried in game with both kinds of entry), so the players are
won the game's own way instead, only faster: every level gives 20 packs, each
holding five players not owned yet, and one Exhibition match is worth several
levels. Seen in game on 2026-12-22: a new save went from 30 to 330 players
after one lost match.

Packs only hold players the game gives everybody. Those of a DLC stay locked.
"""

from __future__ import annotations

import struct

from . import campaign, roster, sliders, upackage

LEVEL_PACKS = "CardsPacksConfigLevel"
PACKS_PER_LEVEL = 20
# Five cards to a pack, all of them new.
PACK = {"NumPacksGiven": PACKS_PER_LEVEL, "NumCommonsNotRepeated": 2,
        "NumEpicsNotRepeated": 2, "NumLegendariesNotRepeated": 1}
MATCH_XP = 1000
MATCHES = ("ExperienceWinOffline", "ExperienceLoseOffline",
           "ExperienceWinOfflineAfterLevel25", "ExperienceLoseOfflineAfterLevel25")
LAST_LEVEL = 50                     # the shipped pack table ends here


def build(data: bytes) -> bytes:
    """`NBDefaultContent` with the generous packs. The size never changes."""
    package = upackage.read_package(data)
    names = package.name_list()
    index = sliders._export_index(package, "Default__NBDefaultContent_C")
    blob = package.export_blobs[index]
    out = bytearray(blob)
    props = {p.name: p for p in roster.walk_properties(blob, names, 0) or []}
    try:
        levels = campaign._elements(blob, names, props[LEVEL_PACKS], "level pack")
        for level in levels:
            fields = {p.name: p for p in level}
            for name, value in PACK.items():
                struct.pack_into("<i", out, fields[name].value_at, value)
        for name in MATCHES:
            at = props[name].value_at
            struct.pack_into("<i", out, at, max(MATCH_XP, struct.unpack_from("<i", out, at)[0]))
    except KeyError as exc:
        raise ValueError(f"the card pack table has no {exc}") from exc
    package.set_export_blob(index, bytes(out))
    return package.to_bytes()
