"""PG2's Season mode - the nearest thing it has to PG1's tournament campaign.

PG1's campaign is a list of tournaments, rounds and opponents. PG2 has none of
that as data: the schedule and playoff draw are made in code, from

* `Data/DefaultContentOfflineGameModes` - match lengths, playoff rules, and
  which CPU config plays each playoff round on each difficulty;
* `Teams/Blueprints/<Team>` - a strength and two gift players per team.

Those are what this module edits. A season already under way is in the save,
so changes may only show in a new one. Each team also names the card it awards
for a finished season; that is shown (`Team.reward_id`) but not editable, as
cards belong to the game's store economy. Season XP is with the sliders.

The gift players (`InitialSeasonCharacters`) are not a line-up. The game gives
them once, to a player who starts a first season without two cards of any one
team; the CPU's pairs are drawn from its whole roster.

The online Championship mode is not touched.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import pg2
from . import pg2gameplay as gp
from .gameconfig import ConfigError
from .pg2config import Setting, build_settings, shipped_settings, validate_settings

TEAM_DIR = "Teams/Blueprints/"
PLAYER_DIR = "Characters/Blueprints/Parameters/"
PLAYER_BASE = "_DefaultPlayerParameters"
STARTERS = 2
POWER_RANGE = (1, 10)               # the span of the shipped teams


class CampaignError(ValueError):
    pass


# --------------------------------------------------------------------------
# season rules
# --------------------------------------------------------------------------

_LENGTHS = tuple(f"MatchTime_{i}" for i in range(4))
_RANKS = ("Bronze", "Silver", "Gold")

# The CPU configs a season can use, as the game numbers them. Read off the
# `Level` each config carries; the numbers above 36 are the online ones.
AI_LEVEL_LABELS: dict[str, str] = {
    f"Level_{i + 1}": gp.LEVEL_LABELS[level] for i, level in enumerate(gp.AI_LEVELS)}
for _d, _level in enumerate(gp.AI_LEVELS):
    for _i, _stage in enumerate(("base", "bottom team", "top team", "easy break",
                                 "playoffs, last 4", "playoffs, last 8",
                                 "playoffs, semi-final", "final")):
        AI_LEVEL_LABELS[f"Level_{5 + 8 * _d + _i}"] = f"{gp.LEVEL_LABELS[_level]} season - {_stage}"
AI_CHOICES = tuple(AI_LEVEL_LABELS)


def _s(key, group, label, low=0, high=0, unit="", note="", kind="int", choices=()):
    return Setting(key, gp.OFFLINE_ASSET, group, label, low, high, unit, note, kind, choices)


SETTINGS: tuple[Setting, ...] = (
    *(_s(key, "Matches", label, kind="enum", choices=_LENGTHS,
         note="The four lengths themselves are set under Gameplay, Rules.")
      for key, label in (("TimeRegularMatch", "Regular season match length"),
                         ("TimePlayOffMatch", "Playoff match length"),
                         ("TimeFinalMatch", "Finals match length"))),
    _s("MaxRoundSameConference", "Matches", "Rounds against each conference rival", 1, 4,
       note="Sets how long a new season is: 1 gives 15 game days, 3 gives 45."),
    _s("LastPositionToPlayOff", "Playoffs", "Teams per conference in the playoffs", 8, 8,
       note="Shown for reference: the draw has eight places."),
    _s("MatchForWinPlayOff", "Playoffs", "Wins needed - playoff round", 1, 4),
    _s("MatchForWinPlayOffFinal", "Playoffs", "Wins needed - finals", 1, 4),
    *(_s(key, "Opponents", label, kind="enum", choices=_RANKS)
      for key, label in (("SecondHalfRegularSeasonCharLevel", "Card rank - second half"),
                         ("PlayOffsSeasonCharLevel", "Card rank - playoffs"),
                         ("FinalSeasonCharLevel", "Card rank - finals"))),
    _s("ConsecutiveLosesForBreakAI", "Comeback help", "Losses in a row before the CPU eases off",
       1, 82),
    _s("MatchWithBreakAI", "Comeback help", "Matches the CPU stays easy", 0, 82),
    *(_s(f"SeasonAIConfiguration[{d}].{field}", "CPU by round",
         f"{gp.LEVEL_LABELS[level]} - {label}", kind="enum", choices=AI_CHOICES)
      for d, level in enumerate(gp.AI_LEVELS)
      for field, label in (("PlayOff[0]", "playoffs, round 1"), ("PlayOff[1]", "playoffs, round 2"),
                           ("PlayOff[2]", "playoffs, semi-final"), ("PlayOff[3]", "finals"),
                           ("Break", "while easing off"))),
)
SETTING_BY_KEY = {s.key: s for s in SETTINGS}


def length_labels(rules: dict[str, str]) -> dict[str, str]:
    """{"MatchTime_0": "3 minutes"} from the lengths on the Rules page."""
    out = {}
    for i, choice in enumerate(_LENGTHS):
        minutes, seconds = divmod(int(float(rules[f"MapMatchTimeSetting[{i}].TimeValue"])), 60)
        out[choice] = (f"{minutes}:{seconds:02d} minutes" if seconds and minutes
                       else f"{seconds} seconds" if seconds
                       else f"{minutes} minute{'s' if minutes != 1 else ''}")
    # The page finds a choice by its text, so two of the same length need telling apart.
    texts = list(out.values())
    return {c: f"{t} (choice {i + 1})" if texts.count(t) > 1 else t
            for i, (c, t) in enumerate(out.items())}


def shipped_season(read: gp.Reader) -> dict[str, str]:
    return shipped_settings(read, SETTING_BY_KEY)


def validate_season(values: dict[str, str]) -> dict[str, str]:
    try:
        return validate_settings(SETTING_BY_KEY, "season", values)
    except ConfigError as exc:
        raise CampaignError(str(exc)) from exc


def build_season(read: gp.Reader, values: dict[str, str]) -> dict[str, gp.Pair]:
    return build_settings(read, SETTING_BY_KEY, validate_season(values))


# --------------------------------------------------------------------------
# teams
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Team:
    key: str                        # blueprint name, "BostonCeltics"
    name: str
    conference: str                 # "East" or "West"
    power: int
    starters: tuple[str, ...]       # player blueprints, "060_Al_Horford"
    reward_id: str                  # read-only, see the module notes


def _starter_path(slot: int) -> str:
    return f"InitialSeasonCharacters[{slot}].CharacterParamsClass"


def read_team(read: gp.Reader, key: str) -> Team:
    starters = [_starter_path(i) for i in range(STARTERS)]
    v = gp.effective(read, TEAM_DIR + key, "", ["Name", "Conference", "HistoricalPower",
                                               "SeasonCompletedRewardedCharacterID", *starters])
    return Team(key, str(v.get("Name", key)), str(v.get("Conference", "")).rpartition("::")[2],
                v.get("HistoricalPower", 0),
                tuple(v[s].rpartition("/")[2].partition(".")[0] for s in starters if s in v),
                str(v.get("SeasonCompletedRewardedCharacterID", "")))


def team_keys(archive: pg2.PG2Archive) -> list[str]:
    """Every team blueprint that plays a season: the ones with starting players."""
    read = gp.archive_reader(archive)
    names = sorted(f[len(TEAM_DIR):-len(".uasset")] for f in archive.files
                   if f.startswith(TEAM_DIR) and f.endswith(".uasset"))
    return [k for k in names if len(read_team(read, k).starters) == STARTERS]


def player_keys(archive: pg2.PG2Archive) -> list[str]:
    """Player blueprints that can be a starter."""
    return sorted(f[len(PLAYER_DIR):-len(".uasset")] for f in archive.files
                  if f.startswith(PLAYER_DIR) and f.endswith(".uasset")
                  and "/" not in f[len(PLAYER_DIR):] and PLAYER_BASE not in f)


def build_teams(read: gp.Reader, edits: dict[str, dict]) -> dict[str, gp.Pair]:
    """`{team: {"power": 7, "starters": ["060_Al_Horford", None]}}`.

    None keeps a starter. A player must be readable through `read`, so one that
    does not exist is refused here instead of crashing the season.
    """
    built: dict[str, gp.Pair] = {}
    for key, edit in edits.items():
        unknown = set(edit) - {"power", "starters"}
        if unknown:
            raise CampaignError(f"cannot edit {', '.join(sorted(unknown))} of a team")
        team, path = read_team(read, key), TEAM_DIR + key
        if len(team.starters) != STARTERS:
            raise CampaignError(f"{key} does not play in a season")
        asset = gp.Asset(read(path))
        if edit.get("power") is not None:
            power, (low, high) = edit["power"], POWER_RANGE
            if isinstance(power, bool) or not isinstance(power, int) or not low <= power <= high:
                raise CampaignError(f"{team.name}: strength must be {low} to {high}")
            gp.write_values(read, asset, path, "", {"HistoricalPower": ("int", power)})
        starters = list(edit.get("starters") or ())
        if len(starters) > STARTERS:
            raise CampaignError(f"{team.name} has {STARTERS} starting players")
        final = [new or old for new, old in
                 zip(starters + [None] * (STARTERS - len(starters)), team.starters)]
        if starters and final[0] == final[1]:
            raise CampaignError(f"{team.name}: the two starting players must differ")
        for slot, (player, old) in enumerate(zip(final, team.starters)):
            if player == old:
                continue
            try:
                read(PLAYER_DIR + player)
            except gp.PG2GameplayError as exc:
                raise CampaignError(f"there is no PG2 player {player}") from exc
            asset.put(asset.index_of(""), _starter_path(slot),
                      f"/Game/{PLAYER_DIR}{player}.{player}_C")
        pair = asset.build()
        if pair != read(path):
            built[path] = pair
    return built
