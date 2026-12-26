"""Gameplay sliders for NBA 2K Playgrounds 2 - the PG2 side of `sliders`.

PG2 keeps the same idea as PG1 (play balance as cooked data) but moved nearly
everything, including what PG1 left in `DefaultGame.ini`, into blueprints:

* `Characters/AI/AIConfig_{Easy,Medium,Hard,NBA}` - the four difficulties the
  game calls Rookie, Regular, Expert and NBA. Each is a *child blueprint* of
  `_DefaultAIConfig` and stores only what differs from it, so a value missing
  from a difficulty is inherited from the parent. `read_ai_level` follows that
  chain; writing a missing value inserts it into the difficulty itself. The
  parent is never edited: every config in the game hangs off it.
* The Season configs (`Season_*`) descend from the four difficulties, so an
  edit to a difficulty reaches Season by itself except where a Season config
  sets the same value again. `season=True` rewrites those too. The online
  Championship configs descend from the same four and are never written, but
  inherit in the same way.
* `Characters/Blueprints/NBCharacterMatch` - block and rebound reach, movement.
* `Actors/Ball/Blueprints/Ball`, `Actors/Basket/Blueprints/Basket_01`.
* `Data/DefaultContentGameplay` - shot meter and Lottery Picks (PG1's Crazy
  Events). `Data/DefaultContentProgression` - XP and rank thresholds.

A slider's `id` is the path of its value inside the asset's property list:
`StealProbabilities`, `LooseWinPressureZone.X`, `WinCustomMatch.UserXP`,
`ExperienceToLevelUpCharacter[1].Gold`.

Assets are addressed the way `pg2.PG2Archive` does it - a content path without
extension - and travel as `(uasset, uexp)` pairs. A `Reader` returns the pair
for a path. Because sliders, rules and the campaign share some assets, build
one layer, wrap the reader with `overlay`, and build the next on top.

Currency, store and online settings are deliberately not offered.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import pg2, pg2pkg, roster, sliders

Pair = tuple[bytes, bytes]
Reader = Callable[[str], Pair]


class PG2GameplayError(ValueError):
    pass


# --------------------------------------------------------------------------
# readers
# --------------------------------------------------------------------------

def archive_reader(archive: pg2.PG2Archive) -> Reader:
    """A reader over the shipped paks (cached: these assets are read a lot)."""
    cache: dict[str, Pair] = {}

    def read(path: str) -> Pair:
        if path not in cache:
            if not archive.has(path):
                raise PG2GameplayError(f"{path} is not in the PG2 paks")
            cache[path] = (archive.read_file(path + ".uasset"),
                           archive.read_file(path + ".uexp"))
        return cache[path]
    return read


def overlay(read: Reader, built: dict[str, Pair]) -> Reader:
    """`read`, but with already modified assets in front."""
    return lambda path: built[path] if path in built else read(path)


# --------------------------------------------------------------------------
# one asset, open for editing
# --------------------------------------------------------------------------

_STRUCT_PARTS = {"Vector2D": ("X", "Y"), "Vector": ("X", "Y", "Z"),
                 "Rotator": ("Pitch", "Yaw", "Roll")}
_INSERT_TYPES = {"float": "FloatProperty", "int": "IntProperty", "bool": "BoolProperty"}


class Asset:
    """A split package open for value edits, through `pg2pkg`.

    Adds two things to `pg2pkg.PropertyList`: the parts of a plain vector can
    be addressed (`BoundsMin.X`), and a value that does not change leaves the
    package's bytes alone.
    """

    def __init__(self, pair: Pair):
        self.pair = pair
        self.package = pg2pkg.Package.from_parts(*pair)
        self._lists: dict[int, pg2pkg.PropertyList] = {}
        self._dirty: set[int] = set()

    def index_of(self, export: str) -> int:
        """An export by name; "" is the class default object, where a blueprint
        keeps its values."""
        index = self.package.find_export(export) if export else self.package.default_object()
        if index < 0:
            raise PG2GameplayError(f"no export {export or 'Default__*'} in this package")
        return index

    def props(self, index: int) -> pg2pkg.PropertyList:
        if index not in self._lists:
            self._lists[index] = self.package.properties(index)
        return self._lists[index]

    def parent_path(self) -> str:
        """Content path of the parent blueprint, or "" for a native parent."""
        for i, export in enumerate(self.package.exports):
            if self.package.class_of(i) == "BlueprintGeneratedClass":
                if export.super_index < 0:
                    path = self.package.object_path(export.super_index)
                    if path.startswith("/Game/"):
                        return path[len("/Game/"):].partition(".")[0]
                return ""
        return ""

    def _vector(self, index: int, path: str):
        """(property path, native struct, part number) for `Vector.X` paths."""
        head, _, part = path.rpartition(".")
        prop = self.props(index).find(head) if head else None
        if prop is None or not isinstance(prop.value, pg2pkg.Native):
            return None
        parts = _STRUCT_PARTS.get(prop.value.struct, ())
        return (head, prop.value, parts.index(part)) if part in parts else None

    def get(self, index: int, path: str):
        """The value the asset itself stores, or None."""
        vector = self._vector(index, path)
        if vector:
            return vector[1].values[vector[2]]
        return self.props(index).get(path)

    def put(self, index: int, path: str, value, insert: str = "") -> bool:
        """Write a value. One the asset does not store is added when `insert`
        names its property type, otherwise nothing happens and it returns False."""
        have = self.get(index, path)
        if have is None and not insert:
            return False
        if isinstance(have, float):
            if have == roster.as_float32(float(value)):
                return True
        elif have is not None and have == value:
            return True
        vector = self._vector(index, path)
        try:
            if vector:
                head, native, part = vector
                values = list(native.values)
                values[part] = float(value)
                self.props(index).set(head, values)
            elif have is None:
                self.props(index).set(path, value, type=insert)
            else:
                self.props(index).set(path, value)
        except pg2pkg.PackageError as exc:
            raise PG2GameplayError(str(exc)) from exc
        self._dirty.add(index)
        return True

    def insert_vector2d(self, index: int, name: str, x: float, y: float) -> None:
        self.props(index).set(name, [x, y], type="StructProperty", struct="Vector2D")
        self._dirty.add(index)

    def build(self) -> Pair:
        """The edited package. The original pair if nothing really changed."""
        if not self._dirty:
            return self.pair
        for index in self._dirty:
            self._lists[index].commit()
        self._dirty.clear()
        return self.package.to_parts()


def class_chain(read: Reader, path: str) -> list[Asset]:
    """The asset, then each parent blueprint up to the native class."""
    chain: list[Asset] = []
    seen: set[str] = set()
    while path and path not in seen:
        seen.add(path)
        chain.append(Asset(read(path)))
        path = chain[-1].parent_path()
    return chain


def effective(read: Reader, path: str, export: str, ids: Iterable[str]) -> dict[str, object]:
    """The value each id has in game, following the parent blueprints.

    An id nothing in the chain stores is left out: it sits at a default inside
    the executable, which the data cannot tell us.
    """
    chain = class_chain(read, path) if not export or export.startswith("Default__") \
        else [Asset(read(path))]
    out: dict[str, object] = {}
    for name in ids:
        for depth, asset in enumerate(chain):
            index = asset.index_of(export) if depth == 0 else asset.index_of("")
            value = asset.get(index, name)
            if value is not None:
                out[name] = value
                break
    return out


# --------------------------------------------------------------------------
# where the numbers live
# --------------------------------------------------------------------------

AI_DIR = "Characters/AI/"
CHARACTER_ASSET = "Characters/Blueprints/NBCharacterMatch"
BALL_ASSET = "Actors/Ball/Blueprints/Ball"
BASKET_ASSET = "Actors/Basket/Blueprints/Basket_01"
GAMEPLAY_ASSET = "Data/DefaultContentGameplay"
PROGRESSION_ASSET = "Data/DefaultContentProgression"
OFFLINE_ASSET = "Data/DefaultContentOfflineGameModes"

AI_LEVELS = ("Easy", "Medium", "Hard", "NBA")
AI_ASSETS = {level: f"{AI_DIR}AIConfig_{level}" for level in AI_LEVELS}
# What the difficulty menu calls them.
LEVEL_LABELS = {"Easy": "Rookie", "Medium": "Regular", "Hard": "Expert", "NBA": "NBA"}
SEASON_STAGES = ("Base", "Bottom01", "Break", "Top01", "Playoffs8th", "Playoffs4th",
                 "PlayoffsSemifinal", "Final")
SEASON_ASSETS = {level: tuple(f"{AI_DIR}Season_{level}/AIConfig_Ss{level}_{stage}"
                              for stage in SEASON_STAGES) for level in AI_LEVELS}

GROUP_AI = "ai"
GROUP_CHARACTER = "character"
GROUP_MOVEMENT = "movement"
GROUP_BALL = "ball"
GROUP_BASKET = "basket"
GROUP_CONTENT = "content"
GROUP_PROGRESSION = "progression"
GROUP_OFFLINE = "offline"

# group -> (asset, export); "" means the class default object.
GROUP_TARGETS: dict[str, tuple[str, str]] = {
    GROUP_CHARACTER: (CHARACTER_ASSET, ""),
    GROUP_MOVEMENT: (CHARACTER_ASSET, "CharMoveComp"),
    GROUP_BALL: (BALL_ASSET, ""),
    GROUP_BASKET: (BASKET_ASSET, ""),
    GROUP_CONTENT: (GAMEPLAY_ASSET, ""),
    GROUP_PROGRESSION: (PROGRESSION_ASSET, ""),
    GROUP_OFFLINE: (OFFLINE_ASSET, ""),
}
GLOBAL_ASSETS = tuple(dict.fromkeys(asset for asset, _ in GROUP_TARGETS.values()))


@dataclass(frozen=True)
class Slider:
    id: str                 # value path inside the export, see the module notes
    label: str
    group: str
    kind: str               # "float" or "int"
    minimum: float
    maximum: float
    note: str = ""
    unit: str = ""

    @property
    def step(self) -> float:
        if self.kind == "int":
            return 1.0
        span = self.maximum - self.minimum
        return 0.0001 if span <= 0.1 else 0.01 if span <= 5 else 0.1 if span <= 50 else 1.0


@dataclass(frozen=True)
class Category:
    title: str
    blurb: str
    sliders: tuple[Slider, ...]


def _pct(key, label, note=""):
    return Slider(key, label, GROUP_AI, "float", 0, 100, note, "%")


def _ipct(key, label, note=""):
    return Slider(key, label, GROUP_AI, "int", 0, 100, note, "%")


def _time(key, label, top=20, note=""):
    return Slider(key, label, GROUP_AI, "float", 0, top, note, "s")


def _dist(key, label, top=1500, note=""):
    return Slider(key, label, GROUP_AI, "float", 0, top, note, "cm")


def _unit(key, label, note=""):
    return Slider(key, label, GROUP_AI, "float", 0, 1, note)


# PG1 AI sliders PG2 has no value for: the property is gone, or (pump fakes in
# a row) no shipped config sets it.
GONE_FROM_PG1 = frozenset({
    "MaxChainedFeintedShots", "DribbleMaxDistance", "DribbleMaxAngle",
    "DefenseReboundMaxDistance", "AttackReboundMaxDistance",
    "FollowSwitchFarDistance", "FollowSwitchNearDistance",
})

# New in PG2, added to the PG1 category of the same title.
_AI_EXTRA: dict[str, tuple[Slider, ...]] = {
    "CPU Shot Selection": (
        _time("BaseShotNormalInterval", "Time between shots - normal"),
        _time("BaseShotSpecialInterval", "Time between shots - dunks and alley-oops"),
        _time("ShotIntervalVariation", "Time between shots - randomness", 10),
        _pct("NormalShootProbabilityMaxPositiveOffset", "Close shot frequency swing - up"),
        _pct("NormalShootProbabilityMaxNegativeOffset", "Close shot frequency swing - down"),
        _pct("ThreePointProbabilityMaxPositiveOffset", "Three-point frequency swing - up"),
        _pct("ThreePointProbabilityMaxNegativeOffset", "Three-point frequency swing - down"),
        _pct("DunkProbabilityMaxPositiveOffset", "Dunk frequency swing - up"),
        _pct("DunkProbabilityMaxNegativeOffset", "Dunk frequency swing - down"),
    ),
    "CPU Shot Success": (
        _pct("HumanTeammateAlleyOopScoreProbability", "Alley-oop finish % with a human passer"),
        _pct("DoubleAlleyOopScoreProbability", "Double alley-oop finish %"),
        _pct("AutoAlleyOopScoreProbability", "Self alley-oop finish %"),
        _unit("BaseScoreChanceNormal", "Base scoring chance - normal shots",
              "A second, 0-1 success scale PG2 adds beside the percentages above. How "
              "the two combine is in code and is not confirmed."),
        _unit("BaseScoreChanceSpecial", "Base scoring chance - dunks and alley-oops"),
        _unit("ChanceLoweredOnStreak", "Chance lost per basket in a row"),
        _unit("LowerChanceWhenWinning", "Chance lost while winning"),
        _unit("RaiseChanceWhenLosing", "Chance gained while losing",
              "The CPU's comeback help."),
    ),
    "CPU On Fire": (
        _ipct("OnFireOtherSideProbability", "Full-court shot frequency on fire"),
        _ipct("OnFireDoubleAlleyOopProbability", "Double alley-oop frequency on fire"),
        _ipct("OnFireAutoAlleyOopProbability", "Self alley-oop frequency on fire"),
    ),
    "CPU Passing & Dribbling": (
        _pct("AlleyPassProbabilities", "Alley-oop pass frequency"),
        _pct("UnderAttackPassProbabilities", "Pass frequency under pressure"),
        _time("MinDribbleWaitTime", "Time between dribble moves - shortest"),
        _time("MaxDribbleWaitTime", "Time between dribble moves - longest"),
        _pct("BodyDodgeProbabilities", "Body dodge frequency"),
        _time("MinBodyDodgeWaitTime", "Time between body dodges - shortest"),
        _time("MaxBodyDodgeWaitTime", "Time between body dodges - longest"),
        _pct("AutoAlleyOopFreeRoadProbability", "Self alley-oop with a clear lane"),
        _pct("AnkleBreakerCrossoverToPassChance", "Ankle breaker into a pass"),
        _pct("CrazySpeedDribbleProbabilities", "Dribble moves during Super Speed"),
    ),
    "CPU Blocks & Steals": (
        _pct("EnemyLotteryPickBlockProbabilities", "Block frequency against a Lottery Pick"),
        _pct("StealAnkleBreakerProbabilities", "Steal frequency after an ankle breaker"),
        _pct("StealBeingPushedProbabilities", "Steal frequency when you are pushed"),
        _pct("StealAfterPassProbabilities", "Steal frequency on a pass"),
    ),
    "CPU Physicality": (
        _pct("PushAnkleBreakerProbabilities", "Push frequency after an ankle breaker"),
        _pct("PushBeingPushedProbabilities", "Push frequency when pushed"),
        _ipct("ReactDefensiveBlockElbowProbability", "Boxed in - elbow"),
        _ipct("ReactDefensiveBlockPassProbability", "Boxed in - pass"),
        _ipct("ReactDefensiveBlockShootProbability", "Boxed in - shoot"),
        _ipct("ReactDefensiveBlockDribbleProbability", "Boxed in - dribble move"),
        _ipct("ReactDefensiveBlockBodyDodgeProbability", "Boxed in - body dodge"),
    ),
    "CPU Rebounding": (
        _dist("ReboundMaxDistance", "Rebound range"),
        _dist("MaxReboundHeight", "Highest ball it goes up for"),
        _dist("MinReboundHeight", "Lowest ball it goes up for"),
        _time("ReboundPredictionTime", "How far ahead it reads the ball", 3),
    ),
    "CPU Defensive Positioning": (
        _dist("FollowSwitchDistanceThreshold", "Switch opponents beyond"),
        _dist("FollowVeryCloseDistance", "Glued marking distance"),
        _dist("FollowVeryCloseDistanceWithBall", "Glued marking on the carrier"),
        _time("FollowMaxDelay", "Marking reaction delay", 3, "Lower reacts faster."),
        _time("DefenseSprintDecisionInterval", "Sprint decision interval - defense", 5),
    ),
}

_AI_RANGE = {"MinStaminaToAttackSprint": 1000, "MinStaminaToDefenseSprint": 1000}


def _ai_categories() -> tuple[Category, ...]:
    """PG1's CPU categories with PG2's property set."""
    out = []
    for cat in sliders.CATEGORIES:
        rows = []
        for spec in cat.sliders:
            if spec.group != sliders.GROUP_AI or spec.key in GONE_FROM_PG1:
                continue
            whole = spec.kind == "int" or spec.key.startswith("OnFire")
            top = _AI_RANGE.get(spec.key, spec.maximum)
            unit = "" if spec.key in _AI_RANGE else spec.unit
            rows.append(Slider(spec.id, spec.label, GROUP_AI, "int" if whole else "float",
                               spec.minimum, top, spec.note, unit))
        if rows:
            out.append(Category(cat.title, cat.blurb,
                                tuple(rows) + _AI_EXTRA.get(cat.title, ())))
    return tuple(out)


def _s(group, key, label, low, high, unit="", note="", kind="float"):
    return Slider(key, label, group, kind, low, high, note, unit)


def _i(group, key, label, low, high, unit="", note=""):
    return Slider(key, label, group, "int", low, high, note, unit)


_EVENTS = (("Fire", "Supercharged Ball"), ("Dunk", "Dunks x2"), ("Triple", "Threes x2"),
           ("Time", "Shot Clock Speed-Up"), ("Speed", "Super Speed"),
           ("FrozenBasket", "Frozen Hoop"), ("SuperPower", "Super Power"),
           ("Curse", "Cursed"), ("AnkleBreaker", "Ankle Breaker"))

_C, _M, _B, _G, _P, _O = (GROUP_CHARACTER, GROUP_MOVEMENT, GROUP_BALL, GROUP_CONTENT,
                          GROUP_PROGRESSION, GROUP_OFFLINE)

CATEGORIES: tuple[Category, ...] = _ai_categories() + (
    Category("Movement", "Applies to every player on the court, yours included.", (
        _s(_M, "MaxWalkSpeed", "Base movement speed", 0, 2000, "cm/s",
           "No effect seen in game: each player's own speeds win. Set those on the Roster tab."),
        _s(_M, "MaxAcceleration", "Acceleration", 0, 10000, "cm/s2"),
        _s(_M, "GroundFriction", "Ground friction", 0, 50, "",
           "Higher stops and turns more sharply."),
        _s(_M, "JumpZVelocity", "Jump power", 0, 3000, "cm/s",
           "No effect seen in game: animation drives the jumps."),
        _s(_M, "RotationRate.Yaw", "Turn rate", 0, 3000, "deg/s"),
        _s(_M, "BrakingDecelerationFalling", "Air braking", 0, 5000),
        _s(_M, "AirControl", "Air control", 0, 1, "", "Shipped at 0 - jumps are on rails."),
        _s(_M, "GravityScale", "Gravity scale", 0, 3, "",
           "Shipped at 0; animation drives the jumps."),
    )),
    Category("Blocks & Rebounds - Reach", "The reach behind a block or rebound, for both sides.", (
        _s(_C, "BlockerAngle", "Block arc", 0, 360, "deg"),
        _s(_C, "BlockAttachBallDistance", "Block reach", 0, 400, "cm"),
        _s(_C, "MaxBlockTrajectoryDistance", "Block prediction range", 0, 3000, "cm"),
        _s(_C, "DunkBlockAttachBallDistance", "Dunk block reach", 0, 400, "cm"),
        _s(_C, "MaxDunkBlockDistance", "Dunk block range", 0, 1500, "cm"),
        _s(_C, "DunkBlockMinHeight", "Dunk block minimum height", 0, 800, "cm"),
        _s(_C, "FingerRollBlockAttachBallDistance", "Finger-roll block reach", 0, 400, "cm"),
        _s(_C, "FingerRollBlockMinHeight", "Finger-roll block minimum height", 0, 800, "cm"),
        _s(_C, "ReboundAttachBallDistance", "Rebound reach", 0, 500, "cm"),
        _s(_C, "MaxReboundOverTheCharacterDistance", "Rebound reach overhead", 0, 500, "cm"),
        _s(_C, "ShouldReboundAlleyOopMaxPredictedBallHeight",
           "Alley-oop rebound height limit", 0, 2000, "cm"),
        _s(GROUP_BASKET, "ReboundAreaRadius", "Rebound area around the hoop", 0, 1500, "cm"),
    )),
    Category("Ball Physics", "How the ball behaves off the rim, the wall and a missed dunk.", (
        _s(_B, "HoopRestitutionMinScale", "Rim bounce - softest", 0, 3),
        _s(_B, "HoopRestitutionMaxScale", "Rim bounce - hardest", 0, 3),
        _s(_B, "WallRestitution", "Wall bounce", 0, 2),
        _s(_B, "HoopBallVelocityModifierClamp.X", "Speed off the rim - slowest", 0, 3000, "cm/s"),
        _s(_B, "HoopBallVelocityModifierClamp.Y", "Speed off the rim - fastest", 0, 3000, "cm/s"),
        _s(_B, "TimeAfterReboundToAllowGrabBall", "Grab lockout after a rebound", 0, 3, "s"),
        _s(_B, "TimeAfterScoreToAllowGrabCandidates", "Grab lockout after a basket", 0, 3, "s"),
        _s(_B, "MinDunkFailReboundForce", "Missed dunk kick-out - weakest", 0, 3000),
        _s(_B, "MaxDunkFailReboundForce", "Missed dunk kick-out - strongest", 0, 3000),
        _s(_B, "FrozenBasketBrokenReboundForce", "Frozen Hoop kick-out", 0, 3000),
    )),
    Category("Shot Meter & Bonuses", "Global rules, applied to both sides.", (
        _s(_G, "PerfectShotThreshold", "Perfect release window", 0.0002, 0.1, "",
           "Shipped at 0.0015, much tighter than PG1's 0.01."),
        _i(_G, "PerfectPointBonus", "Perfect shot bonus", 0, 10, "pts"),
        _i(_G, "FirstPointBonus", "First basket bonus", 0, 10, "pts"),
        _i(_G, "AlleyOopOnFireComboBonus", "On-fire alley-oop bonus", 0, 10, "pts"),
        _i(_G, "AlleyOopOnFireComboMultiplier", "On-fire alley-oop multiplier", 1, 10, "x"),
        _i(_G, "DoubleAlleyOopOnFireComboBonus", "On-fire double alley-oop bonus", 0, 10, "pts"),
        _i(_G, "AutoAlleyOopOnFireComboBonus", "On-fire self alley-oop bonus", 0, 10, "pts"),
        _s(_G, "OnDunkTimeDilation", "Dunk slow motion speed", 0.05, 1, "x",
           "1 turns the slow motion off."),
        _s(_G, "OnDunkEffectDuration", "Dunk slow motion length", 0, 3, "s"),
        _i(_O, "ShortCharacterMaxHeightFeet", "Short player cutoff - feet", 4, 8),
        _i(_O, "ShortCharacterMaxHeightInches", "Short player cutoff - inches", 0, 11),
    )),
    Category("Lottery Picks - Meter", "PG1 called these Crazy Events: what fills the ball.", (
        _i(_G, "GameplayInitialSettingsEditor.HomeCrazyEventBarPoints",
           "Points to fill the ball - home", 1, 200, "",
           "PG1's 'necessary points'. That this is the ball's size is read from its name."),
        _i(_G, "GameplayInitialSettingsEditor.AwayCrazyEventBarPoints",
           "Points to fill the ball - away", 1, 200),
        _i(_G, "CrazyEvent2PointValue", "Meter value - two pointer", -50, 50),
        _i(_G, "CrazyEvent3PointValue", "Meter value - three pointer", -50, 50),
        _i(_G, "CrazyEventDunkValue", "Meter value - dunk", -50, 50),
        _i(_G, "CrazyEventAlleyOopValue", "Meter value - alley-oop", -50, 50),
        _i(_G, "CrazyEventDoubleAlleyOopValue", "Meter value - double alley-oop", -50, 50),
        _i(_G, "CrazyEventAutoAlleyOopValue", "Meter value - self alley-oop", -50, 50),
        _i(_G, "AnkleBreakerCrazyEventValue", "Meter value - ankle breaker", -50, 50),
        _i(_G, "BlockCrazyEventValue", "Meter value - block", -50, 50),
        _i(_G, "StealCrazyEventValue", "Meter value - steal", -50, 50),
        _i(_G, "ReboundCrazyEventValue", "Meter value - rebound", -50, 50),
        _i(_G, "PushCrazyEventValue", "Meter value - pushing", -50, 50),
    )),
    Category("Lottery Picks - Odds", "Draw weights, and how they drift for the team behind.", (
        *(_s(_G, f"{key}EventWeight", f"Weight - {name}", 0, 50) for key, name in _EVENTS),
        *(_s(_G, f"{key}EventDeltaWeightLosingTeam", f"Losing team - {name}", -20, 20)
          for key, name in _EVENTS + (("Stars", "Multiplier Stars"),)),
        _i(_G, "MinimumPointDifferenceForIncrementsAndDecrements",
           "Point gap before the drift applies", 0, 50, "pts"),
    )),
    Category("Lottery Picks - Effects", "How long each pick lasts and what it is worth.", (
        _s(_G, "DunkEventDuration", "Dunks x2 duration", 0, 180, "s"),
        _i(_G, "DunkEventMultiplier", "Dunks x2 multiplier", 1, 10, "x"),
        _s(_G, "TripleEventDuration", "Threes x2 duration", 0, 180, "s"),
        _i(_G, "TripleEventMultiplier", "Threes x2 multiplier", 1, 10, "x"),
        _s(_G, "StarsEventDuration", "Multiplier Stars duration", 0, 180, "s"),
        *(_i(_G, f"StarsEventMultipliers[{n}]", f"Multiplier Stars - star {n + 1}", 1, 20, "x")
          for n in range(3)),
        _s(_G, "StarRadius", "Star radius", 0, 600, "cm"),
        _s(_G, "MinDistanceBetweenStars", "Star spacing", 0, 1500, "cm"),
        _s(_G, "CrazyTimeEventDuration", "Shot Clock Speed-Up duration", 0, 180, "s"),
        _s(_G, "CrazyTimeMultiplier", "Shot Clock Speed-Up factor", 0, 10, "x"),
        _s(_G, "CrazySpeedEventDuration", "Super Speed duration", 0, 180, "s"),
        _i(_G, "FrozenBasketHitPoints", "Frozen Hoop hits to break", 1, 30),
        _i(_G, "FrozenBasketDunkDamage", "Frozen Hoop damage per dunk", 0, 30),
        _s(_G, "CrazySuperPowerEventDuration", "Super Power duration", 0, 180, "s"),
        _s(_G, "CrazyCurseEventDuration", "Cursed duration", 0, 180, "s"),
        _s(_G, "CrazyAnkleBreakerEventDuration", "Ankle Breaker duration", 0, 180, "s"),
        _i(_G, "CrazyAnkleBreakerEventMultiplier", "Ankle Breaker multiplier", 1, 10, "x"),
        _s(_G, "CrazyAnkleBreakerEventExtraPointsTimer", "Ankle Breaker bonus window", 0, 30, "s"),
    )),
    Category("Progression - XP", "Profile XP for offline play, and the XP a player card needs "
             "for its next rank. Coins and paid currency are not offered.", (
        _i(_P, "WinCustomMatch.UserXP", "Win - Exhibition", 0, 5000, "XP"),
        _i(_P, "LoseCustomMatch.UserXP", "Loss - Exhibition", 0, 5000, "XP"),
        _i(_P, "WinCustom3Points.UserXP", "Win - three-point contest", 0, 5000, "XP"),
        _i(_P, "LoseCustom3Points.UserXP", "Loss - three-point contest", 0, 5000, "XP"),
        _i(_P, "WinSeasonMatchReward.UserXP", "Win - Season match", 0, 5000, "XP"),
        _i(_P, "LoseSeasonMatchReward.UserXP", "Loss - Season match", 0, 5000, "XP"),
        *(_i(_P, f"ExperienceToLevelUpCharacter[{n}].{rank}", f"{rank} rank - card tier {n + 1}",
             1, 20000, "XP", "Tier order (common, epic, legendary) is assumed from the "
             "rising values.")
          for n in range(3) for rank in ("Silver", "Gold")),
        *(_i(_P, f"StatLimitsByLevel[{n}]", f"Highest rating - {rank}", 1, 100, "",
             "The cap on every rating at this rank.")
          for n, rank in enumerate(("Bronze", "Silver", "Gold"))),
    )),
)

ALL_SLIDERS: dict[str, Slider] = {s.id: s for cat in CATEGORIES for s in cat.sliders}
AI_SLIDERS: tuple[Slider, ...] = tuple(s for s in ALL_SLIDERS.values() if s.group == GROUP_AI)


def clamp(spec: Slider, value: float) -> float:
    value = max(spec.minimum, min(spec.maximum, float(value)))
    return float(round(value)) if spec.kind == "int" else roster.as_float32(value)


def same_value(kind: str, a, b) -> bool:
    if a is None or b is None:
        return a is b
    if kind == "float":
        return roster.as_float32(float(a)) == roster.as_float32(float(b))
    return int(round(a)) == int(round(b))


# --------------------------------------------------------------------------
# reading
# --------------------------------------------------------------------------

def read_ai_level(read: Reader, level: str) -> dict[str, float]:
    """The CPU numbers a difficulty plays with, inherited ones included."""
    if level not in AI_ASSETS:
        raise PG2GameplayError(f"unknown difficulty {level}")
    return effective(read, AI_ASSETS[level], "", [s.id for s in AI_SLIDERS])


def read_globals(read: Reader) -> dict[str, float]:
    out: dict[str, float] = {}
    for group, (asset, export) in GROUP_TARGETS.items():
        ids = [s.id for s in ALL_SLIDERS.values() if s.group == group]
        out.update(effective(read, asset, export, ids))
    return out


def read_current(read: Reader, level: str = "Medium") -> dict[str, float]:
    values = read_ai_level(read, level)
    values.update(read_globals(read))
    return values


def shipped_by_level(read: Reader) -> dict[str, dict[str, float]]:
    """{slider id: {level: value}} for the CPU sliders. A level that leaves a
    value at the executable's own default has no entry."""
    levels = {level: read_ai_level(read, level) for level in AI_LEVELS}
    return {s.id: {lv: vals[s.id] for lv, vals in levels.items() if s.id in vals}
            for s in AI_SLIDERS}


