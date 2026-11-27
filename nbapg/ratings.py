"""Card stats and gameplay ratings: keep them in step, rate, and randomise.

A player has two sets of numbers: the 0-10 card stats printed on his card and
the gameplay ratings that actually drive play. The game keeps them in step by
fixed tables - in the shipped roster a card DNK of 7 means a DunkStat of 85 for
96-100% of players - but nothing in the game enforces it, so editing one side
leaves the other behind. The tables here are read from the shipped roster
itself (the most common gameplay value for each card value), so no number is
invented. Links that the shipped data does not follow (2PT, the stamina costs)
are not offered.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict

from . import roster

# card stat -> the gameplay ratings that follow it in the shipped roster
LINKS: dict[str, tuple[str, ...]] = {
    "DNK": ("DunkStat", "AlleyOopStat"),
    "PT3": ("OtherSideShotStat", "ThreePointContest"),
    "STL": ("StealStat", "BackStealStat"),
    "BLK": ("BlockStat", "DunkBlockStat", "FingerRollBlockStat"),
    "RBD": ("ReboundStat",),
    "SPD": ("NormalSpeed", "SprintSpeed", "NormalWithBallSpeed", "SprintWithBallSpeed"),
    "STM": ("RecoverStaminaPerSec",),
}
CARD_KEYS = [s.key for s in roster.CARD_STATS]
MIN_SAMPLES = 3

Table = dict[str, dict[int, float]]     # gameplay key -> {card value 0-10: value}


def build_tables(rows: list[dict]) -> Table:
    """Gameplay value per card value, from shipped players' resolved fields."""
    tables: Table = {}
    for card, targets in LINKS.items():
        for target in targets:
            seen: dict[int, Counter] = defaultdict(Counter)
            for r in rows:
                c, g = r.get(card), r.get(target)
                if c is not None and g is not None:
                    seen[int(c)][g] += 1
            known = {c: counts.most_common(1)[0][0] for c, counts in seen.items()
                     if sum(counts.values()) >= MIN_SAMPLES}
            if known:
                tables[target] = _fill(known)
    return tables


def _fill(known: dict[int, float]) -> dict[int, float]:
    """Every card value 0-10: interpolated between known points, and held at
    the nearest known value outside them (the game never goes further)."""
    xs = sorted(known)
    out = {}
    for c in range(11):
        if c in known:
            out[c] = known[c]
        elif c < xs[0]:
            out[c] = known[xs[0]]
        elif c > xs[-1]:
            out[c] = known[xs[-1]]
        else:
            lo = max(x for x in xs if x < c)
            hi = min(x for x in xs if x > c)
            v = known[lo] + (known[hi] - known[lo]) * (c - lo) / (hi - lo)
            out[c] = round(v) if all(float(known[x]).is_integer() for x in (lo, hi)) else v
    return out


def overall(card: dict) -> int | None:
    """0-100: the mean of the eight card stats, times ten."""
    values = [card.get(k) for k in CARD_KEYS]
    values = [v for v in values if v is not None]
    return round(10 * sum(values) / len(values)) if values else None


def synced_values(card: dict, tables: Table) -> dict[str, float]:
    """The gameplay ratings a player's card stats call for."""
    out = {}
    for c, targets in LINKS.items():
        value = card.get(c)
        if value is None:
            continue
        for t in targets:
            if t in tables:
                out[t] = tables[t][max(0, min(10, int(round(value))))]
    return out


def out_of_step(fields: dict, tables: Table) -> list[str]:
    """Gameplay ratings that do not match the card, by key."""
    want = synced_values(fields, tables)
    return [k for k, v in want.items()
            if fields.get(k) is not None and abs(float(fields[k]) - float(v)) > 1e-6]


def randomised_card(card: dict, rng: random.Random, spread: int) -> dict[str, int]:
    """Each card stat moved up or down by up to `spread`, kept within 1-10."""
    out = {}
    for k in CARD_KEYS:
        v = card.get(k)
        if v is not None:
            out[k] = max(1, min(10, int(v) + rng.randint(-spread, spread)))
    return out
