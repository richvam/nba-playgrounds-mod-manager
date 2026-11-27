"""Generate a whole campaign: who you face in every round of all 13 tournaments.

The result is an ordinary campaign edit set (see `campaign.apply_campaign`), so
it previews, applies, undoes and travels in packs like hand-made edits.

Themes pick the opponents; a seed makes a bracket repeatable ("seed 42" gives
everyone the same campaign). Rising difficulty spreads the game's own 39 CPU
levels evenly over the 52 rounds instead of the shipped curve.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from . import campaign as campaign_mod

THEMES = {
    "Shuffle": "Anyone from the roster, drawn at random.",
    "Legends only": "Every opponent is a Legendary card.",
    "One team per tournament": "Each tournament is played against one team's players.",
    "Rising stars": "Commons early, rarer cards later, Legendaries in the last tournaments.",
}
RARITY_ORDER = ("Common", "Rare", "Epic", "Legendary")
SLOTS = 8                     # 4 rounds x 2 opponents


class BracketError(ValueError):
    pass


@dataclass(frozen=True)
class Opponent:
    class_name: str           # e.g. "037_Larry_Bird_C"
    name: str
    team: str
    rarity: str               # "Common" ... "Legendary", or ""


def _pick(pool: list[Opponent], rng: random.Random, count: int,
          used: set[str]) -> list[Opponent]:
    """`count` opponents with distinct names, preferring ones not used yet."""
    fresh = [o for o in pool if o.name not in used]
    rng.shuffle(fresh)
    out, names = [], set()
    for o in fresh + rng.sample(pool, len(pool)):
        if o.name not in names:
            out.append(o)
            names.add(o.name)
        if len(out) == count:
            return out
    raise BracketError(f"only {len(names)} different players to choose from; {count} needed")


def generate(camp: campaign_mod.Campaign, opponents: list[Opponent], theme: str,
             seed: int, rising: bool = False) -> dict[str, dict]:
    """Campaign edits for every tournament."""
    if theme not in THEMES:
        raise BracketError(f"unknown theme {theme}")
    rng = random.Random(seed)
    tournaments = camp.tournaments
    used: set[str] = set()
    pools: list[list[Opponent]] = []

    if theme == "Shuffle":
        pools = [opponents] * len(tournaments)
    elif theme == "Legends only":
        legends = [o for o in opponents if o.rarity == "Legendary"]
        pools = [legends] * len(tournaments)
    elif theme == "One team per tournament":
        by_team: dict[str, list[Opponent]] = {}
        for o in opponents:
            by_team.setdefault(o.team, []).append(o)
        teams = sorted(t for t, members in by_team.items()
                       if t and len({m.name for m in members}) >= SLOTS)
        if not teams:
            raise BracketError(f"no team has {SLOTS} different players")
        rng.shuffle(teams)
        pools = [by_team[teams[i % len(teams)]] for i in range(len(tournaments))]
    else:                                         # Rising stars
        ranked = {r: [o for o in opponents if o.rarity == r] for r in RARITY_ORDER}
        for i in range(len(tournaments)):
            tier = min(len(RARITY_ORDER) - 1, i * len(RARITY_ORDER) // len(tournaments))
            pool = list(ranked[RARITY_ORDER[tier]])
            # A thin tier borrows from the next one up so a round never lacks players.
            j = tier
            while len({o.name for o in pool}) < SLOTS and j + 1 < len(RARITY_ORDER):
                j += 1
                pool += ranked[RARITY_ORDER[j]]
            pools.append(pool)

    levels = campaign_mod.enum_values(camp, "EAILevel")
    total_rounds = sum(len(t.rounds) for t in tournaments)
    edits: dict[str, dict] = {}
    k = 0
    for t, pool in zip(tournaments, pools):
        if not pool:
            raise BracketError(f"no players fit the {theme} theme")
        picks = _pick(pool, rng, len(t.rounds) * 2, used)
        used.update(o.name for o in picks)
        # Weaker-looking draws first: the final is the toughest pair.
        picks.sort(key=lambda o: RARITY_ORDER.index(o.rarity) if o.rarity in RARITY_ORDER else 0)
        rounds = {}
        for r in range(len(t.rounds)):
            entry = {"Opponents": [picks[2 * r].class_name, picks[2 * r + 1].class_name]}
            if rising and levels:
                entry["RoundAILevel"] = levels[min(len(levels) - 1,
                                                   k * len(levels) // max(1, total_rounds))]
            rounds[r] = entry
            k += 1
        edits[t.uid] = {"rounds": rounds}
    return edits


def describe(edits: dict[str, dict], camp: campaign_mod.Campaign,
             names: dict[str, str]) -> list[str]:
    """One line per tournament, for a preview."""
    out = []
    for t in camp.tournaments:
        rounds = edits.get(t.uid, {}).get("rounds", {})
        final = rounds.get(len(t.rounds) - 1, {}).get("Opponents", [])
        everyone = [n for r in rounds.values() for n in r.get("Opponents", [])]
        out.append(f"{t.city}: {', '.join(names.get(c, c) for c in everyone[:6])}"
                   + (" ..." if len(everyone) > 6 else "")
                   + (f"  | final: {' & '.join(names.get(c, c) for c in final)}" if final else ""))
    return out