def changes(values: dict[str, float], baseline: dict[str, float]) -> dict[str, float]:
    """Only the sliders moved off `baseline`.

    Building from this instead of the whole set keeps the four difficulties
    apart: an untouched slider stays at each difficulty's own value.
    """
    return {k: v for k, v in values.items() if k in ALL_SLIDERS
            and not same_value(ALL_SLIDERS[k].kind, clamp(ALL_SLIDERS[k], v), baseline.get(k))}


# --------------------------------------------------------------------------
# presets
# --------------------------------------------------------------------------

# NBA 2K's names. The game's own menu calls the first four Rookie, Regular,
# Expert and NBA (`LEVEL_LABELS`).
PRESET_NAMES = ("Rookie", "Pro", "All-Star", "Superstar", "Hall of Fame")
DEFAULT_PRESET = "Pro"
PRESET_BLURBS = {
    "Rookie": "The game's shipped Rookie CPU.",
    "Pro": "The game's shipped Regular CPU.",
    "All-Star": "The game's shipped Expert CPU.",
    "Superstar": "The game's shipped NBA CPU, its hardest.",
    "Hall of Fame": "One step past the game's hardest, extrapolated from the Expert-to-NBA gap "
                    "and clamped to each slider's range.",
}
# What slider sets saved before the renaming call them.
OLD_PRESET_NAMES = {"Regular": "Pro", "Expert": "All-Star", "NBA": "Superstar",
                    "Beyond NBA": "Hall of Fame"}


