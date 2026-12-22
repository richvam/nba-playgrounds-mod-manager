"""Editing the game's config files, and the camera they configure.

Everything the tool has changed so far lives inside a `.uasset`; the match
camera and the match rules do not - they are plain INI keys in
`NBAPlaygrounds/Config/DefaultGame.ini`, which the patch pak ships. The new
machinery is therefore a line-preserving INI editor: the shipped file is full
of blank lines, comments, and a commented-out alternative camera the developers
left behind, and `configparser` would throw all of that away.

There were two possible ways to deliver a config change, and the spike settled
it. **Overriding `DefaultGame.ini` in the mod pak does not work** - a cooked
build reads its packaged config regardless of a later pak, and the camera was
unchanged in game. What works is the user config layer: UE4 merges
`%LOCALAPPDATA%/NBAPlaygrounds/Saved/Config/WindowsNoEditor/Game.ini` over the
packaged file, so an override only has to carry the keys it changes. That file
lives in the player's own Saved folder, next to the save game, so writing it
keeps the rule that the game's install is only ever read.

`apply_camera` still builds a whole overridden `DefaultGame.ini` - it is what
the round-trip test measures the editor against, and it is the shape a future
pak-side config feature would need - but `write_user_camera` is the one that
reaches the game.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

CONFIG_ASSET = "NBAPlaygrounds/Config/DefaultGame.ini"

# Option B, the delivery route that works. UE4 reads this file after the
# packaged `DefaultGame.ini` and merges it over the top, so it only has to
# carry the keys being changed.
USER_CONFIG_DIR = "NBAPlaygrounds/Saved/Config/WindowsNoEditor"
USER_CONFIG_NAME = "Game.ini"

# Written above our section so anyone who finds the file knows what put it
# there and how to get rid of it.
USER_BANNER = (
    "; Written by NBA Playgrounds Mod Manager. Remove this section, or use "
    "Restore in the app, to go back to the game's own camera."
)

CAMERA_SECTION = "/Script/NBAPlaygrounds.NBSideCamera"

# The keys the shipped camera block sets, in the order it sets them. The game
# reads more than this from the class defaults, but only these are ours to edit.
CAMERA_KEYS = (
    "FieldOfView",
    "bEnableCameraLag",
    "CameraLagSpeed",
    "CameraLagMaxDistance",
    "DistanceToTarget",
    "Rotation",
    "FixedHeight",
    "HeightOffset",
    "SideTeamOffset",
    "CameraLagSideOffset",
    "BoundsMin",
    "BoundsMax",
    "VOffsetPlaygroundRange",
    "VOffsetCameraRange",
    "UseLimits",
    "OwnSideMinSoftX",
    "OwnSideMaxSoftX",
    "OtherSideMinSoftX",
    "OtherSideMaxSoftX",
    "HardLimitWidth",
    "XSpeed",
    "OtherSideX",
    "StopAndYawMinMaxDistance",
    "MaxYaw",
    "MaxYawSpeed",
    "MoveDotRequiredToUpdateCameraTrans",
)

# Three more properties `ANBSideCamera` reflects that the shipped block never
# sets, read out of the shipping binary's name table on 2026-09-05. They are
# writable but have no shipped value to show beside them, so the editor does
# not draw a row for them - `tools/camera_try.py` is how they get tested.
#
#   DrawLimits              a debug bool sitting directly beside `UseLimits`;
#                           if it is honoured it should draw the limit volume
#                           in game, which would settle what `BoundsMin`/
#                           `BoundsMax` actually clamp
#   LimitInterpolationSpeed how fast the camera slides between the soft limits
#   InitYaw                 the camera's starting yaw
#
# Whether any of them is a UPROPERTY(config) - and so reachable from an INI at
# all - is not something the name table says. Trying costs nothing.
EXTRA_CAMERA_KEYS = (
    "DrawLimits",
    "LimitInterpolationSpeed",
    "InitYaw",
)

CAMERA_KEYS = CAMERA_KEYS + EXTRA_CAMERA_KEYS

# The developers' own alternative, kept commented out directly under the live
# block and labelled "Settings for NBA JAM camera": lower, wider and closer.
# Only the keys it changes are listed; the rest come from the shipped block.
ARCADE_CAMERA = {
    "FieldOfView": "35",
    "Rotation": "(X=-14,Y=-90,Z=0)",
    "HeightOffset": "164",
    "SideTeamOffset": "100",
    "BoundsMin": "(X=-750,Y=-1000)",
    "BoundsMax": "(X=750,Y=1000)",
}

# The 2K-style "drive" camera, looking down the floor rather than across it.
#
# Seen in game 2026-09-05 and retuned from the footage. `NBSideCamera` keeps a
# fixed rotation, so this cannot swing round to face the other hoop the way a
# 2K camera does; what it can do is sit high behind one baseline and track the
# ball down the length of the floor, which is the framing the 2K "nosebleed"
# and MyPlayer drive cameras use. Two things the first attempt got wrong, both
# of them the same mistake - a key that pans a *sideline* camera sideways moves
# a down-court camera along its own view axis instead:
#
#   * Clipping. At `DistanceToTarget=2600` the camera sat well behind the
#     baseline, out past the court furniture, with the near backboard and
#     stanchion parked in the middle of the shot. Pulling the distance in to
#     1900, roughly doubling the height and steepening the pitch to -30 drops
#     the near hoop to the bottom edge of the frame and keeps the camera inside
#     the arena, and `BoundsMax` caps how far behind the baseline it can drift.
#
#   * Zooming in after a made basket. `SideTeamOffset`, `OtherSideX` and
#     `CameraLagSideOffset` shift the shipped camera along the court's long
#     axis when possession changes - a lateral pan from the sideline, but a
#     dolly straight at the play from down here, which reads as a zoom and
#     loses the far end. They are all zeroed.
#
#   * Docked on the far basket for the first six seconds of a match. The camera
#     starts a match jammed against the far hoop and eases out to its proper
#     distance over the whole tip-off - a smooth pull-back, so it is the follow
#     logic reeling in a bad start pose rather than a cut.
#
#     `UseLimits` was tried both ways and is not it; off is better on other
#     counts, so it stays off. What that A/B is really worth is the elimination:
#     the dock has survived every key this preset has ever touched, so the cause
#     has to be one it has always left at the shipped value. Of those, only
#     `MoveDotRequiredToUpdateCameraTrans` gates whether the camera updates its
#     transform at all - on a movement dot product, at a threshold of 0.95, which
#     is inside 18 degrees of perfect alignment. Nobody is running before a tip
#     off, so the test never passes, the transform is never updated, and the
#     camera sits in whatever pose it was initialised with until the players
#     break and the dot finally clears. That is exactly the observed timing. It
#     also explains why the shipped camera never shows the fault: a stale
#     transform seen from the sideline still frames the whole court, while
#     head-on a stale transform is a stale *distance*, which reads as a zoom.
#     0.1 is permissive enough that a near-stationary target still updates.
#
#     If that turns out not to be it, the next candidate is
#     `StopAndYawMinMaxDistance=(X=200,Y=2000)` - a distance range whose minimum
#     of 200 is about where the camera docks.
#
# Measured off the 9-54 clip: the far backboard is 52px wide with the ball at
# that end in open play and 101px after the basket, so the camera closes to
# roughly half its distance - about 1300 units. `SideTeamOffset` (335) and
# `OtherSideX` (550) are 885 of that. The rest is the lag itself: at
# `CameraLagMaxDistance=500` the camera is allowed to trail 500 units behind
# the target and then reel it back in, which from the sideline is a slack pan
# and head-on is a zoom pump. So the lag is wound the opposite way from a
# sideline camera - a short leash (150), a fast settle (12) and a high `XSpeed`
# so the camera keeps up instead of falling behind and rushing in.
#
# The wider field of view is what puts the other end of the court back on
# screen; the smaller `VOffsetCameraRange` takes most of the vertical bob out,
# which is much more obvious head-on than it is from the sideline.
#
# `BoundsMin`, `BoundsMax` and `XSpeed` are deliberately left at the shipped
# values, having been tried and reverted. Widening the bounds to +/-2600 and
# raising `XSpeed` to 9000 was meant to stop the camera being clamped into the
# play; what it actually did was take away the rail that keeps the camera
# inside the arena. On the first made three of the 10-12 clip the camera left
# the court entirely and finished buried in the concrete, with the whole frame
# grey. Whatever else these bounds are, they are a safety volume, and a
# down-court camera moving fast is exactly the case that needs it. The camera
# lag stays stiffer than shipped, but not as stiff as that attempt.
DRIVE_CAMERA = {
    "FieldOfView": "55",
    "CameraLagSpeed": "10",
    "CameraLagMaxDistance": "250",
    "DistanceToTarget": "1900",
    "Rotation": "(X=-30,Y=180,Z=0)",
    "FixedHeight": "620",
    "HeightOffset": "700",
    "SideTeamOffset": "0",
    "CameraLagSideOffset": "0",
    "VOffsetCameraRange": "(X=40,Y=120)",
    "OtherSideX": "0",
    "MoveDotRequiredToUpdateCameraTrans": "0.1",
}

# What the spike writes: a change nobody could mistake for the stock camera.
SPIKE_CAMERA = {"FieldOfView": "60"}

BROADCAST = "Broadcast"
ARCADE = "Arcade (NBA JAM)"
DRIVE = "Drive (experimental)"
CUSTOM = "Custom"

PRESET_BLURBS = {
    BROADCAST: "The camera the game ships with: a sideline follow camera.",
    ARCADE: "The developers' own alternative, left commented out in the game's "
            "config and labelled \"NBA JAM camera\" - lower, wider and closer.",
    DRIVE: "An experiment, not a shipped setting: high behind one baseline "
           "looking down the floor rather than across it, in the shape of a "
           "2K camera. The rotation is fixed, so it tracks the ball the "
           "length of the court but never turns to face the other hoop.",
    CUSTOM: "Your own values.",
}


def user_config_path() -> Path:
    """`%LOCALAPPDATA%/NBAPlaygrounds/Saved/Config/WindowsNoEditor/Game.ini`."""
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return Path(base) / USER_CONFIG_DIR / USER_CONFIG_NAME


class ConfigError(RuntimeError):
    pass


_SECTION_RE = re.compile(r"^\s*\[(?P<name>[^\]]*)\]\s*$")
_KEY_RE = re.compile(r"^(?P<lead>\s*)(?P<key>[A-Za-z_][\w.+-]*)(?P<pad>\s*=\s*)(?P<value>.*)$")


class IniFile:
    """A UE4 config file kept as its own lines, so edits are surgical.

    Order, blank lines, comments and the file's line endings all survive a
    read/write round trip, which is what lets the override pak ship a file that
    differs from the shipped one only where the user changed something.
    """

    def __init__(self, text: str, eol: str = "\r\n", bom: bool = False):
        self.lines = text.split("\n")
        self.eol = eol
        self.bom = bom

    # ------------------------------------------------------------- parsing

    @classmethod
    def parse(cls, data: bytes | str) -> "IniFile":
        if isinstance(data, bytes):
            bom = data.startswith(b"\xef\xbb\xbf")
            text = data[3:].decode("utf-8") if bom else data.decode("utf-8")
        else:
            bom, text = False, data
        eol = "\r\n" if "\r\n" in text else "\n"
        return cls(text.replace("\r\n", "\n"), eol=eol, bom=bom)

    def render(self) -> bytes:
        text = self.eol.join(self.lines)
        return (b"\xef\xbb\xbf" if self.bom else b"") + text.encode("utf-8")

    # -------------------------------------------------------------- lookup

    def sections(self) -> list[str]:
        return [m.group("name") for m in
                (_SECTION_RE.match(line) for line in self.lines) if m]

    def _section_bounds(self, section: str) -> tuple[int, int]:
        """(header index, index one past the section's last line).

        A commented-out header is not a section: the shipped file carries a
        second `[NBSideCamera]` block behind `;` markers, and editing that one
        would change nothing while looking like it had worked.
        """
        start = -1
        for i, line in enumerate(self.lines):
            match = _SECTION_RE.match(line)
            if not match:
                continue
            if start >= 0:
                return start, i
            if match.group("name") == section:
                start = i
        if start < 0:
            raise ConfigError(f"[{section}] is not in this config file")
        return start, len(self.lines)

    def has_section(self, section: str) -> bool:
        return section in self.sections()

    def ensure_section(self, section: str, banner: str = "") -> None:
        """Append an empty section if the file does not already have one."""
        if self.has_section(section):
            return
        if self.lines and self.lines[-1].strip():
            self.lines.append("")
        if banner:
            self.lines.append(banner)
        self.lines.append(f"[{section}]")

    def drop_section(self, section: str, banner: str = "") -> bool:
        """Remove a section, its keys, and the banner line above it."""
        try:
            start, end = self._section_bounds(section)
        except ConfigError:
            return False
        if banner and start and self.lines[start - 1].strip() == banner.strip():
            start -= 1
        # Take the blank line the section left behind with it, so repeated
        # apply/restore cycles cannot pile up whitespace in the user's file.
        while end < len(self.lines) and not self.lines[end].strip():
            end += 1
        del self.lines[start:end]
        return True

    def values(self, section: str) -> dict[str, str]:
        """The keys a section sets, as written."""
        start, end = self._section_bounds(section)
        out: dict[str, str] = {}
        for line in self.lines[start + 1:end]:
            if _is_comment(line):
                continue
            match = _KEY_RE.match(line)
            if match:
                out[match.group("key")] = match.group("value").strip()
        return out

    def set(self, section: str, key: str, value: str) -> None:
        """Rewrite a key in place, or append it to the end of its section.

        Appending goes after the section's last real key rather than at its
        very end, so a new key does not land beyond the trailing blank line and
        drift into the block that follows.
        """
        start, end = self._section_bounds(section)
        last_key = start
        for i in range(start + 1, end):
            line = self.lines[i]
            if _is_comment(line):
                continue
            match = _KEY_RE.match(line)
            if not match:
                continue
            last_key = i
            if match.group("key") == key:
                self.lines[i] = f"{match.group('lead')}{key}{match.group('pad')}{value}"
                return
        self.lines.insert(last_key + 1, f"{key}={value}")

    def update(self, section: str, values: dict[str, str]) -> None:
        for key, value in values.items():
            self.set(section, key, str(value))


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith((";", "#"))


# --------------------------------------------------------------------------
# the camera
# --------------------------------------------------------------------------

def read_camera(data: bytes) -> dict[str, str]:
    """The camera keys a `DefaultGame.ini` sets."""
    return IniFile.parse(data).values(CAMERA_SECTION)


def apply_camera(original: bytes, values: dict[str, str]) -> bytes:
    """The shipped config with the given camera keys changed.

    Always built from the shipped file rather than from a previous override, so
    applying a preset twice is the same as applying it once and switching
    presets never leaves a key behind from the last one.
    """
    unknown = [k for k in values if k not in CAMERA_KEYS]
    if unknown:
        raise ConfigError(f"not camera settings: {', '.join(sorted(unknown))}")
    ini = IniFile.parse(original)
    ini.update(CAMERA_SECTION, values)
    return ini.render()


def camera_presets(original: bytes) -> dict[str, dict[str, str]]:
    """The full camera set each preset stands for.

    "Broadcast" is whatever the game ships, read back rather than hardcoded, so
    a game patch that retunes the camera moves the preset with it, and the
    other two are that set with their own keys laid over it.
    """
    stock = read_camera(original)
    arcade = dict(stock)
    arcade.update(ARCADE_CAMERA)
    drive = dict(stock)
    drive.update(DRIVE_CAMERA)
    return {BROADCAST: stock, ARCADE: arcade, DRIVE: drive}


# --------------------------------------------------------------------------
# what a value looks like
# --------------------------------------------------------------------------
#
# The editor decides how to draw a key from the shape of the value the game
# ships in it, rather than from a table of ranges typed here. Inventing a
# minimum and maximum per key would be guessing: nothing in the data says what
# a sensible `XSpeed` is.

_VECTOR_RE = re.compile(r"^\((?P<body>[^)]*)\)$")


def value_kind(text: str) -> str:
    """"bool", "number", "vector" or "text" - how a camera value is written."""
    value = text.strip()
    if value.lower() in ("true", "false"):
        return "bool"
    if _VECTOR_RE.match(value) and "=" in value:
        return "vector"
    try:
        float(value)
    except ValueError:
        return "text"
    return "number"


def parse_vector(text: str) -> list[tuple[str, str]]:
    """`(X=-9,Y=-90,Z=0)` -> [("X", "-9"), ("Y", "-90"), ("Z", "0")]."""
    match = _VECTOR_RE.match(text.strip())
    if not match:
        return []
    out: list[tuple[str, str]] = []
    for part in match.group("body").split(","):
        name, _, value = part.partition("=")
        if name.strip():
            out.append((name.strip(), value.strip()))
    return out


def format_vector(parts: list[tuple[str, str]]) -> str:
    return "(" + ",".join(f"{name}={value}" for name, value in parts) + ")"


def spike(original: bytes) -> bytes:
    """The pak-side spike: the stock camera at a 60 degree field of view.

    Kept because it is how the question was answered - the game ignored it -
    and because it is the exact bytes to retry against if a future patch
    changes how the build loads config. `user_spike` is the one that works.
    """
    return apply_camera(original, SPIKE_CAMERA)


# --------------------------------------------------------------------------
# option B: the user config layer
# --------------------------------------------------------------------------
#
# The spike settled this: a `DefaultGame.ini` shipped in the override pak is
# ignored by the cooked build, so every INI-backed feature goes through the
# user's own `Game.ini` instead. It is a file in the player's Saved folder,
# like the save-game edits - not a shipped file - so it stays inside the rule
# that the game's own install is only ever read.


def user_camera(path: Path | None = None) -> dict[str, str]:
    """The camera keys the user config layer currently sets, if any."""
    target = Path(path) if path else user_config_path()
    try:
        ini = IniFile.parse(target.read_bytes())
    except OSError:
        return {}
    try:
        return ini.values(CAMERA_SECTION)
    except ConfigError:
        return {}


def write_user_camera(values: dict[str, str], path: Path | None = None) -> Path:
    """Merge a camera set into the user `Game.ini`, leaving the rest alone.

    Only the keys being changed are written: everything else keeps coming from
    the packaged `DefaultGame.ini`, so a game patch that retunes the camera
    still moves whatever the user did not override.
    """
    unknown = [k for k in values if k not in CAMERA_KEYS]
    if unknown:
        raise ConfigError(f"not camera settings: {', '.join(sorted(unknown))}")
    if not values:
        raise ConfigError("no camera settings to write")

    target = Path(path) if path else user_config_path()
    try:
        ini = IniFile.parse(target.read_bytes()) if target.is_file() else IniFile("")
    except OSError as exc:
        raise ConfigError(f"could not read {target}: {exc}") from exc

    # Rebuilt from scratch each time so switching presets cannot leave a key
    # behind from the last one.
    ini.drop_section(CAMERA_SECTION, USER_BANNER)
    if not any(line.strip() for line in ini.lines):
        # The game ships this file as a lone blank line; starting from empty
        # keeps our section at the top instead of below stray whitespace.
        ini.lines = []
    ini.ensure_section(CAMERA_SECTION, USER_BANNER)
    ini.update(CAMERA_SECTION, values)
    if ini.lines and ini.lines[-1].strip():
        ini.lines.append("")

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".ini.tmp")
        tmp.write_bytes(ini.render())
        os.replace(tmp, target)
    except OSError as exc:
        raise ConfigError(f"could not write {target}: {exc}") from exc
    return target


def clear_user_camera(path: Path | None = None) -> bool:
    """Take our section back out of the user `Game.ini`. True if there was one."""
    target = Path(path) if path else user_config_path()
    if not target.is_file():
        return False
    try:
        ini = IniFile.parse(target.read_bytes())
        if not ini.drop_section(CAMERA_SECTION, USER_BANNER):
            return False
        tmp = target.with_suffix(".ini.tmp")
        tmp.write_bytes(ini.render())
        os.replace(tmp, target)
    except OSError as exc:
        raise ConfigError(f"could not write {target}: {exc}") from exc
    return True


def user_spike(path: Path | None = None) -> Path:
    """The field-of-view spike again, this time through the layer that merges."""
    return write_user_camera(SPIKE_CAMERA, path)


# --------------------------------------------------------------------------
# match rules
# --------------------------------------------------------------------------
# The rules are plain keys in the same packaged `DefaultGame.ini`, so they go
# through the same user `Game.ini` layer as the camera. `NBGame_Match` is the
# 2v2 match; `NBGameMode` is its base class and carries the point values, which
# the three-point contest (`NBGame_ThreePoint`) overrides with its own and so
# is left alone.

RULES_BANNER = (
    "; Written by NBA Playgrounds Mod Manager (match rules). Remove this section, "
    "or use Restore in the app, to go back to the game's own rules."
)

MATCH_SECTION = "/Script/NBAPlaygrounds.NBGame_Match"
MODE_SECTION = "/Script/NBAPlaygrounds.NBGameMode"


class Rule:
    def __init__(self, key, section, label, low, high, unit="", note=""):
        self.key, self.section, self.label = key, section, label
        self.low, self.high, self.unit, self.note = low, high, unit, note


RULES = (
    Rule("RoundTime", MATCH_SECTION, "Game length", 30, 1800, "seconds",
         "Shipped 300. Seen in game 2026-11-12: an exhibition uses the Time picked in Match Options instead."),
    Rule("ShotClock", MATCH_SECTION, "Shot clock", 3, 60, "seconds", "Shipped 12."),
    Rule("MatchMaxScore", MATCH_SECTION, "Winning score", 1, 999, "points",
         "Shipped 99. Match Options has its own Score picker, which likely wins the same way."),
    Rule("NearPointValue", MODE_SECTION, "Inside the arc", 0, 10, "points", "Shipped 2. Works in game."),
    Rule("FarPointValue", MODE_SECTION, "Beyond the arc", 0, 10, "points", "Shipped 3. Works in game."),
)
RULE_BY_KEY = {r.key: r for r in RULES}
RULE_SECTIONS = (MATCH_SECTION, MODE_SECTION)

RULE_PRESETS = {
    "Shipped": {},
    "First to 21": {"MatchMaxScore": "21", "RoundTime": "900"},
    "Quick game (2:00)": {"RoundTime": "120"},
    "Threes count four": {"FarPointValue": "4"},
    "Streetball (1s and 2s, to 21)": {"NearPointValue": "1", "FarPointValue": "2",
                                      "MatchMaxScore": "21", "RoundTime": "900"},
}


def shipped_rules(original: bytes) -> dict[str, str]:
    """The packaged value of every rule, read from `DefaultGame.ini`."""
    ini = IniFile.parse(original)
    out = {}
    for rule in RULES:
        try:
            value = ini.values(rule.section).get(rule.key)
        except ConfigError:
            value = None
        if value is not None:
            out[rule.key] = value
    return out


def validate_rules(values: dict[str, str]) -> dict[str, str]:
    clean = {}
    for key, value in values.items():
        rule = RULE_BY_KEY.get(key)
        if rule is None:
            raise ConfigError(f"not a match rule: {key}")
        try:
            number = int(str(value).strip())
        except ValueError:
            raise ConfigError(f"{rule.label} must be a whole number, not {value!r}")
        if not rule.low <= number <= rule.high:
            raise ConfigError(f"{rule.label} must be between {rule.low} and {rule.high}")
        clean[key] = str(number)
    return clean


def _rewrite(target: Path, edit) -> None:
    try:
        ini = IniFile.parse(target.read_bytes()) if target.is_file() else IniFile("")
    except OSError as exc:
        raise ConfigError(f"could not read {target}: {exc}") from exc
    edit(ini)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".ini.tmp")
        tmp.write_bytes(ini.render())
        os.replace(tmp, target)
    except OSError as exc:
        raise ConfigError(f"could not write {target}: {exc}") from exc


def user_rules(path: Path | None = None) -> dict[str, str]:
    """The rule keys the user config layer currently sets."""
    target = Path(path) if path else user_config_path()
    try:
        ini = IniFile.parse(target.read_bytes())
    except OSError:
        return {}
    out = {}
    for section in RULE_SECTIONS:
        try:
            vals = ini.values(section)
        except ConfigError:
            continue
        out.update({k: v for k, v in vals.items()
                    if k in RULE_BY_KEY and RULE_BY_KEY[k].section == section})
    return out


def write_user_rules(values: dict[str, str], path: Path | None = None) -> Path:
    """Write only the changed rules, each under its own section.

    Both sections are rebuilt from scratch so dropping a rule back to shipped
    removes its key. Any camera section in the file is left alone.
    """
    clean = validate_rules(values)
    target = Path(path) if path else user_config_path()

    def edit(ini: IniFile):
        for section in RULE_SECTIONS:
            ini.drop_section(section, RULES_BANNER)
        if not any(line.strip() for line in ini.lines):
            ini.lines = []
        for section in RULE_SECTIONS:
            keys = {k: v for k, v in clean.items() if RULE_BY_KEY[k].section == section}
            if keys:
                ini.ensure_section(section, RULES_BANNER)
                ini.update(section, keys)
        if ini.lines and ini.lines[-1].strip():
            ini.lines.append("")

    _rewrite(target, edit)
    return target


def clear_user_rules(path: Path | None = None) -> bool:
    target = Path(path) if path else user_config_path()
    if not target.is_file() or not user_rules(target):
        return False
    _rewrite(target, lambda ini: [ini.drop_section(s, RULES_BANNER) for s in RULE_SECTIONS])
    return True



# --------------------------------------------------------------------------
# extended physics
# --------------------------------------------------------------------------
#
# Ball, basket and character keys in the packaged `DefaultGame.ini` that the
# slider tab does not reach. Only keys that change play are offered; socket
# names, network-sync thresholds and animation blend times are left alone.

PHYSICS_BANNER = (
    "; Written by NBA Playgrounds Mod Manager (physics). Remove this section, "
    "or use Restore in the app, to go back to the game's own physics."
)
BALL_SECTION = "/Script/NBAPlaygrounds.NBBall"
BASKET_SECTION = "/Script/NBAPlaygrounds.NBBasket"
CHARACTER_SECTION = "/Script/NBAPlaygrounds.NBCharacter"
PHYSICS_SECTIONS = (BALL_SECTION, BASKET_SECTION, CHARACTER_SECTION)


class Setting:
    def __init__(self, key, section, group, label, low, high, unit="", note=""):
        self.key, self.section, self.group, self.label = key, section, group, label
        self.low, self.high, self.unit, self.note = low, high, unit, note


def _b(key, label, low, high, unit="", note=""):
    return Setting(key, BALL_SECTION, "Ball", label, low, high, unit, note)


def _r(key, label, low, high, unit="", note=""):
    return Setting(key, BASKET_SECTION, "Rim and backboard", label, low, high, unit, note)


def _c(key, label, low, high, unit="", note=""):
    return Setting(key, CHARACTER_SECTION, "Players", label, low, high, unit, note)


PHYSICS = (
    _b("InitialThrowInParabolaHeight", "Tip-off height", 50, 5000, "cm"),
    _b("InitialThrowInFlyTime", "Tip-off flight time", 0.5, 10, "s"),
    _b("MaxLinearVelocity", "Top ball speed", 300, 6000, "cm/s"),
    _b("OkShotHoopRestitution", "Rim bounce on good shots", 0, 1.5, "",
       "How lively the ball comes off the rim when a shot is going in."),
    _b("NetRestitution", "Net bounce", 0, 1.5, "",
       "No visible difference in game between 0 and 1.5."),
    _b("MinRestitutionSpeed", "Rim bounce - slowest", 0, 2000, "cm/s"),
    _b("MaxRestitutionSpeed", "Rim bounce - fastest", 0, 3000, "cm/s"),
    _b("MaxOkShotSpeed", "Softest touch that still drops", 0, 2000, "cm/s",
       "A shot arriving slower than this can still roll in."),
    _b("MaxOkBankShotSpeed", "Bank shot - softest that drops", 0, 2000, "cm/s"),
    _b("ReboundMinHeight", "Lowest rebound height", 0, 1000, "cm"),
    _b("AfterDunkReboundForceScale", "Ball kick after a dunk", 0, 5, "x"),
    _b("AfterDunkReboundMaxForce", "Ball kick after a dunk - cap", 0, 5000),
    _b("AlleyOopAcceptDistance", "Alley-oop catch window", 0, 1000, "cm"),
    _b("FailedPassTime", "Bad pass flight time", 0.1, 5, "s"),
    _b("ValidGrabCandidateHorizontalDistance", "Loose ball grab reach", 0, 1000, "cm"),
    _r("ScoreHoopRadius", "Scoring hoop radius", 5, 60, "cm",
       "The ring a ball must pass through to count."),
    _r("HoopRadius", "Rim radius", 5, 60, "cm"),
    _r("CloseToHoopRadius", "Close-to-hoop area", 0, 1000, "cm"),
    _r("BankShotHeightDispersion", "Bank shot scatter", 0, 100, "cm"),
    _r("ReboundPullOffAreaRadius", "Rebound pull-off area", 0, 1000, "cm"),
    _c("DunkMinDistance", "Dunk - closest start", 0, 2000, "cm"),
    _c("DunkMaxDistance", "Dunk - farthest start", 0, 3000, "cm",
       "Raise it for dunks from further out."),
    _c("AlleyOopMaxDistance", "Alley-oop - farthest start", 0, 3000, "cm"),
    _c("AlleyOopMinFlyTime", "Alley-oop - shortest flight", 0, 3, "s"),
    _c("FingerRollAdjustDistance", "Finger roll reach", 0, 1000, "cm"),
    _c("MaxBlockDistance", "Block reach", 0, 2000, "cm"),
    _c("MaxGoalTendingAngle", "Goaltending angle", 0, 90, "deg"),
    _c("MaxReboundVelocityFactor", "Rebound jump speed", 0, 3, "x"),
    _c("DefaultYawSpeed", "Turn speed", 100, 5000, "deg/s"),
    _c("ThrowInForceTime", "Inbound time limit", 0.5, 10, "s"),
)
PHYSICS_BY_KEY = {s.key: s for s in PHYSICS}


def shipped_physics(original: bytes) -> dict[str, str]:
    ini = IniFile.parse(original)
    out = {}
    for s in PHYSICS:
        try:
            value = ini.values(s.section).get(s.key)
        except ConfigError:
            value = None
        if value is not None:
            out[s.key] = value
    return out


def validate_physics(values: dict[str, str]) -> dict[str, str]:
    clean = {}
    for key, value in values.items():
        s = PHYSICS_BY_KEY.get(key)
        if s is None:
            raise ConfigError(f"not a physics setting: {key}")
        try:
            number = float(str(value).strip())
        except ValueError:
            raise ConfigError(f"{s.label} must be a number, not {value!r}")
        if not s.low <= number <= s.high:
            raise ConfigError(f"{s.label} must be between {s.low} and {s.high}")
        clean[key] = f"{number:g}"
    return clean


def user_physics(path: Path | None = None) -> dict[str, str]:
    target = Path(path) if path else user_config_path()
    try:
        ini = IniFile.parse(target.read_bytes())
    except OSError:
        return {}
    out = {}
    for section in PHYSICS_SECTIONS:
        try:
            vals = ini.values(section)
        except ConfigError:
            continue
        out.update({k: v for k, v in vals.items()
                    if k in PHYSICS_BY_KEY and PHYSICS_BY_KEY[k].section == section})
    return out


def write_user_physics(values: dict[str, str], path: Path | None = None) -> Path:
    clean = validate_physics(values)
    target = Path(path) if path else user_config_path()

    def edit(ini: IniFile):
        for section in PHYSICS_SECTIONS:
            ini.drop_section(section, PHYSICS_BANNER)
        if not any(line.strip() for line in ini.lines):
            ini.lines = []
        for section in PHYSICS_SECTIONS:
            keys = {k: v for k, v in clean.items() if PHYSICS_BY_KEY[k].section == section}
            if keys:
                ini.ensure_section(section, PHYSICS_BANNER)
                ini.update(section, keys)
        if ini.lines and ini.lines[-1].strip():
            ini.lines.append("")

    _rewrite(target, edit)
    return target


def clear_user_physics(path: Path | None = None) -> bool:
    target = Path(path) if path else user_config_path()
    if not target.is_file() or not user_physics(target):
        return False
    _rewrite(target, lambda ini: [ini.drop_section(s, PHYSICS_BANNER) for s in PHYSICS_SECTIONS])
    return True
