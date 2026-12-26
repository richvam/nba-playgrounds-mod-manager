"""Gameplay sliders - the game's own tuning data, exposed as editable numbers.

NBA Playgrounds keeps its play-balance in cooked data assets rather than in
code, which is what makes a 2K-style slider screen possible at all:

* `Characters/AI/AIConfig_*.uasset` - 56 instances of the native `NBAIConfig`
  class, each a flat list of 114 tagged properties covering everything the CPU
  does: how often it blocks, steals, pushes and throws elbows, how close it
  defends, how long it holds the ball, and the probability it sinks each kind
  of shot. Three of them (`Easy`, `Normal`, `Hard`) back the difficulty buttons
  on the Customize Match screen; 52 more drive the tournament rounds, and one
  is the tutorial's.
* `Characters/Blueprints/NBCharacter.uasset` - block and rebound reach, and the
  movement component's jump, friction and acceleration.
* `Logic/Ball/Ball.uasset` - rim and wall bounce, and the dunk-fail rebound.
* `Logic/Basket/NBBasket_01.uasset` - the rebound area around the hoop.
* `NBDefaultContent.uasset` - the shot-meter perfect window and the whole
  Crazy Event economy.

The AI properties apply to the CPU only. Everything in the other four assets is
global: it changes the game for both sides.

Because a cooked package only serialises properties that differ from the native
class default, a given config can be *missing* a property - `AIConfig_Easy` has
no `PushProbabilities`, for instance. Writing one of those means appending a new
tagged property before the list's terminating `None`, which `upackage` handles
by rebuilding the package and repairing every offset. Only the fixed-width
scalar types need this; all three `Vector2D` zones are present in all 56 files.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from . import roster, upackage

# --------------------------------------------------------------------------
# where the numbers live
# --------------------------------------------------------------------------

AI_DIR = "NBAPlaygrounds/Content/Characters/AI/"
NBCHARACTER_ASSET = "NBAPlaygrounds/Content/Characters/Blueprints/NBCharacter.uasset"
BALL_ASSET = "NBAPlaygrounds/Content/Logic/Ball/Ball.uasset"
BASKET_ASSET = "NBAPlaygrounds/Content/Logic/Basket/NBBasket_01.uasset"
DEFAULT_CONTENT_ASSET = "NBAPlaygrounds/Content/NBDefaultContent.uasset"

# The three the Customize Match difficulty buttons select between.
DIFFICULTY_LEVELS = ("Easy", "Normal", "Hard")
DIFFICULTY_ASSETS = tuple(f"{AI_DIR}AIConfig_{name}.uasset" for name in DIFFICULTY_LEVELS)

# Left alone: retuning the tutorial's opponent only makes the tutorial confusing.
TUTORIAL_ASSET = f"{AI_DIR}AIConfig_Tutorial.uasset"

GROUP_AI = "ai"
GROUP_CHARACTER = "character"
GROUP_MOVEMENT = "movement"
GROUP_BALL = "ball"
GROUP_BASKET = "basket"
GROUP_CONTENT = "content"


@dataclass(frozen=True)
class Target:
    """One export inside one package."""
    asset: str
    export: str


GROUP_TARGETS: dict[str, Target] = {
    GROUP_CHARACTER: Target(NBCHARACTER_ASSET, "Default__NBCharacter_C"),
    GROUP_MOVEMENT: Target(NBCHARACTER_ASSET, "CharMoveComp"),
    GROUP_BALL: Target(BALL_ASSET, "Default__Ball_C"),
    GROUP_BASKET: Target(BASKET_ASSET, "Default__NBBasket_01_C"),
    GROUP_CONTENT: Target(DEFAULT_CONTENT_ASSET, "Default__NBDefaultContent_C"),
}

GLOBAL_ASSETS = tuple(dict.fromkeys(t.asset for t in GROUP_TARGETS.values()))


# --------------------------------------------------------------------------
# slider definitions
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SliderSpec:
    key: str                # property name in the asset
    label: str              # what the UI shows
    group: str
    kind: str               # "float" or "int"
    minimum: float
    maximum: float
    note: str = ""
    part: str = ""          # "X"/"Y" for one half of a Vector2D
    unit: str = ""
    array: str = ""         # a field of one element of an array of structs...
    element: int = -1       # ...this one

    @property
    def id(self) -> str:
        if self.array:
            return f"{self.array}[{self.element}].{self.key}"
        return f"{self.key}.{self.part}" if self.part else self.key

    @property
    def step(self) -> float:
        if self.kind == "int":
            return 1.0
        span = self.maximum - self.minimum
        return 0.01 if span <= 5 else (0.1 if span <= 50 else 1.0)


def _pct(key: str, label: str, note: str = "") -> SliderSpec:
    return SliderSpec(key, label, GROUP_AI, "float", 0, 100, note, unit="%")


def _dist(key: str, label: str, top: float = 3000, note: str = "") -> SliderSpec:
    return SliderSpec(key, label, GROUP_AI, "float", 0, top, note, unit="cm")


def _time(key: str, label: str, top: float = 30, note: str = "") -> SliderSpec:
    return SliderSpec(key, label, GROUP_AI, "float", 0, top, note, unit="s")


def _angle(key: str, label: str, note: str = "") -> SliderSpec:
    return SliderSpec(key, label, GROUP_AI, "float", 0, 360, note, unit="deg")


# The packs a profile is given on levelling up: four tiers of level ranges in
# NBDefaultContent's `CardsPacksConfigLevel` array. Every field is serialised in
# every tier, so these are edited in place and never added. The gold/silver
# switch is a bool, shown as a 0-1 int.
LEVEL_PACKS_ARRAY = "CardsPacksConfigLevel"
LEVEL_PACK_TIERS = ("Levels 1-10", "Levels 11-24", "Levels 25-49", "Level 50")


def _level_pack_sliders() -> tuple[SliderSpec, ...]:
    out: list[SliderSpec] = []
    for i, tier in enumerate(LEVEL_PACK_TIERS):
        def add(key, label, kind, top, note="", unit=""):
            out.append(SliderSpec(key, f"{tier}: {label}", GROUP_CONTENT, kind, 0, top,
                                  note, unit=unit, array=LEVEL_PACKS_ARRAY, element=i))
        add("NumPacksGiven", "packs per level-up", "int", 10)
        add("GivenPacksAreGold", "gold packs (1) or silver (0)", "int", 1)
        add("NumCommonsNotRepeated", "new commons guaranteed", "int", 5)
        add("NumEpicsNotRepeated", "new epics guaranteed", "int", 5)
        add("NumLegendariesNotRepeated", "new legendaries guaranteed", "int", 5)
        add("ProbabilityCommon", "chance of a common", "float", 100, unit="%")
        add("ProbabilityEpic", "chance of an epic", "float", 100, unit="%")
        add("ProbabilityLegendary", "chance of a legendary", "float", 100,
            "The three chances are per card; the shipped tiers add up to 100.", unit="%")
        add("AtLeast1Epic", "at least one epic", "float", 100, unit="%")
        add("AtLeast1Legendary", "at least one legendary", "float", 100, unit="%")
        add("AtLeast1IncrementEpic", "epic chance growth", "float", 100,
            "Added to the at-least-one chance after each pack without one.", unit="%")
        add("AtLeast1IncrementLegendary", "legendary chance growth", "float", 100,
            unit="%")
    return tuple(out)


@dataclass(frozen=True)
class Category:
    title: str
    blurb: str
    sliders: tuple[SliderSpec, ...]


CATEGORIES: tuple[Category, ...] = (

    Category(
        "CPU Shot Selection",
        "When the CPU decides to shoot, and from where.",
        (
            _pct("NearShootProbabilities", "Close shot frequency"),
            _pct("NearSprintShootProbabilities", "Close shot while sprinting"),
            _pct("ThreeShootProbabilities", "Three-point frequency"),
            _pct("StrategyThreeShootProbabilities", "Three-point frequency on a set play"),
            _pct("FarShootProbabilities", "Long-range heave frequency"),
            _pct("FeintShotProbability", "Pump fake frequency"),
            _dist("ShootCloserRivalDistance", "Ignore defender closer than", 1000,
                  "How near a defender has to be before the CPU thinks twice."),
            _angle("ShootCloserRivalAngle", "Defender arc considered"),
            _dist("MaxTripleShotDistance", "Longest three attempted", 2000),
            _time("MinFeintedShotWaitTime", "Pump fake hold - shortest", 5),
            _time("MaxFeintedShotWaitTime", "Pump fake hold - longest", 5),
            SliderSpec("MaxChainedFeintedShots", "Pump fakes in a row", GROUP_AI,
                       "int", 0, 10),
            _time("RemainingShotClockTimeToShot", "Shot clock panic point", 24,
                  "Seconds left on the clock before the CPU forces a shot."),
            SliderSpec("ForcedShootFactor", "Forced shot urgency", GROUP_AI,
                       "float", 0, 500,
                       "Multiplier applied once the clock reaches the panic point."),
        ),
    ),

    Category(
        "CPU Shot Success",
        "How often a CPU attempt actually goes in. These are the closest thing "
        "the game has to a 'made shot' slider.",
        (
            _pct("NearShotScoreProbability", "Close shot make %"),
            _pct("TripleShotScoreProbability", "Three-point make %"),
            _pct("FarShotScoreProbability", "Long-range heave make %"),
            _pct("PerfectShotScoreProbability", "Perfect-release make %"),
            _pct("DunkScoreProbability", "Dunk make %"),
            _pct("AlleyOopScoreProbability", "Alley-oop finish %"),
            _pct("AlleyOopPassOkProbability", "Alley-oop pass accuracy"),
        ),
    ),

    Category(
        "CPU On Fire",
        "What the CPU reaches for once it is on fire.",
        (
            _pct("OnFireDunkProbability", "Dunk frequency on fire"),
            _pct("OnFireTripleProbability", "Three-point frequency on fire"),
            _pct("OnFireAlleyOopProbability", "Alley-oop frequency on fire"),
        ),
    ),

    Category(
        "CPU Passing & Dribbling",
        "Ball movement on the CPU side.",
        (
            _pct("ForcedPassProbabilities", "Forced pass frequency"),
            _pct("QuickPassProbabilities", "Quick pass frequency"),
            _pct("NormalPassProbabilities", "Normal pass frequency"),
            _pct("RandomPassProbabilities", "Random pass frequency"),
            _time("MinPassWaitTime", "Hold before passing - shortest", 20),
            _time("MaxPassWaitTime", "Hold before passing - longest", 20),
            _dist("MinimumPassDistance", "Shortest pass attempted", 1000),
            _dist("PassAdvancedDistance", "Lead-pass distance", 1000),
            _dist("PassRivalsRadius", "Defender radius that blocks a pass lane", 500),
            _dist("PassStressRadius", "Pressure radius that forces a pass", 1000),
            _pct("DribbleProbabilities", "Dribble move frequency"),
            _dist("DribbleMaxDistance", "Dribble move range", 1000),
            _angle("DribbleMaxAngle", "Dribble move arc"),
            SliderSpec("MinStaminaToAttackSprint", "Stamina needed to sprint on offense",
                       GROUP_AI, "float", 0, 100, unit="%"),
            _dist("MinDistanceForClearPath", "Clear-path lane width", 1000),
        ),
    ),

    Category(
        "CPU Blocks & Steals",
        "The two defensive actions with the biggest effect on scoring.",
        (
            _pct("BlockProbabilities", "Block attempt frequency"),
            _pct("StealProbabilities", "Steal attempt frequency"),
            _pct("StealOnFireProbabilities", "Steal frequency when you are on fire"),
            _pct("StealFirstScoreProbabilities", "Steal frequency before the first score"),
            _dist("StealMaxDistance", "Steal reach", 600),
            _time("MinStealPrepareTime", "Steal wind-up - shortest", 3),
            _time("MaxStealPrepareTime", "Steal wind-up - longest", 3),
            _time("MinStealWaitTime", "Cooldown between steals - shortest", 30),
            _time("MaxStealWaitTime", "Cooldown between steals - longest", 30),
        ),
    ),

    Category(
        "CPU Physicality",
        "Pushes and elbows - how rough the CPU plays.",
        (
            _pct("PushProbabilities", "Push frequency"),
            _pct("PushOnFireProbabilities", "Push frequency when you are on fire"),
            _pct("PushFirstScoreProbabilities", "Push frequency before the first score"),
            _dist("PushMaxDistance", "Push reach", 600),
            _time("MinPushPrepareTime", "Push wind-up - shortest", 3),
            _time("MaxPushPrepareTime", "Push wind-up - longest", 3),
            _time("MinPushWaitTime", "Cooldown between pushes - shortest", 30),
            _time("MaxPushWaitTime", "Cooldown between pushes - longest", 30),
            _pct("ThrowElbowsProbabilities", "Elbow frequency"),
            _dist("ThrowElbowsMaxDistance", "Elbow reach", 400),
            _angle("ThrowElbowsMaxAngle", "Elbow arc"),
            _time("MinThrowElbowsWaitTime", "Cooldown between elbows - shortest", 10),
            _time("MaxThrowElbowsWaitTime", "Cooldown between elbows - longest", 10),
            _pct("AvoidFeintedShotProbability", "Resists your pump fake"),
        ),
    ),

    Category(
        "CPU Rebounding",
        "Who comes down with the miss.",
        (
            _pct("DefenseReboundProbabilities", "Defensive rebound %"),
            _dist("DefenseReboundMaxDistance", "Defensive rebound range", 1500),
            _pct("AttackReboundProbabilities", "Offensive rebound %"),
            _dist("AttackReboundMaxDistance", "Offensive rebound range", 1500),
        ),
    ),

    Category(
        "CPU Defensive Positioning",
        "How tightly the CPU marks, at each of its three pressure levels. "
        "The 'carrier' rows apply to whoever is holding the ball.",
        (
            _dist("ProximityDistance", "Proximity threshold", 1500),
            _dist("FollowSwitchFarDistance", "Switch to loose marking at", 1500),
            _dist("FollowSwitchNearDistance", "Switch to tight marking at", 1500),
            _dist("FollowFarDistance", "Loose marking distance", 1500),
            _angle("FollowFarAngleMargin", "Loose marking angle margin"),
            _dist("FollowNormalDistance", "Normal marking distance", 1500),
            _angle("FollowNormalAngleMargin", "Normal marking angle margin"),
            _dist("FollowNearDistance", "Tight marking distance", 1500),
            _angle("FollowNearAngleMargin", "Tight marking angle margin"),
            _dist("FollowNormalFarDistance", "Loose-to-normal handover", 3000),
            _dist("FollowNearNormalDistance", "Normal-to-tight handover", 3000),
            _dist("FollowKeepDistanceThreshold", "Distance-keeping deadzone", 500),
            _time("FollowCheckFrequency", "Marking re-check interval", 2,
                  "Lower reacts faster."),
            _dist("FollowFarDistanceWithBall", "Loose marking on the carrier", 1500),
            _angle("FollowFarAngleMarginWithBall", "Loose carrier angle margin"),
            _dist("FollowNormalDistanceWithBall", "Normal marking on the carrier", 1500),
            _angle("FollowNormalAngleMarginWithBall", "Normal carrier angle margin"),
            _dist("FollowNearDistanceWithBall", "Tight marking on the carrier", 1500),
            _angle("FollowNearAngleMarginWithBall", "Tight carrier angle margin"),
            _dist("FollowNormalFarDistanceWithBall", "Loose-to-normal handover (carrier)", 3000),
            _dist("FollowNearNormalDistanceWithBall", "Normal-to-tight handover (carrier)", 3000),
            _time("FollowFarMinAttackTime", "Loose mark - min time before attacking", 20),
            _time("FollowFarMaxAttackTime", "Loose mark - max time before attacking", 20),
            _time("FollowNormalMinAttackTime", "Normal mark - min time before attacking", 20),
            _time("FollowNormalMaxAttackTime", "Normal mark - max time before attacking", 20),
            _time("FollowNearMinAttackTime", "Tight mark - min time before attacking", 20),
            _time("FollowNearMaxAttackTime", "Tight mark - max time before attacking", 20),
            SliderSpec("MinStaminaToDefenseSprint", "Stamina needed to sprint on defense",
                       GROUP_AI, "float", 0, 100, unit="%"),
            _dist("MinDistanceToDefenseSprint", "Gap before sprinting back", 1500),
            SliderSpec("MinSprintDistanceToDefenseSprint", "Sprint-back margin",
                       GROUP_AI, "float", -1000, 1000,
                       "Negative lets the CPU sprint while already ahead of you.",
                       unit="cm"),
        ),
    ),

    Category(
        "CPU Tempo & Strategy",
        "How quickly the CPU re-thinks, and what it does about the scoreline.",
        (
            _time("CheckMainChangesFrequency", "Overall re-think interval", 2),
            _time("CheckAttackChangesFrequency", "Offensive re-think interval", 2),
            _time("CheckDefenseChangesFrequency", "Defensive re-think interval", 2),
            _time("CheckShootFrequency", "Shot-decision interval", 5,
                  "Lower means the CPU evaluates a shot more often."),
            _pct("FreeStrategyProbabilities", "Free-play frequency"),
            _pct("AlleyHoopStrategyProbabilities", "Alley-oop set play frequency"),
            _pct("ThreeLineStrategyProbabilities", "Three-line set play frequency"),
            _pct("ForcedThreeLineStrategyProbabilities", "Forced three-line frequency"),
            SliderSpec("ThreeShootMinDifference", "Points behind before hunting threes",
                       GROUP_AI, "float", 0, 50, unit="pts"),
            SliderSpec("LooseWinPointsDifference", "Lead that counts as winning",
                       GROUP_AI, "int", 0, 50, unit="pts"),
            SliderSpec("LooseLosePointsDifference", "Deficit that counts as losing",
                       GROUP_AI, "int", 0, 50, unit="pts"),
            _time("LookForShotTimeLooseWin", "Patience while winning", 24),
            _time("LookForShotTimeNormal", "Patience while level", 24),
            _time("LookForShotTimeLooseLose", "Patience while losing", 24),
            SliderSpec("LooseWinPressureZone", "Pressure zone while winning - X",
                       GROUP_AI, "float", -2000, 2000, part="X", unit="cm"),
            SliderSpec("LooseWinPressureZone", "Pressure zone while winning - Y",
                       GROUP_AI, "float", -2000, 2000, part="Y", unit="cm"),
            SliderSpec("EqualResultPressureZone", "Pressure zone while level - X",
                       GROUP_AI, "float", -2000, 2000, part="X", unit="cm"),
            SliderSpec("EqualResultPressureZone", "Pressure zone while level - Y",
                       GROUP_AI, "float", -2000, 2000, part="Y", unit="cm"),
            SliderSpec("LooseLosePressureZone", "Pressure zone while losing - X",
                       GROUP_AI, "float", -2000, 2000, part="X", unit="cm"),
            SliderSpec("LooseLosePressureZone", "Pressure zone while losing - Y",
                       GROUP_AI, "float", -2000, 2000, part="Y", unit="cm"),
        ),
    ),

    Category(
        "Movement & Stamina",
        "Applies to every player on the court, yours included.",
        (
            SliderSpec("MaxWalkSpeed", "Base movement speed", GROUP_MOVEMENT,
                       "float", 0, 2000,
                       "A ceiling on top of each player's own speed rating.",
                       unit="cm/s"),
            SliderSpec("MaxAcceleration", "Acceleration", GROUP_MOVEMENT,
                       "float", 0, 10000, unit="cm/s2"),
            SliderSpec("GroundFriction", "Ground friction", GROUP_MOVEMENT,
                       "float", 0, 50, "Higher stops and turns more sharply."),
            SliderSpec("JumpZVelocity", "Jump power", GROUP_MOVEMENT,
                       "float", 0, 3000,
                       "No visible effect in game, even at 3000: jumps follow "
                       "their animation.", unit="cm/s"),
            SliderSpec("BrakingDecelerationFalling", "Air braking", GROUP_MOVEMENT,
                       "float", 0, 5000),
            SliderSpec("AirControl", "Air control", GROUP_MOVEMENT, "float", 0, 1,
                       "Shipped at 0 - jumps are on rails."),
            SliderSpec("GravityScale", "Gravity scale", GROUP_MOVEMENT, "float", 0, 3,
                       "Shipped at 0; the game drives jumps by animation. Raising "
                       "this changes how every jump lands."),
        ),
    ),

    Category(
        "Blocks & Rebounds - Reach",
        "The hitboxes behind a block or a rebound, for both sides.",
        (
            SliderSpec("BlockerAngle", "Block arc", GROUP_CHARACTER, "float", 0, 360,
                       unit="deg"),
            SliderSpec("BlockAttachBallDistance", "Block reach", GROUP_CHARACTER,
                       "float", 0, 400, unit="cm"),
            SliderSpec("BlockAttachBallOffset", "Block reach offset", GROUP_CHARACTER,
                       "float", 0, 200, unit="cm"),
            SliderSpec("MaxBlockTrajectoryDistance", "Block prediction range",
                       GROUP_CHARACTER, "float", 0, 3000, unit="cm"),
            SliderSpec("DunkBlockAttachBallDistance", "Dunk block reach",
                       GROUP_CHARACTER, "float", 0, 400, unit="cm"),
            SliderSpec("MaxDunkBlockDistance", "Dunk block range", GROUP_CHARACTER,
                       "float", 0, 1500, unit="cm"),
            SliderSpec("DunkBlockMinHeight", "Dunk block minimum height",
                       GROUP_CHARACTER, "float", 0, 800, unit="cm"),
            SliderSpec("FingerRollBlockAttachBallDistance", "Finger-roll block reach",
                       GROUP_CHARACTER, "float", 0, 400, unit="cm"),
            SliderSpec("FingerRollBlockAttachBallOffset", "Finger-roll block offset",
                       GROUP_CHARACTER, "float", 0, 200, unit="cm"),
            SliderSpec("FingerRollBlockMinHeight", "Finger-roll block minimum height",
                       GROUP_CHARACTER, "float", 0, 800, unit="cm"),
            SliderSpec("ReboundAttachBallDistance", "Rebound reach", GROUP_CHARACTER,
                       "float", 0, 500, unit="cm"),
            SliderSpec("MaxReboundOverTheCharacterDistance", "Rebound reach overhead",
                       GROUP_CHARACTER, "float", 0, 500, unit="cm"),
            SliderSpec("ShouldReboundAlleyOopMaxPredictedBallHeight",
                       "Alley-oop rebound height limit", GROUP_CHARACTER,
                       "float", 0, 2000, unit="cm"),
            SliderSpec("ReboundAreaRadius", "Rebound area around the hoop",
                       GROUP_BASKET, "float", 0, 1500, unit="cm"),
        ),
    ),

    Category(
        "Ball Physics",
        "How the ball behaves off the rim, the wall and a missed dunk.",
        (
            SliderSpec("HoopRestitutionMinScale", "Rim bounce - softest", GROUP_BALL,
                       "float", 0, 3,
                       "Seen in game with both rim sliders: at 0 a miss drops by "
                       "the rim, at 3 it flies over the backboard."),
            SliderSpec("HoopRestitutionMaxScale", "Rim bounce - hardest", GROUP_BALL,
                       "float", 0, 3),
            SliderSpec("WallRestitution", "Wall bounce", GROUP_BALL, "float", 0, 2),
            SliderSpec("TimeAfterReboundToAllowGrabBall", "Grab lockout after a rebound",
                       GROUP_BALL, "float", 0, 3, unit="s"),
            SliderSpec("MinDunkFailReboundForce", "Missed dunk kick-out - weakest",
                       GROUP_BALL, "float", 0, 2000),
            SliderSpec("MaxDunkFailReboundForce", "Missed dunk kick-out - strongest",
                       GROUP_BALL, "float", 0, 2000),
            SliderSpec("AfterDunkMinParabolaTime", "Post-dunk arc - shortest",
                       GROUP_BALL, "float", 0, 3, unit="s"),
            SliderSpec("AfterDunkMaxParabolaTime", "Post-dunk arc - longest",
                       GROUP_BALL, "float", 0, 3, unit="s"),
        ),
    ),

    Category(
        "Shot Meter & Scoring Rules",
        "Global rules, applied to both sides.",
        (
            SliderSpec("PerfectShotThreshold", "Perfect release window",
                       GROUP_CONTENT, "float", 0.001, 0.25,
                       "The width of the green zone on the shot meter. Shipped at "
                       "0.01 - widening it is the single most forgiving change here."),
            SliderSpec("ShortCharacterMaxHeightFeet", "Short player cutoff - feet",
                       GROUP_CONTENT, "int", 4, 8,
                       "Below this height a player uses the short animation set."),
            SliderSpec("ShortCharacterMaxHeightInches", "Short player cutoff - inches",
                       GROUP_CONTENT, "int", 0, 11),
            SliderSpec("AlleyOopOnFireComboMultiplier", "On-fire alley-oop multiplier",
                       GROUP_CONTENT, "int", 1, 10, unit="x"),
        ),
    ),

    Category(
        "Crazy Events",
        "The event economy: what fills the meter, and what each event is worth.",
        (
            SliderSpec("CrazyEventNecessaryPoints", "Points needed to trigger an event",
                       GROUP_CONTENT, "int", 1, 100),
            SliderSpec("IncrementPointsDifference", "Catch-up bonus threshold",
                       GROUP_CONTENT, "int", 0, 50, unit="pts"),
            SliderSpec("CrazyEvent1PointValue", "Meter value - one pointer",
                       GROUP_CONTENT, "int", 0, 50),
            SliderSpec("CrazyEventDunkValue", "Meter value - dunk",
                       GROUP_CONTENT, "int", 0, 50),
            SliderSpec("CrazyEventAlleyOopValue", "Meter value - alley-oop",
                       GROUP_CONTENT, "int", 0, 50),
            SliderSpec("BlockCrazyEventValue", "Meter value - block",
                       GROUP_CONTENT, "int", -50, 50),
            SliderSpec("StealCrazyEventValue", "Meter value - steal",
                       GROUP_CONTENT, "int", -50, 50),
            SliderSpec("PushCrazyEventValue", "Meter value - being pushed",
                       GROUP_CONTENT, "int", -50, 50),
            SliderSpec("CrazyEventIconsRollingTime", "Event roulette time",
                       GROUP_CONTENT, "float", 0, 15, unit="s"),
            SliderSpec("FireEventWeight", "Draw weight - on fire",
                       GROUP_CONTENT, "float", 0, 30),
            SliderSpec("DunkEventWeight", "Draw weight - dunk fest",
                       GROUP_CONTENT, "float", 0, 30),
            SliderSpec("TimeEventWeight", "Draw weight - time",
                       GROUP_CONTENT, "float", 0, 30),
            SliderSpec("SpeedEventWeight", "Draw weight - speed",
                       GROUP_CONTENT, "float", 0, 30),
            SliderSpec("FireEventWeightInc", "Weight drift - on fire",
                       GROUP_CONTENT, "float", -10, 10),
            SliderSpec("DunkEventWeightInc", "Weight drift - dunk fest",
                       GROUP_CONTENT, "float", -10, 10),
            SliderSpec("TripleEventWeightInc", "Weight drift - triples",
                       GROUP_CONTENT, "float", -10, 10),
            SliderSpec("StarsEventWeightInc", "Weight drift - stars",
                       GROUP_CONTENT, "float", -10, 10),
            SliderSpec("TimeEventWeightInc", "Weight drift - time",
                       GROUP_CONTENT, "float", -10, 10),
            SliderSpec("SpeedEventWeightInc", "Weight drift - speed",
                       GROUP_CONTENT, "float", -10, 10),
            SliderSpec("DunkEventDuration", "Dunk fest duration",
                       GROUP_CONTENT, "float", 0, 120, unit="s"),
            SliderSpec("DunkEventMultiplier", "Dunk fest multiplier",
                       GROUP_CONTENT, "int", 1, 10, unit="x"),
            SliderSpec("TripleEventDuration", "Triple event duration",
                       GROUP_CONTENT, "float", 0, 120, unit="s"),
            SliderSpec("TripleEventMultiplier", "Triple event multiplier",
                       GROUP_CONTENT, "int", 1, 10, unit="x"),
            SliderSpec("StarsEventDuration", "Stars event duration",
                       GROUP_CONTENT, "float", 0, 120, unit="s"),
            SliderSpec("StarRadius", "Star pickup radius",
                       GROUP_CONTENT, "float", 0, 600, unit="cm"),
            SliderSpec("MinDistanceBetweenStars", "Star spacing",
                       GROUP_CONTENT, "float", 0, 1500, unit="cm"),
            SliderSpec("CrazyTimeEventDuration", "Time event duration",
                       GROUP_CONTENT, "float", 0, 120, unit="s"),
            SliderSpec("CrazyTimeMultiplier", "Time event multiplier",
                       GROUP_CONTENT, "float", 0, 10, unit="x"),
            SliderSpec("CrazySpeedEventDuration", "Speed event duration",
                       GROUP_CONTENT, "float", 0, 120, unit="s"),
        ),
    ),

    Category(
        "Progression - Your Level",
        "Experience your profile earns. Your level unlocks card packs.",
        (
            SliderSpec("ExperienceWinOffline", "Win - Exhibition",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceLoseOffline", "Loss - Exhibition",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceWinTournament", "Win - tournament match",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceLoseTournament", "Loss - tournament match",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceEndRound", "Tournament round finished",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceEndTournament", "Tournament finished",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceWinOnline", "Win - online",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceLoseOnline", "Loss - online",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceWin3PointsOnline", "Win - online 3-point contest",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceLose3PointsOnline", "Loss - online 3-point contest",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceWinOfflineAfterLevel25", "Win - Exhibition, after level 25",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceLoseOfflineAfterLevel25", "Loss - Exhibition, after level 25",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceEndRoundAfterLevel25", "Round finished, after level 25",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("ExperienceEndTournamentAfterLevel25", "Tournament finished, after level 25",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
        ),
    ),

    Category(
        "Progression - Player Cards",
        "Experience each player you use earns, and the ranks it buys. A "
        "duplicate card from a pack is turned into experience for that player.",
        (
            SliderSpec("CharacterExperienceWinOffline", "Win - Exhibition",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceLoseOffline", "Loss - Exhibition",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceWinTournament", "Win - tournament match",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceLoseTournament", "Loss - tournament match",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceWinOnline", "Win - online",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceLoseOnline", "Loss - online",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceWin3PointsOnline", "Win - online 3-point contest",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceLose3PointsOnline", "Loss - online 3-point contest",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("RepeatedCommonExp", "Duplicate card - common",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("RepeatedEpicExp", "Duplicate card - epic",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("RepeatedLegendaryExp", "Duplicate card - legendary",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("RepeatedVIPExp", "Duplicate card - VIP",
                       GROUP_CONTENT, "int", 0, 5000, '', unit="XP"),
            SliderSpec("CharacterExperienceForLevel2", "XP for silver rank",
                       GROUP_CONTENT, "int", 1, 20000,
                       "Shipped 600. Lowering it promotes players already past the "
                       "new value the next time they play.", unit="XP"),
            SliderSpec("CharacterExperienceForLevel3", "XP for gold rank",
                       GROUP_CONTENT, "int", 1, 50000,
                       "Shipped 1600. Keep it above the silver value.", unit="XP"),
        ),
    ),

    Category(
        "Card Packs",
        "Store prices and pack contents. The PC game has no coin store in its "
        "menus, so the prices may only matter on consoles.",
        (
            SliderSpec("SilverCardsPackPrice", "Silver pack price",
                       GROUP_CONTENT, "int", 0, 100000, unit="coins"),
            SliderSpec("GoldCardsPackPrice", "Gold pack price",
                       GROUP_CONTENT, "int", 0, 100000, unit="coins"),
            SliderSpec("NumberOfPacks", "Packs per reward",
                       GROUP_CONTENT, "int", 1, 10,
                       "Shipped 3. Not the tournament reward (Campaign tab sets that). "
                       "Probably a new save's starter packs; not checked."),
            SliderSpec("NumberOfCommons", "Commons in the pool",
                       GROUP_CONTENT, "int", 0, 50,
                       "Shipped 13. 13 commons + 2 epics fill 3 packs of 5, so probably "
                       "a new save's starter packs; not checked."),
            SliderSpec("NumberOfEpics", "Epics in the pool",
                       GROUP_CONTENT, "int", 0, 20,
                       "Shipped 2. See Commons above; not checked."),
        ),
    ),

    Category(
        "Card Packs - Level-up Rewards",
        "The pack your profile is given each time it levels up, in four tiers by "
        "level. Most of your cards come from these.",
        _level_pack_sliders(),
    ),
)

ALL_SLIDERS: dict[str, SliderSpec] = {
    spec.id: spec for cat in CATEGORIES for spec in cat.sliders
}

AI_SLIDERS: tuple[SliderSpec, ...] = tuple(
    s for s in ALL_SLIDERS.values() if s.group == GROUP_AI)

# The one AI property this module deliberately never writes: it names which
# config the file is, not how the CPU plays.
RESERVED_AI_KEYS = frozenset({"Level"})


def clamp(spec: SliderSpec, value: float) -> float:
    value = max(spec.minimum, min(spec.maximum, float(value)))
    if spec.kind == "int":
        return float(int(round(value)))
    return roster.as_float32(value)


def same_value(spec: SliderSpec, a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is b
    if spec.kind == "int":
        return int(round(a)) == int(round(b))
    return roster.as_float32(a) == roster.as_float32(b)


# --------------------------------------------------------------------------
# reading and writing a property
# --------------------------------------------------------------------------

# Every scalar this module writes is four bytes wide, which is what makes
# appending a missing one safe to do generically.
_SCALAR_TYPES = {"FloatProperty": "<f", "IntProperty": "<i", "UInt32Property": "<I"}

# A bool keeps its value in the tag: name, type, size, array index, then the byte.
BOOL_AT = 24
# Between an array of structs' element count and its first element, UE 4.14
# writes one inner StructProperty tag: name, type, size, index, struct name,
# guid and has-guid byte.
INNER_TAG_SIZE = 8 + 8 + 4 + 4 + 8 + 16 + 1

# The type to use when a property has to be added because the cooked asset left
# it at the native class default. Taken from the assets that do serialise it.
_ADD_AS = {
    "MaxChainedFeintedShots": "UInt32Property",
    "LooseWinPointsDifference": "IntProperty",
    "LooseLosePointsDifference": "IntProperty",
}


class SliderError(ValueError):
    pass


def _export_index(package: upackage.Package, export_name: str) -> int:
    for i, export in enumerate(package.exports):
        if package.name_text(export.object_name[0]) == export_name:
            return i
    raise SliderError(f"no export named {export_name}")


def _read_prop(blob: bytes, prop: roster.Property, spec: SliderSpec) -> float | None:
    if prop.type == "BoolProperty":
        return float(blob[prop.tag_at + BOOL_AT]) if spec.kind == "int" else None
    if spec.part:
        if prop.type != "StructProperty" or prop.size < 8:
            return None
        offset = prop.value_at + (0 if spec.part == "X" else 4)
        return struct.unpack_from("<f", blob, offset)[0]
    fmt = _SCALAR_TYPES.get(prop.type)
    if fmt is None or prop.size != 4:
        return None
    return float(struct.unpack_from(fmt, blob, prop.value_at)[0])


def _write_prop(blob: bytearray, prop: roster.Property, spec: SliderSpec,
                value: float) -> None:
    if prop.type == "BoolProperty":
        blob[prop.tag_at + BOOL_AT] = 1 if value >= 0.5 else 0
        return
    if spec.part:
        struct.pack_into("<f", blob, prop.value_at + (0 if spec.part == "X" else 4),
                         value)
        return
    fmt = _SCALAR_TYPES[prop.type]
    if fmt == "<f":
        struct.pack_into(fmt, blob, prop.value_at, value)
    else:
        packed = int(round(value))
        struct.pack_into(fmt, blob, prop.value_at,
                         max(0, packed) if fmt == "<I" else packed)


def _new_tag(package: upackage.Package, spec: SliderSpec, value: float) -> bytes:
    """A complete tagged property for a four-byte scalar, ready to splice in."""
    type_name = _ADD_AS.get(spec.key,
                            "IntProperty" if spec.kind == "int" else "FloatProperty")
    fmt = _SCALAR_TYPES[type_name]
    name_index, name_number = package.fname(spec.key)
    type_index, type_number = package.fname(type_name)
    payload = struct.pack(fmt, value if fmt == "<f" else int(round(value)))
    return (struct.pack("<iiiii", name_index, name_number,
                        type_index, type_number, 4)
            + struct.pack("<iB", 0, 0)          # array index, no property guid
            + payload)


def _array_elements(blob: bytes, names: list[str], props: list[roster.Property],
                    array: str) -> list[dict[str, roster.Property]]:
    """The fields of each element of a top-level array of structs, by name."""
    prop = next((p for p in props if p.name == array), None)
    if prop is None or prop.type != "ArrayProperty" or prop.extra != "StructProperty":
        return []
    count = struct.unpack_from("<i", blob, prop.value_at)[0]
    if not 0 <= count <= 4096:
        raise SliderError(f"implausible {array} length {count}")
    out, offset = [], prop.value_at + 4 + INNER_TAG_SIZE
    for _ in range(count):
        element = roster.walk_properties(blob, names, offset)
        if not element:
            raise SliderError(f"an {array} entry could not be read")
        out.append({p.name: p for p in element})
        offset = element[-1].value_at + element[-1].size + 8     # + the "None"
    if offset != prop.value_at + prop.size:
        raise SliderError(f"{array} did not decode to its stored length")
    return out


def _lookup(blob: bytes, names: list[str], props: list[roster.Property]):
    """A function from a spec to the property it edits, or None."""
    by_name = {p.name: p for p in props if p.array_index == 0}
    arrays: dict[str, list] = {}

    def find(spec: SliderSpec) -> roster.Property | None:
        if not spec.array:
            return by_name.get(spec.key)
        if spec.array not in arrays:
            arrays[spec.array] = _array_elements(blob, names, props, spec.array)
        elements = arrays[spec.array]
        if not 0 <= spec.element < len(elements):
            return None
        return elements[spec.element].get(spec.key)
    return find


def read_export(package: upackage.Package, index: int,
                specs: Iterable[SliderSpec]) -> dict[str, float]:
    """Every slider value this export actually carries."""
    names = package.name_list()
    blob = package.export_blobs[index]
    props = roster.walk_properties(blob, names, 0)
    if props is None:
        raise SliderError("could not read the property list")
    find = _lookup(blob, names, props)
    out: dict[str, float] = {}
    for spec in specs:
        prop = find(spec)
        if prop is None:
            continue
        value = _read_prop(blob, prop, spec)
        if value is not None:
            out[spec.id] = value
    return out


def patch_export(package: upackage.Package, index: int,
                 values: dict[str, float], specs: Iterable[SliderSpec]) -> bool:
    """Write `values` into one export, appending any property it is missing.

    Returns True if anything changed. A property the cooked asset left out sits
    at the native class default, which is not recorded anywhere in the file, so
    the only way to set it is to add the tag.
    """
    names = package.name_list()
    blob = bytearray(package.export_blobs[index])
    props = roster.walk_properties(bytes(blob), names, 0)
    if props is None:
        raise SliderError("could not read the property list")
    find = _lookup(bytes(blob), names, props)

    changed = False
    additions: list[tuple[SliderSpec, float]] = []
    for spec in specs:
        if spec.id not in values or spec.key in RESERVED_AI_KEYS:
            continue
        wanted = clamp(spec, values[spec.id])
        prop = find(spec)
        if prop is None:
            # A Vector2D ships in every config that has one, so a missing
            # struct means this asset simply does not use it - leave it be.
            # Array fields are edited in place only: every shipped element
            # carries all of them, and adding one would resize the array.
            if not spec.part and not spec.array:
                additions.append((spec, wanted))
                changed = True
            continue
        current = _read_prop(bytes(blob), prop, spec)
        if current is None or same_value(spec, current, wanted):
            continue
        _write_prop(blob, prop, spec, wanted)
        changed = True

    if additions:
        end = props[-1].value_at + props[-1].size if props else 0
        blob[end:end] = b"".join(_new_tag(package, spec, value)
                                 for spec, value in additions)

    if changed:
        package.set_export_blob(index, bytes(blob))
    return changed


# --------------------------------------------------------------------------
# whole-game reads
# --------------------------------------------------------------------------

Reader = Callable[[str], bytes]


def ai_config_assets(names: Iterable[str]) -> list[str]:
    """Every shipped AI config, difficulty and tournament alike."""
    prefix = f"{AI_DIR}AIConfig_"
    return sorted(n for n in names
                  if n.startswith(prefix) and n.endswith(".uasset"))


def tournament_assets(names: Iterable[str]) -> list[str]:
    """The tournament round configs - everything but the three difficulties."""
    skip = set(DIFFICULTY_ASSETS) | {TUTORIAL_ASSET}
    return [a for a in ai_config_assets(names) if a not in skip]


def read_ai_level(read_asset: Reader, level: str) -> dict[str, float]:
    """The CPU numbers for Easy, Normal or Hard."""
    if level not in DIFFICULTY_LEVELS:
        raise SliderError(f"unknown difficulty {level}")
    package = upackage.read_package(read_asset(f"{AI_DIR}AIConfig_{level}.uasset"))
    return read_export(package, 0, AI_SLIDERS)


def read_globals(read_asset: Reader) -> dict[str, float]:
    """The numbers from the four non-AI gameplay assets."""
    out: dict[str, float] = {}
    cache: dict[str, upackage.Package] = {}
    for group, target in GROUP_TARGETS.items():
        specs = [s for s in ALL_SLIDERS.values() if s.group == group]
        if not specs:
            continue
        package = cache.get(target.asset)
        if package is None:
            package = cache[target.asset] = upackage.read_package(read_asset(target.asset))
        out.update(read_export(package, _export_index(package, target.export), specs))
    return out


def read_current(read_asset: Reader, level: str = "Normal") -> dict[str, float]:
    """Everything, as the given files currently stand.

    Pass a reader that resolves mods to see the applied set; pass one that only
    reads the shipped paks to see stock.
    """
    values = read_ai_level(read_asset, level)
    values.update(read_globals(read_asset))
    return values


# --------------------------------------------------------------------------
# difficulty presets
# --------------------------------------------------------------------------
#
# The game ships three CPU tunings and 2K ships five tiers, so the middle three
# are the game's own data and the outer two are extrapolated one step further
# along the same line. Nothing is invented: every preset is derived from
# AIConfig_Easy, AIConfig_Normal and AIConfig_Hard.

PRESET_NAMES = ("Rookie", "Pro", "All-Star", "Superstar", "Hall of Fame")
DEFAULT_PRESET = "All-Star"

_PRESET_BLURBS = {
    "Rookie": "The game's shipped Easy CPU.",
    "Pro": "Halfway between the shipped Easy and Normal CPU.",
    "All-Star": "The game's shipped Normal CPU - the stock default.",
    "Superstar": "The game's shipped Hard CPU.",
    "Hall of Fame": "One step past Hard, extrapolated from the Normal-to-Hard gap "
                    "and clamped to each slider's range.",
}


def preset_blurb(name: str) -> str:
    return _PRESET_BLURBS.get(name, "")


def _fill_anchors(easy: float | None, normal: float | None, hard: float | None):
    """Infer whichever of the three a config left unserialised."""
    known = [v for v in (easy, normal, hard) if v is not None]
    if not known:
        return None, None, None
    if easy is None:
        easy = (normal - (hard - normal)) if (normal is not None and hard is not None) \
            else known[0]
    if hard is None:
        hard = (normal + (normal - easy)) if normal is not None else known[-1]
    if normal is None:
        normal = (easy + hard) / 2
    return easy, normal, hard


def presets(read_asset: Reader) -> dict[str, dict[str, float]]:
    """The five difficulty tiers, derived from the game's own three."""
    anchors = {level: read_ai_level(read_asset, level) for level in DIFFICULTY_LEVELS}
    shipped_globals = read_globals(read_asset)

    out = {name: dict(shipped_globals) for name in PRESET_NAMES}
    for spec in AI_SLIDERS:
        easy, normal, hard = _fill_anchors(
            *(anchors[level].get(spec.id) for level in DIFFICULTY_LEVELS))
        if easy is None:
            continue
        tiers = (easy, (easy + normal) / 2, normal, hard, hard + (hard - normal))
        for name, value in zip(PRESET_NAMES, tiers):
            out[name][spec.id] = clamp(spec, value)
    return out


