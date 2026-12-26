"""Real Player % for both games: shots go in by rating, with no shot meter.

A shot is a hold and a release. Each shot animation in a player's parameters
says when the hold ends (`MaxTime`, 0.7 s), where the good moment is (`OkTime`,
0.45 s) and how far from it still counts (`OkAmplitude`: 0.01-0.03 s for jump
shots from range, 0.2 for dunks). A release inside that window is "CORRECT
TIMING" and the game then rolls a dice against the player's own chance; one
outside it just misses. So the window is made nearly the whole hold, and the
dice decides. Three things are written:

* `OkTime` and `OkAmplitude` of every jump shot, layup and dunk, in the default
  parameters and in each player who brings his own animations. Alley-oops keep
  their timing: it is tied to the pass.
* `PerfectShotThreshold`, next to nothing, so a lucky release is not a perfect.
* The match screen's shot meter is hidden. The Three-Point Contest has its own
  screen and its own timing (`ThreePointContestShot*`); both stay as shipped.

The window stops just short of both ends on purpose. The CPU shoots with the
same animations, and `AIMinScoreProbabilityMultiplier` is 1.0, which suggests
that its misses are badly timed releases: it needs somewhere to put them.

Not certain, because the code of both games is encrypted on disk and was not
read: that `OkAmplitude` counts to each side (the shipped alley-oops that
cannot be mistimed have it equal to `MaxTime`, which only covers the hold that
way), what the CPU does with the wider window, and how the chance is worked
out. If good releases still miss early and late, double `OK_AMPLITUDE`.

Everything is layered over the assets `read` returns, so run it last. Nothing
is kept anywhere else: without this step the files are the shipped ones.
"""

from __future__ import annotations

import re
import struct
from typing import Callable, Iterable

from . import campaign, pg2gameplay as gp, roster, sliders, upackage

OK_TIME = 0.35                      # the middle of the 0.7 s hold
OK_AMPLITUDE = 0.33                 # to each side: 0.02 s to 0.68 s
PERFECT = {"PerfectShotThreshold": 0.0001}
WINDOW = {"OkTime": OK_TIME, "OkAmplitude": OK_AMPLITUDE}
HOLD = 0.7                          # the only `MaxTime` these lists use

_LIST = re.compile(r"(Legendary)?(Shoot|FingerRoll|Dunk)Variations")
HIDDEN = "ESlateVisibility::Collapsed"

PG1_PLAYERS = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
PG1_SCREEN = "NBAPlaygrounds/Content/UI/HUD/Hud_screen.uasset"
PG2_PLAYERS = "Characters/Blueprints/Parameters/"
PG2_SCREEN = "UI/HUD/NBA2/BPHUDScreen"
PG2_METER = "BPHUDCircularShotMeter_C"


class RealPlayerError(ValueError):
    pass


# --------------------------------------------------------------------- PG1

def _default_object(package: upackage.Package) -> int:
    for i, export in enumerate(package.exports):
        if package.name_text(export.object_name[0]).startswith("Default__"):
            return i
    raise RealPlayerError("this package has no class defaults")


def _pg1_player(data: bytes) -> bytes:
    package = upackage.read_package(data)
    names = package.name_list()
    if "OkAmplitude" not in names:      # he shoots with the default animations
        return data
    index = _default_object(package)
    blob = package.export_blobs[index]
    out = bytearray(blob)
    for prop in roster.walk_properties(blob, names, 0) or []:
        if prop.type != "ArrayProperty" or not _LIST.fullmatch(prop.name):
            continue
        for shot in campaign._elements(blob, names, prop, prop.name):
            for field in shot:
                if field.name in WINDOW and field.type == "FloatProperty":
                    struct.pack_into("<f", out, field.value_at, WINDOW[field.name])
    package.set_export_blob(index, bytes(out))
    return package.to_bytes()


def _pg1_perfect(data: bytes) -> bytes:
    package = upackage.read_package(data)
    index = sliders._export_index(package, "Default__NBDefaultContent_C")
    blob = package.export_blobs[index]
    out = bytearray(blob)
    props = {p.name: p for p in roster.walk_properties(blob, package.name_list(), 0) or []}
    for name, value in PERFECT.items():
        if name not in props:
            raise RealPlayerError(f"NBDefaultContent has no {name}")
        struct.pack_into("<f", out, props[name].value_at, value)
    package.set_export_blob(index, bytes(out))
    return package.to_bytes()


