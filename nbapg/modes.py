"""Game modes - one-click bundles of match rules, sliders and camera.

A mode names, for each of the three, what to do with it:

    rules    dict of rule keys (see `gameconfig.RULES`); {} means shipped rules
    sliders  a slider preset name ("Rookie" .. "Hall of Fame"), "Shipped" to
             restore the stock sliders, or None to leave them as they are
    camera   a camera preset name ("Broadcast", "Arcade (NBA JAM)", ...), or
             None to leave it as it is

Modes are plain JSON so they can be saved and shared (`*.pgmode`). Only the
point values among the rules are known to apply in an exhibition - Match
Options picks the time and target score there - so the built-in modes use
those, and say so.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import gameconfig, sliders

FILE_SUFFIX = ".pgmode"
FORMAT = 1
SHIPPED = "Shipped"


class ModeError(ValueError):
    pass


@dataclass
class Mode:
    name: str
    blurb: str = ""
    rules: dict = field(default_factory=dict)
    sliders: str | None = None
    camera: str | None = None

    def validate(self) -> "Mode":
        if not self.name.strip():
            raise ModeError("a mode needs a name")
        try:
            self.rules = gameconfig.validate_rules(self.rules)
        except gameconfig.ConfigError as exc:
            raise ModeError(str(exc)) from exc
        if self.sliders not in (None, SHIPPED, *sliders.PRESET_NAMES):
            raise ModeError(f"unknown slider preset {self.sliders!r}")
        cameras = (gameconfig.BROADCAST, gameconfig.ARCADE, gameconfig.DRIVE)
        if self.camera not in (None, *cameras):
            raise ModeError(f"unknown camera preset {self.camera!r}")
        return self

    def describe(self) -> list[str]:
        """One line per part, for the page."""
        labels = {r.key: r.label for r in gameconfig.RULES}
        rules = ", ".join(f"{labels[k]} {v}" for k, v in self.rules.items())
        return [
            f"Rules: {rules or 'shipped'}",
            f"CPU sliders: {self.sliders or 'unchanged'}",
            f"Camera: {self.camera or 'unchanged'}",
        ]


BUILT_IN = [
    Mode(SHIPPED, "Everything back to how the game ships: rules, CPU sliders "
         "and camera.", {}, SHIPPED, gameconfig.BROADCAST),
    Mode("Arcade chaos", "The developers' NBA JAM camera with an easy CPU, "
         "and threes worth four.", {"FarPointValue": "4"}, "Rookie",
         gameconfig.ARCADE),
    Mode("Threes count four", "Only the three-pointer changes: worth 4.",
         {"FarPointValue": "4"}, None, None),
    Mode("Streetball", "Ones and twos, like a pickup game. Pick a target score "
         "in Match Options (20 is the classic).",
         {"NearPointValue": "1", "FarPointValue": "2"}, None, None),
    Mode("Simulation", "Shipped scoring and camera against the toughest CPU "
         "(Hall of Fame sliders).", {}, "Hall of Fame", gameconfig.BROADCAST),
]
BY_NAME = {m.name: m for m in BUILT_IN}


def to_json(mode: Mode) -> str:
    return json.dumps({"format": FORMAT, **asdict(mode)}, indent=2)


def from_json(text: str) -> Mode:
    try:
        blob = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ModeError(f"not a mode file: {exc}") from exc
    if not isinstance(blob, dict) or blob.get("format") != FORMAT:
        raise ModeError("not a mode file, or from a newer version of the app")
    return Mode(str(blob.get("name", "")), str(blob.get("blurb", "")),
                dict(blob.get("rules") or {}), blob.get("sliders"),
                blob.get("camera")).validate()


def save(mode: Mode, path: str | Path) -> Path:
    path = Path(path)
    path.write_text(to_json(mode.validate()), encoding="utf-8")
    return path


def load(path: str | Path) -> Mode:
    return from_json(Path(path).read_text(encoding="utf-8"))
