"""The order of a team's players in the player picker.

NBA Playgrounds stores no line-up per team. It lists every player once, and the
picker shows a team's players in the order that list has them. So a team is
reordered by dealing its own places in the list out again; everybody else
stays exactly where they are.
"""

from __future__ import annotations

from typing import Iterable, Mapping, Sequence


def line_up(listed: Sequence[str], team_of: Mapping[str, str], team: str,
            wanted: Iterable[str] = ()) -> list[str]:
    """`team`'s players as the game will show them.

    Players in `wanted` come first, in that order; those it leaves out (added
    or moved here later) follow in the list's own order. Players in `wanted`
    who are no longer on the team are passed over.
    """
    members = [p for p in listed if team_of.get(p) == team]
    here = set(members)
    first = [p for p in dict.fromkeys(wanted) if p in here]
    return first + [p for p in members if p not in set(first)]


def arrange(listed: Sequence[str], team_of: Mapping[str, str],
            orders: Mapping[str, Sequence[str]]) -> list[int]:
    """Where each place in the new list takes its entry from in the old one."""
    place = {p: i for i, p in enumerate(listed)}
    out = list(range(len(listed)))
    for team, wanted in orders.items():
        spots = [i for i, p in enumerate(listed) if team_of.get(p) == team]
        for spot, player in zip(spots, line_up(listed, team_of, team, wanted)):
            out[spot] = place[player]
    return out
