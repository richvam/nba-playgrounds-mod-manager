"""Rules, camera and physics for NBA 2K Playgrounds 2, and its `Game.ini`.

In PG1 all of these are `DefaultGame.ini` keys, and `gameconfig` changes them
from the user's own `Game.ini`. In PG2 the matching C++ properties are not
marked `config` (read from the reflection tables in the executable), so the
engine ignores them in any ini. The same numbers live in blueprints instead
and are changed there, which means the mod pak:

* rules    - `Data/DefaultContentGameplay`
* camera   - `Actors/Camera/OriginalMatchCamera` and `MatchCamera`
* physics  - the ball, basket and character blueprints

What an ini can still reach is a handful of three-point contest and startup
keys (`INI_SETTINGS`), written to the user's `Game.ini` inside a marked block.

Values are text, spelled as `gameconfig` spells them ("30", "True",
"(X=-9,Y=-90,Z=0)"), so the two games' pages can share widgets.

PG2 has no data value for what a two or a three is worth in a match; that is
in code. Settings with `known=False` exist in the C++ class but no blueprint
sets them: their default is not readable, `shipped_*` leaves them out, and
`pg1` holds PG1's number as the only available hint.

PG2 can also download a "balance patch" that replaces some of these numbers
while it runs. That is an online setting and is left alone.
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

from . import pg2gameplay as gp
from . import upak
from .gameconfig import (ARCADE, ARCADE_CAMERA, BROADCAST, CUSTOM, DRIVE, DRIVE_CAMERA,
                         ConfigError, IniFile, format_vector, parse_vector, value_kind)

CAMERA_ASSET = "Actors/Camera/OriginalMatchCamera"
CAMERA2_ASSET = "Actors/Camera/MatchCamera"


@dataclass(frozen=True)
class Setting:
    key: str                    # value path inside the asset
    asset: str
    group: str
    label: str
    low: float
    high: float
    unit: str = ""
    note: str = ""
    kind: str = "float"         # "float", "int" or "enum"
    choices: tuple[str, ...] = ()
    known: bool = True          # False: no shipped value can be read
    pg1: str = ""


def format_number(value) -> str:
    if isinstance(value, bool):
        return str(value)
    return str(value) if isinstance(value, int) else f"{value:.6g}"


def _number(text, label: str) -> float:
    try:
        value = float(str(text).strip())
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise ConfigError(f"{label} must be a number, not {text!r}")
    return value


def validate_settings(table: dict[str, Setting], what: str, values: dict[str, str]) -> dict[str, str]:
    clean = {}
    for key, value in values.items():
        s = table.get(key)
        if s is None:
            raise ConfigError(f"not a PG2 {what} setting: {key}")
        if s.kind == "enum":
            if value not in s.choices:
                raise ConfigError(f"{s.label} must be one of {', '.join(s.choices)}")
            clean[key] = value
            continue
        number = _number(value, s.label)
        if s.kind == "int" and number != int(number):
            raise ConfigError(f"{s.label} must be a whole number, not {value!r}")
        if not s.low <= number <= s.high:
            raise ConfigError(f"{s.label} must be between {s.low:g} and {s.high:g}")
        clean[key] = str(int(number)) if s.kind == "int" else format_number(number)
    return clean


def shipped_settings(read: gp.Reader, table: dict[str, Setting]) -> dict[str, str]:
    out: dict[str, str] = {}
    for asset in dict.fromkeys(s.asset for s in table.values()):
        keys = [k for k, s in table.items() if s.asset == asset]
        for key, value in gp.effective(read, asset, "", keys).items():
            out[key] = value.rpartition("::")[2] if table[key].kind == "enum" \
                else format_number(value)
    return out


def build_settings(read: gp.Reader, table: dict[str, Setting], clean: dict[str, str]) -> dict[str, gp.Pair]:
    current = shipped_settings(read, table)
    targets: dict[tuple[str, str], dict] = {}
    for key, text in clean.items():
        s = table[key]
        if current.get(key) == text:
            continue        # the text form is rounded; do not rewrite an untouched float
        value = text if s.kind == "enum" else int(text) if s.kind == "int" else float(text)
        targets.setdefault((s.asset, ""), {})[key] = (s.kind, value)
    return gp.build_targets(read, targets)


# --------------------------------------------------------------------------
# rules
# --------------------------------------------------------------------------

_MENU = ("Changes what this choice in Match Options stands for; the menu text may keep "
         "showing the old number.")
_CLOCKS = tuple(f"Time_{n}Seconds" for n in (6, 8, 12, 15, 18, 20, 24, 30))


def _rule(key, group, label, low, high, unit="", note="", **kw):
    return Setting(key, gp.GAMEPLAY_ASSET, group, label, low, high, unit, note,
                   kind=kw.pop("kind", "int"), **kw)


RULES: tuple[Setting, ...] = (
    *(_rule(f"MapMatchTimeSetting[{i}].TimeValue", "Match length", f"Match length - {name}",
            10, 5999, "seconds", _MENU)
      for i, name in enumerate(("3 minutes", "5 minutes", "8 minutes", "12 minutes",
                                "fifth choice"))),
    *(_rule(f"MapMatchScoreSetting[{i}].ScoreValue", "Winning score", f"Winning score - {name}",
            1, 999, "points", _MENU)
      for i, name in enumerate(("15 points", "30 points", "50 points", "99 points"))),
    *(_rule(f"ShotClockSettings[{i}].ShotClockValue", "Shot clock", f"Shot clock - {n} seconds",
            3, 99, "seconds", _MENU)
      for i, n in enumerate((6, 8, 12, 15, 18, 20, 24, 30))),
    _rule("GameplayInitialSettingsEditor.ShotClockTime", "Shot clock", "Default shot clock",
          0, 0, kind="enum", choices=_CLOCKS,
          note="Likely the choice Match Options starts on."),
    _rule("GameplayInitialSettingsEditor.ExtraTime", "Overtime", "Overtime length",
          5, 600, "seconds"),
    _rule("GameplayInitialSettingsEditor.MaxExtraTimeAppliesAllowed", "Overtime",
          "Most overtimes", 0, 20),
    *(_rule(f"TimeForRounds3PointContest[{i}].TimeValue", "Three-point contest",
            f"Round length - {n} seconds", 10, 600, "seconds", _MENU)
      for i, n in enumerate((70, 80, 90, 100))),
    _rule("GameplayInitialSettingsEditor.MaxExtraRoundAppliesAllowed", "Three-point contest",
          "Most tie-break rounds", 0, 20),
    _rule("ThreePointNormalBallPoints", "Three-point contest", "Regular ball", 0, 20, "points"),
    _rule("ThreePointSpecialBallPoints", "Three-point contest", "Special ball", 0, 20, "points"),
    _rule("ThreePointExtraTimeBallPoints", "Three-point contest", "Extra-time ball",
          0, 20, "points"),
    _rule("ThreePointExtraTimeBallSeconds", "Three-point contest", "Extra-time ball adds",
          0, 60, "seconds"),
)
RULE_BY_KEY = {r.key: r for r in RULES}

RULE_PRESETS: dict[str, dict[str, str]] = {
    "Shipped": {},
    "Quick games (first length is 1:00)": {"MapMatchTimeSetting[0].TimeValue": "60"},
    "Short scores (7 / 11 / 21 / 50)": {
        f"MapMatchScoreSetting[{i}].ScoreValue": v for i, v in enumerate(("7", "11", "21", "50"))},
    "No shot clock pressure (all 60 s)": {
        f"ShotClockSettings[{i}].ShotClockValue": "60" for i in range(8)},
}


def shipped_rules(read: gp.Reader) -> dict[str, str]:
    return shipped_settings(read, RULE_BY_KEY)


def validate_rules(values: dict[str, str]) -> dict[str, str]:
    return validate_settings(RULE_BY_KEY, "match rule", values)


def build_rules(read: gp.Reader, values: dict[str, str]) -> dict[str, gp.Pair]:
    return build_settings(read, RULE_BY_KEY, validate_rules(values))


# --------------------------------------------------------------------------
# physics
# --------------------------------------------------------------------------

def _phys(asset, group):
    def make(key, label, low, high, unit="", note="", pg1=""):
        return Setting(key, asset, group, label, low, high, unit, note,
                       known=not pg1, pg1=pg1)
    return make


_b = _phys(gp.BALL_ASSET, "Ball")
_r = _phys(gp.BASKET_ASSET, "Rim and backboard")
_c = _phys(gp.CHARACTER_ASSET, "Players")

PHYSICS: tuple[Setting, ...] = (
    _b("ReboundMinHeight", "Lowest rebound height", 0, 1000, "cm"),
    _b("HoopBallVelocityModifier.X", "Speed kept off the rim - along the court", 0, 5, "x"),
    _b("HoopBallVelocityModifier.Y", "Speed kept off the rim - across the court", 0, 5, "x"),
    _b("HoopBallVelocityModifier.Z", "Speed kept off the rim - upwards", 0, 5, "x"),
    _b("InitialThrowInParabolaHeight", "Tip-off height", 50, 5000, "cm", pg1="350"),
    _b("InitialThrowInFlyTime", "Tip-off flight time", 0.5, 10, "s", pg1="2.75"),
    _b("MaxLinearVelocity", "Top ball speed", 300, 6000, "cm/s", pg1="1800"),
    _b("OkShotHoopRestitution", "Rim bounce on good shots", 0, 1.5, "",
       "How lively the ball comes off the rim when a shot is going in.", pg1="0.5"),
    _b("NetRestitution", "Net bounce", 0, 1.5, pg1="0.33"),
    _b("MinRestitutionSpeed", "Rim bounce - slowest", 0, 2000, "cm/s", pg1="100"),
    _b("MaxRestitutionSpeed", "Rim bounce - fastest", 0, 3000, "cm/s", pg1="500"),
    _b("MaxOkShotSpeed", "Softest touch that still drops", 0, 2000, "cm/s",
       "A shot arriving slower than this can still roll in.", pg1="350"),
    _b("MaxOkBankShotSpeed", "Bank shot - softest that drops", 0, 2000, "cm/s", pg1="225"),
    _b("AfterDunkReboundMaxForce", "Ball kick after a dunk - cap", 0, 5000, pg1="500"),
    _b("AlleyOopAcceptDistance", "Alley-oop catch window", 0, 1000, "cm", pg1="150"),
    _b("FailedPassTime", "Bad pass flight time", 0.1, 5, "s", pg1="0.6"),
    _b("ValidGrabCandidateHorizontalDistance", "Loose ball grab reach", 0, 1000, "cm",
       pg1="200"),
    _r("ScoreHoopRadius", "Scoring hoop radius", 5, 60, "cm",
       "The ring a ball must pass through to count.", pg1="16"),
    _r("HoopRadius", "Rim radius", 5, 60, "cm", pg1="20"),
    _r("BankShotHeightDispersion", "Bank shot scatter", 0, 100, "cm", pg1="5"),
    _r("ReboundPullOffAreaRadius", "Rebound pull-off area", 0, 1000, "cm", pg1="150"),
    _c("DunkMinDistance", "Dunk - closest start", 0, 2000, "cm"),
    _c("DunkMaxDistance", "Dunk - farthest start", 0, 3000, "cm",
       "Raise it for dunks from further out."),
    _c("AlleyOopMinDistance", "Alley-oop - closest start", 0, 3000, "cm"),
    _c("AlleyOopMaxDistance", "Alley-oop - farthest start", 0, 3000, "cm"),
    _c("AlleyOopMinFlyTime", "Alley-oop - shortest flight", 0, 3, "s"),
    _c("FingerRollAdjustDistance", "Finger roll reach", 0, 1000, "cm"),
    _c("MaxBlockDistance", "Block reach", 0, 2000, "cm"),
    _c("MaxBlockVelocity", "Block jump speed", 0, 3000, "cm/s"),
    _c("MaxGoalTendingAngle", "Goaltending angle", 0, 90, "deg"),
    _c("MaxDistanceToRivalForGoalTending", "Goaltending distance", 0, 2000, "cm"),
    _c("MaxReboundVelocityFactor", "Rebound jump speed", 0, 3, "x"),
    _c("ThrowInForceTime", "Inbound time limit", 0.5, 10, "s"),
    _c("ThrowInMaxTimePickingBall", "Inbound - time to pick up the ball", 0.5, 20, "s"),
    _c("DefaultYawSpeed", "Turn speed", 100, 5000, "deg/s", pg1="900"),
)
PHYSICS_BY_KEY = {s.key: s for s in PHYSICS}


def shipped_physics(read: gp.Reader) -> dict[str, str]:
    """Shipped values; settings with `known=False` are absent."""
    return shipped_settings(read, PHYSICS_BY_KEY)


def validate_physics(values: dict[str, str]) -> dict[str, str]:
    return validate_settings(PHYSICS_BY_KEY, "physics", values)


def build_physics(read: gp.Reader, values: dict[str, str]) -> dict[str, gp.Pair]:
    return build_settings(read, PHYSICS_BY_KEY, validate_physics(values))


# --------------------------------------------------------------------------
# cameras
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Camera:
    id: str
    label: str
    asset: str
    keys: tuple[str, ...]                   # shipped in the blueprint
    extra: dict[str, str]                   # {key: kind} with no readable default


CAM_MAIN, CAM_SECOND = "original", "match"
CAMERAS: dict[str, Camera] = {c.id: c for c in (
    Camera(CAM_MAIN, "Camera 1", CAMERA_ASSET, (
        "FieldOfView", "bEnableCameraLag", "CameraLagSpeed", "CameraLagMaxDistance",
        "DistanceToTarget", "Rotation", "FixedHeight", "HeightOffset", "SideTeamOffset",
        "CameraLagSideOffset", "BoundsMin", "BoundsMax", "VOffsetPlaygroundRange",
        "VOffsetCameraRange", "OwnSideMinSoftX", "OtherSideX", "StopAndYawMinMaxDistance",
        "MaxYaw", "MaxYawSpeed", "MoveDotRequiredToUpdateCameraTrans",
        "CameraGenericLocationSmooth", "CameraStartLocation"),
        {"UseLimits": "bool", "OwnSideMaxSoftX": "number", "OtherSideMinSoftX": "number",
         "OtherSideMaxSoftX": "number", "HardLimitWidth": "number", "XSpeed": "number"}),
    Camera(CAM_SECOND, "Camera 2", CAMERA2_ASSET, (
        "RangeFOV", "CameraLagSpeed", "CameraRotationLag", "MaxRelativeCameraCompPith"),
        {"bEnableCameraLag": "bool", "DistanceToPointView": "number", "FixedHeight": "number",
         "MaxHeigthOfCamera": "number", "MaxRotationPitch": "number", "MaxRotationYaw": "number",
         "FixedYDisplacement": "number", "MaxXDisplacement": "number"}),
)}
# The blueprints are named in this order in `BPGameStateMatch.CameraClasses`;
# that the in-game camera option picks by the same order is an inference.

CAMERA_PRESET_BLURBS = {
    BROADCAST: "The camera the game ships with.",
    ARCADE: "PG1's unused \"NBA JAM camera\" numbers - lower, wider and closer. PG2 kept "
            "the same camera, so they carry over.",
    DRIVE: "Behind one baseline looking down the floor. Tuned in PG1, not yet in PG2.",
    CUSTOM: "Your own values.",
}


def _camera(cam: str) -> Camera:
    if cam not in CAMERAS:
        raise ConfigError(f"no such PG2 camera: {cam}")
    return CAMERAS[cam]


def read_camera(read: gp.Reader, cam: str = CAM_MAIN) -> dict[str, str]:
    """{key: text} for the keys the blueprint sets."""
    c = _camera(cam)
    asset = gp.Asset(read(c.asset))
    index = asset.index_of("")
    out = {}
    for key in c.keys + tuple(c.extra):
        value = asset.get(index, key)
        if isinstance(value, tuple):
            out[key] = format_vector([(axis, format_number(v)) for axis, v in zip("XYZ", value)])
        elif value is not None:
            out[key] = format_number(value)
    return out


def camera_presets(read: gp.Reader, cam: str = CAM_MAIN) -> dict[str, dict[str, str]]:
    """The full key set of each preset. The second camera has only its own."""
    stock = read_camera(read, cam)
    if cam != CAM_MAIN:
        return {BROADCAST: stock}
    return {BROADCAST: stock, ARCADE: {**stock, **ARCADE_CAMERA},
            DRIVE: {**stock, **DRIVE_CAMERA}}


def validate_camera(read: gp.Reader, values: dict[str, str], cam: str = CAM_MAIN
                    ) -> dict[str, str]:
    c, stock, clean = _camera(cam), read_camera(read, cam), {}
    for key, text in values.items():
        text = str(text).strip()
        kind = value_kind(stock[key]) if key in stock else c.extra.get(key)
        if kind is None:
            raise ConfigError(f"not a setting of PG2's {c.label}: {key}")
        if kind == "bool":
            if text.lower() not in ("true", "false"):
                raise ConfigError(f"{key} must be True or False")
            clean[key] = text.capitalize()
        elif kind == "vector":
            axes = [a for a, _ in parse_vector(stock[key])]
            parts = parse_vector(text)
            if [a.upper() for a, _ in parts] != axes:
                raise ConfigError(f"{key} must look like {stock[key]}")
            clean[key] = format_vector([(a, format_number(_number(v, key)))
                                        for a, (_, v) in zip(axes, parts)])
            if key == "RangeFOV":
                _check_fov(key, *(float(v) for _, v in parts))
        else:
            clean[key] = format_number(_number(text, key))
            if key == "FieldOfView":
                _check_fov(key, float(text))
    return clean


def _check_fov(key: str, *angles: float) -> None:
    if not all(5 <= a <= 170 for a in angles):
        raise ConfigError(f"{key} must be between 5 and 170 degrees")


def build_camera(read: gp.Reader, values: dict[str, str], cam: str = CAM_MAIN
                 ) -> dict[str, gp.Pair]:
    c, stock = _camera(cam), read_camera(read, cam)
    wanted: dict[str, tuple[str, object]] = {}
    for key, text in validate_camera(read, values, cam).items():
        if stock.get(key) == text:
            continue
        kind = value_kind(text)
        if kind == "vector":
            for axis, value in parse_vector(text):
                wanted[f"{key}.{axis}"] = ("float", float(value))
        else:
            wanted[key] = ("bool", text == "True") if kind == "bool" else ("float", float(text))
    return gp.build_targets(read, {(c.asset, ""): wanted}) if wanted else {}


# --------------------------------------------------------------------------
# Game.ini
# --------------------------------------------------------------------------

THREE_POINT_SECTION = "/Script/NBAPlaygrounds2.NB2GameModeThreePoint"
MOVIE_SECTION = "/Script/MoviePlayer.MoviePlayerSettings"


@dataclass(frozen=True)
class IniSetting:
    key: str
    section: str
    label: str
    low: float = 0
    high: float = 0
    unit: str = ""
    note: str = ""
    kind: str = "float"         # or "bool"


INI_SETTINGS: tuple[IniSetting, ...] = (
    IniSetting("IntroRoundSeconds", THREE_POINT_SECTION, "Three-point contest - round intro",
               0, 60, "s"),
    IniSetting("TimeDelayShowRoundWinner", THREE_POINT_SECTION,
               "Three-point contest - wait before the winner", 0, 60, "s"),
    IniSetting("TimeFromEndRoundToNext", THREE_POINT_SECTION,
               "Three-point contest - time between rounds", 0.5, 60, "s"),
    IniSetting("bMoviesAreSkippable", MOVIE_SECTION, "Startup movies can be skipped",
               kind="bool", note="On: Enter skips the start-up movies, about 13 seconds sooner to the title."),
)
INI_BY_KEY = {s.key: s for s in INI_SETTINGS}

# The block is found by these lines and by nothing else, so every other byte
# of the file, comments and unknown sections included, is left as it was.
BLOCK_BEGIN = "; >>> NBA Playgrounds Mod Manager - Restore in the app removes this block"
BLOCK_JOINED = BLOCK_BEGIN + " (and the line break before it)"
BLOCK_END = "; <<< NBA Playgrounds Mod Manager"
_EOL = "\r\n"


def user_config_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "NBAPlaygrounds2" / "Saved" / "Config" / "WindowsNoEditor" / "Game.ini"


def shipped_ini(archive) -> dict[str, str]:
    """The packaged values, from the last pak that holds a `DefaultGame.ini`."""
    data = None
    for pak in archive.pak_paths:
        mount, entries = upak.read_index(pak)
        for name, entry in entries.items():
            if (mount + name).endswith("NBAPlaygrounds2/Config/DefaultGame.ini"):
                with open(pak, "rb") as fh:
                    data = upak.read_entry(fh, entry)
    if data is None:
        raise ConfigError("the PG2 paks have no DefaultGame.ini")
    ini, out = IniFile.parse(data), {}
    for s in INI_SETTINGS:
        if ini.has_section(s.section):
            value = ini.values(s.section).get(s.key)
            if value is not None:
                out[s.key] = value
    return out


def validate_ini(values: dict[str, str]) -> dict[str, str]:
    clean = {}
    for key, value in values.items():
        s = INI_BY_KEY.get(key)
        if s is None:
            raise ConfigError(f"not a PG2 Game.ini setting: {key}")
        if s.kind == "bool":
            if str(value).strip().lower() not in ("true", "false"):
                raise ConfigError(f"{s.label} must be True or False")
            clean[key] = str(value).strip().capitalize()
            continue
        number = _number(value, s.label)
        if not s.low <= number <= s.high:
            raise ConfigError(f"{s.label} must be between {s.low:g} and {s.high:g}")
        clean[key] = format_number(number)
    return clean


def _codec(data: bytes) -> str:
    """How to spell the block in this file. latin-1 maps every byte to itself,
    which keeps any 8-bit text intact."""
    if data.startswith(b"\xff\xfe"):
        return "utf-16-le"
    if data.startswith(b"\xfe\xff"):
        return "utf-16-be"
    return "latin-1"


def _split_block(text: str) -> tuple[str, str, str]:
    """(before, block body, after); body is "" when there is no block."""
    start = text.find(BLOCK_BEGIN)
    if start < 0:
        return text, "", ""
    stop = text.find(BLOCK_END, start)
    if stop < 0:
        raise ConfigError("Game.ini has a damaged NBA Playgrounds Mod Manager block; "
                          "remove it by hand")
    body, after = text[start:stop], text[stop + len(BLOCK_END):]
    before = text[:start]
    if body.startswith(BLOCK_JOINED) and before.endswith(_EOL):
        before = before[:-len(_EOL)]
    return before, body, after.removeprefix(_EOL)


def _same_setting(a: str, b: str) -> bool:
    try:
        return float(a) == float(b)
    except ValueError:
        return a.strip().lower() == b.strip().lower()


def _drop_written(text: str, written: dict[str, str]) -> str:
    """`text` without settings we wrote whose block markers are gone.

    PG2 saves Game.ini again as it runs and drops every comment, so the block
    turns into plain settings. Only a known key that still holds the value we
    wrote goes, and its section header if that leaves the section empty.
    """
    sections: list[list[str]] = [[]]
    for line in text.splitlines(keepends=True):
        if line.lstrip("\ufeff\ufffe").startswith("["):
            sections.append([])
        sections[-1].append(line)
    out = []
    for lines in sections:
        header = lines[0].strip().strip("\ufeff\ufffe") if lines else ""
        kept = []
        for line in lines:
            key, _, value = line.partition("=")
            setting = INI_BY_KEY.get(key.strip())
            ours = (setting is not None and header == f"[{setting.section}]"
                    and key.strip() in written and _same_setting(value, written[key.strip()]))
            if not ours:
                kept.append(line)
        if len(kept) < len(lines) and not "".join(kept[1:]).strip():
            kept = []
        out += kept
    return "".join(out)


def merge_ini(data: bytes, values: dict[str, str],
              written: dict[str, str] | None = None) -> bytes:
    """`data` with our block set to `values`; an empty dict removes the block.

    `written` is what the last block held, in case the game dropped its markers.
    """
    clean, codec = validate_ini(values), _codec(data)
    try:
        before, _, after = _split_block(data.decode(codec))
    except UnicodeDecodeError as exc:
        raise ConfigError(f"Game.ini is not readable text: {exc}") from exc
    text = before + after
    if written:
        text = _drop_written(text, written)
    if clean:
        joined = bool(text) and not text.endswith(("\n", "\ufeff", "\ufffe"))
        lines = [BLOCK_JOINED if joined else BLOCK_BEGIN]
        for section in dict.fromkeys(INI_BY_KEY[k].section for k in clean):
            lines.append(f"[{section}]")
            lines += [f"{k}={v}" for k, v in clean.items() if INI_BY_KEY[k].section == section]
        lines.append(BLOCK_END)
        text += (_EOL if joined else "") + _EOL.join(lines) + _EOL
    return text.encode(codec)


def user_ini(path: Path | None = None) -> dict[str, str]:
    """The settings our block currently holds."""
    target = Path(path) if path else user_config_path()
    if not target.is_file():
        return {}
    data = target.read_bytes()
    body = _split_block(data.decode(_codec(data), errors="replace"))[1]
    pairs = (line.split("=", 1) for line in body.splitlines()
             if "=" in line and not line.startswith((";", "[")))
    return {k.strip(): v.strip() for k, v in pairs if k.strip() in INI_BY_KEY}


def write_user_ini(values: dict[str, str], path: Path | None = None,
                   written: dict[str, str] | None = None) -> Path:
    """Put `values` (only what differs from shipped) into the user's Game.ini.

    `written`: what this app put there last time (see `merge_ini`).
    """
    target = Path(path) if path else user_config_path()
    try:
        old = target.read_bytes() if target.is_file() else b""
        new = merge_ini(old, values, written)
        if new == old:
            return target
        if not new:
            target.unlink()             # it held nothing but our block
            return target
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".ini.tmp")
        tmp.write_bytes(new)
        os.replace(tmp, target)
    except OSError as exc:
        raise ConfigError(f"could not update {target}: {exc}") from exc
    return target


def clear_user_ini(path: Path | None = None) -> bool:
    target = Path(path) if path else user_config_path()
    if not user_ini(target):
        return False
    write_user_ini({}, target)
    return True