def _fill(tiers: list[float | None]) -> list[float] | None:
    """Continue the known tiers outwards over the ones left at a code default."""
    known = [i for i, v in enumerate(tiers) if v is not None]
    if not known:
        return None
    out = list(tiers)
    for i in range(known[0] - 1, -1, -1):
        step = out[i + 2] - out[i + 1] if i + 2 < len(out) and out[i + 2] is not None else 0
        out[i] = out[i + 1] - step
    for i in range(known[0] + 1, len(out)):
        if out[i] is None:
            out[i] = out[i - 1]
    return out


def presets(read: Reader) -> dict[str, dict[str, float]]:
    """CPU slider sets for each tier. Global sliders are not part of a preset."""
    shipped = shipped_by_level(read)
    out: dict[str, dict[str, float]] = {name: {} for name in PRESET_NAMES}
    for spec in AI_SLIDERS:
        tiers = _fill([shipped[spec.id].get(level) for level in AI_LEVELS])
        if tiers is None:
            continue
        for name, value in zip(PRESET_NAMES, tiers + [2 * tiers[3] - tiers[2]]):
            out[name][spec.id] = clamp(spec, value)
    return out


def preset_values(read: Reader, name: str) -> dict[str, float]:
    if name not in PRESET_NAMES:
        raise PG2GameplayError(f"unknown preset {name}")
    return presets(read)[name]