def preset_values(read_asset: Reader, name: str) -> dict[str, float]:
    if name not in PRESET_NAMES:
        raise SliderError(f"unknown preset {name}")
    return presets(read_asset)[name]


# --------------------------------------------------------------------------
# building the modded assets
# --------------------------------------------------------------------------

def build_assets(read_asset: Reader, values: dict[str, float],
                 ai_assets: Iterable[str]) -> dict[str, bytes]:
    """Rebuild every asset a slider set touches. Returns {asset: bytes}.

    Anything that comes out identical to the shipped original is left out, so a
    set that only moves the CPU sliders never ships a copy of the ball physics
    or the Crazy Event tuning.
    """
    built: dict[str, bytes] = {}

    for asset in ai_assets:
        package = upackage.read_package(read_asset(asset))
        if patch_export(package, 0, values, AI_SLIDERS):
            built[asset] = package.to_bytes()

    # NBCharacter holds two of the groups, so each package is patched for every
    # group that lives in it and only then written once.
    packages: dict[str, upackage.Package] = {}
    touched: set[str] = set()
    for group, target in GROUP_TARGETS.items():
        specs = [s for s in ALL_SLIDERS.values() if s.group == group]
        if not specs:
            continue
        package = packages.get(target.asset)
        if package is None:
            package = packages[target.asset] = upackage.read_package(read_asset(target.asset))
        if patch_export(package, _export_index(package, target.export), values, specs):
            touched.add(target.asset)
    for asset in touched:
        built[asset] = packages[asset].to_bytes()

    return built