def _pg1_meter(data: bytes) -> bytes:
    """The match screen with its `ShootBar` widget collapsed."""
    package = upackage.read_package(data)
    names = package.name_list()
    done = False
    for i, export in enumerate(package.exports):
        if package.name_text(export.object_name[0]) != "ShootBar":
            continue
        blob = package.export_blobs[i]
        prop = next((p for p in roster.walk_properties(blob, names, 0) or []
                     if p.name == "Visibility"), None)
        if prop is None:                # the variable of the same name
            continue
        package.set_export_blob(i, blob[:prop.value_at] + struct.pack("<ii", *package.fname(HIDDEN))
                                + blob[prop.value_at + 8:])
        done = True
    if not done:
        raise RealPlayerError("the match screen has no shot meter to hide")
    return package.to_bytes()


def is_pg1_asset(asset: str) -> bool:
    return asset.startswith(PG1_PLAYERS) or asset in (sliders.DEFAULT_CONTENT_ASSET, PG1_SCREEN)


def build_pg1(read: Callable[[str], bytes], names: Iterable[str]) -> dict[str, bytes]:
    """{asset path: bytes} of what changes. `names` is every asset there is,
    added players included; only the player parameters among them are read."""
    steps = {a: _pg1_player for a in names
             if a.startswith(PG1_PLAYERS) and a.endswith(".uasset")}
    steps[sliders.DEFAULT_CONTENT_ASSET] = _pg1_perfect
    steps[PG1_SCREEN] = _pg1_meter
    built = {}
    for asset, step in steps.items():
        data = read(asset)
        new = step(data)
        if new != data:
            built[asset] = new
    return built


# --------------------------------------------------------------------- PG2

def _pg2_player(pair: gp.Pair) -> gp.Pair:
    if b"OkAmplitude\0" not in pair[0]:
        return pair
    asset = gp.Asset(pair)
    index = asset.index_of("")
    for prop in asset.props(index).items:
        if prop.type != "ArrayProperty" or not _LIST.fullmatch(prop.name):
            continue
        for k in range(len(prop.value.items)):
            for name, value in WINDOW.items():
                asset.put(index, f"{prop.name}[{k}].{name}", value)
    return asset.build()


def _pg2_perfect(pair: gp.Pair) -> gp.Pair:
    asset = gp.Asset(pair)
    index = asset.index_of("")
    for name, value in PERFECT.items():
        asset.put(index, name, value, "FloatProperty")
    return asset.build()


def _pg2_meter(pair: gp.Pair) -> gp.Pair:
    """The match screen with everything inside its shot meter collapsed.

    The game shows, hides and moves the meter itself, so its own visibility
    would be overwritten. The unnamed panel inside it is nobody's.
    """
    asset = gp.Asset(pair)
    package = asset.package
    exports = package.exports
    done = False
    for i in range(len(exports)):
        if package.class_of(i) != "CanvasPanel" or package.export_name(i) != "CanvasPanel_2":
            continue
        tree = exports[i].outer_index - 1
        meter = exports[tree].outer_index - 1 if tree >= 0 else -1
        if meter < 0 or package.class_of(meter) != PG2_METER:
            continue
        asset.props(i).set("Visibility", HIDDEN, type="EnumProperty", inner="ESlateVisibility")
        asset._dirty.add(i)
        done = True
    if not done:
        raise RealPlayerError("the match screen has no shot meter to hide")
    return asset.build()


def build_pg2(read: gp.Reader, names: Iterable[str]) -> dict[str, gp.Pair]:
    """{content path: (uasset, uexp)} of what changes. `names` is every content
    path there is, with or without extension, added players included."""
    steps = {n.removesuffix(".uasset"): _pg2_player for n in names
             if n.startswith(PG2_PLAYERS) and not n.endswith((".uexp", ".ubulk"))}
    steps[gp.GAMEPLAY_ASSET] = _pg2_perfect
    steps[PG2_SCREEN] = _pg2_meter
    built = {}
    for path, step in steps.items():
        pair = read(path)
        new = step(pair)
        if new != pair:
            built[path] = new
    return built