# --------------------------------------------------------------------------
# building
# --------------------------------------------------------------------------

def write_values(read: Reader, asset: Asset, path: str, export: str,
                 wanted: dict[str, tuple[str, object]]) -> None:
    """Give an open asset `{id: (kind, value)}`, inserting what it inherits.

    kind is "float", "int", "bool" or "enum". Values equal to what the asset
    already has in game are not written, so nothing is stored needlessly.
    """
    index = asset.index_of(export)
    current = effective(read, path, export, list(wanted))
    vectors: dict[str, dict[str, float]] = {}
    for name, (kind, value) in wanted.items():
        have = current.get(name)
        if have == value if kind in ("enum", "bool") else same_value(kind, have, value):
            continue
        if kind == "int":
            value = int(round(value))
        if asset.put(index, name, value):
            continue
        head, _, part = name.partition(".")
        if part in ("X", "Y") and "[" not in head:
            vectors.setdefault(head, {})[part] = float(value)
        elif part or "[" in head or kind not in _INSERT_TYPES:
            raise PG2GameplayError(f"{path} does not store {name}, and it cannot be added")
        else:
            asset.put(index, name, value, insert=_INSERT_TYPES[kind])
    for head, parts in vectors.items():
        inherited = effective(read, path, export, (f"{head}.X", f"{head}.Y"))
        pair = [parts.get(p, inherited.get(f"{head}.{p}")) for p in ("X", "Y")]
        if None in pair:
            raise PG2GameplayError(f"{path} has no known {head} to change half of")
        asset.insert_vector2d(index, head, *pair)