def is_slider_asset(asset: str) -> bool:
    """True for any asset a slider set is allowed to rewrite."""
    return asset in GLOBAL_ASSETS or (
        asset.startswith(f"{AI_DIR}AIConfig_") and asset.endswith(".uasset"))


# --------------------------------------------------------------------------
# slider set files
# --------------------------------------------------------------------------

SET_FORMAT = "nbapg-sliders"
SET_VERSION = 1


def save_set(path: str | Path, values: dict[str, float], name: str = "",
             preset: str = "", tournaments: bool = False) -> Path:
    """Write a shareable slider set."""
    path = Path(path)
    blob = {
        "format": SET_FORMAT,
        "version": SET_VERSION,
        "name": name or path.stem,
        "preset": preset,
        "tournaments": bool(tournaments),
        "values": {k: (int(v) if ALL_SLIDERS[k].kind == "int" else round(float(v), 6))
                   for k, v in sorted(values.items()) if k in ALL_SLIDERS},
    }
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(blob, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


def load_set(path: str | Path) -> tuple[dict[str, float], dict]:
    """Read a slider set. Returns (values, metadata).

    Unknown keys are reported rather than refused, so a set saved by a later
    version still loads everything this one understands.
    """
    path = Path(path)
    try:
        blob = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SliderError(f"could not read {path.name}: {exc}") from exc
    if not isinstance(blob, dict) or blob.get("format") != SET_FORMAT:
        raise SliderError(f"{path.name} is not a slider set")
    raw = blob.get("values")
    if not isinstance(raw, dict):
        raise SliderError(f"{path.name} has no slider values")

    values: dict[str, float] = {}
    skipped: list[str] = []
    for key, value in raw.items():
        spec = ALL_SLIDERS.get(key)
        if spec is None:
            skipped.append(key)
            continue
        try:
            values[key] = clamp(spec, float(value))
        except (TypeError, ValueError):
            skipped.append(key)
    if not values:
        raise SliderError(f"{path.name} has no sliders this version understands")

    meta = {
        "name": str(blob.get("name") or path.stem),
        "preset": str(blob.get("preset") or ""),
        "tournaments": bool(blob.get("tournaments")),
        "skipped": skipped,
    }
    return values, meta