def build_targets(read: Reader, targets: dict[tuple[str, str], dict[str, tuple[str, object]]]
                  ) -> dict[str, Pair]:
    """Write `{(asset, export): {id: (kind, value)}}`; only changed assets come back."""
    opened: dict[str, Asset] = {}
    for (path, export), wanted in targets.items():
        asset = opened.setdefault(path, Asset(read(path)))
        write_values(read, asset, path, export, wanted)
    built = {path: asset.build() for path, asset in opened.items()}
    return {path: pair for path, pair in built.items() if pair != read(path)}


def stack(read: Reader, *steps: Callable[[Reader], dict[str, Pair]]) -> dict[str, Pair]:
    """Run several builders over each other: sliders, rules, physics and the
    campaign share assets, so each has to start from the one before.

        stack(read, lambda r: build_assets(r, sliders),
                    lambda r: pg2config.build_rules(r, rules))
    """
    built: dict[str, Pair] = {}
    for step in steps:
        built.update(step(overlay(read, built)))
    return {path: pair for path, pair in built.items() if pair != read(path)}


def pak_files(built: dict[str, Pair]) -> dict[str, bytes]:
    """The shape `pg2pkg.write_pak` takes."""
    return {path + ext: data for path, pair in built.items()
            for ext, data in zip((".uasset", ".uexp"), pair)}


def build_assets(read: Reader, values: dict[str, float],
                 levels: Iterable[str] = AI_LEVELS,
                 season: bool = False) -> dict[str, Pair]:
    """Rebuild every asset a slider set touches: {content path: (uasset, uexp)}.

    The CPU values go into each difficulty in `levels`. Pass the result of
    `changes` to move only the sliders the user moved. `season` also rewrites
    the Season configs that set one of these values themselves. Assets that
    come out unchanged are left out.
    """
    unknown = sorted(set(values) - set(ALL_SLIDERS))
    if unknown:
        raise PG2GameplayError(f"not PG2 sliders: {', '.join(unknown)}")
    clean = {k: clamp(ALL_SLIDERS[k], v) for k, v in values.items()}
    built: dict[str, Pair] = {}

    def finish(path: str, asset: Asset) -> None:
        pair = asset.build()
        if pair != read(path):
            built[path] = pair

    ai = {k: (ALL_SLIDERS[k].kind, v) for k, v in clean.items()
          if ALL_SLIDERS[k].group == GROUP_AI}
    for level in levels if ai else ():
        if level not in AI_ASSETS:
            raise PG2GameplayError(f"unknown difficulty {level}")
        path = AI_ASSETS[level]
        asset = Asset(read(path))
        write_values(read, asset, path, "", ai)
        finish(path, asset)
        for path in SEASON_ASSETS[level] if season else ():
            asset = Asset(read(path))
            index = asset.index_of("")
            for name, (_, value) in ai.items():
                asset.put(index, name, value)     # only where it overrides the difficulty
            finish(path, asset)

    targets: dict[tuple[str, str], dict] = {}
    for group, target in GROUP_TARGETS.items():
        wanted = {k: (ALL_SLIDERS[k].kind, v) for k, v in clean.items()
                  if ALL_SLIDERS[k].group == group}
        if wanted:
            targets[target] = wanted
    built.update(build_targets(read, targets))
    return built


def is_slider_asset(path: str) -> bool:
    return (path in GLOBAL_ASSETS or path in AI_ASSETS.values()
            or any(path in assets for assets in SEASON_ASSETS.values()))


# --------------------------------------------------------------------------
# slider set files
# --------------------------------------------------------------------------

SET_FORMAT = "nbapg2-sliders"      # not PG1's: the two games share key names, not scales
SET_VERSION = 1


def save_set(path: str | Path, values: dict[str, float], name: str = "",
             preset: str = "", season: bool = False) -> Path:
    path = Path(path)
    data = {"format": SET_FORMAT, "version": SET_VERSION, "name": name or path.stem,
            "preset": preset, "season": bool(season),
            "values": {k: int(v) if ALL_SLIDERS[k].kind == "int" else round(float(v), 6)
                       for k, v in sorted(values.items()) if k in ALL_SLIDERS}}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def load_set(path: str | Path) -> tuple[dict[str, float], dict]:
    """(values, metadata). Unknown keys are reported in `skipped`, not refused."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PG2GameplayError(f"could not read {path.name}: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != SET_FORMAT \
            or not isinstance(data.get("values"), dict):
        raise PG2GameplayError(f"{path.name} is not a PG2 slider set")
    preset = str(data.get("preset") or "")
    values, skipped = {}, []
    for key, value in data["values"].items():
        try:
            values[key] = clamp(ALL_SLIDERS[key], value)
        except (KeyError, TypeError, ValueError):
            skipped.append(key)
    if not values:
        raise PG2GameplayError(f"{path.name} has no sliders this version understands")
    return values, {"name": str(data.get("name") or path.stem),
                    "preset": OLD_PRESET_NAMES.get(preset, preset),
                    "season": bool(data.get("season")), "skipped": skipped}
