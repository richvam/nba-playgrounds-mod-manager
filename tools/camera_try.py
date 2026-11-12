"""Write a camera straight into the user `Game.ini`, without the app.

Three sessions in a row the footage came back showing the *old* camera, because
the Mod Manager was still running with the previous `gameconfig.py` loaded and
"Apply to Game" wrote what that stale module held. This bypasses the app
entirely: it imports the presets fresh every run and prints back what it wrote,
so what is on disk is never in doubt.

    python tools/camera_try.py status          # what the game will read
    python tools/camera_try.py drive           # the tuned Drive preset
    python tools/camera_try.py drive --draw-limits
    python tools/camera_try.py drive MoveDotRequiredToUpdateCameraTrans=0.95
    python tools/camera_try.py drive StopAndYawMinMaxDistance=(X=1500.0,Y=2000.0)
    python tools/camera_try.py yaw 90          # the MaxYaw experiment
    python tools/camera_try.py restore

Any `Key=Value` argument overrides that key on top of the preset, which is how
a one-variable A/B gets run without editing the presets: write one, look at it,
write the other, look again. `UseLimits` was settled that way - both values
still docked the camera before the tip-off, which is what ruled it out.

`--draw-limits` and `yaw` are experiments against three properties the class
reflects but the shipped config never sets; see `EXTRA_CAMERA_KEYS` in
`nbapg/gameconfig.py` for where they came from. Neither is known to be
config-loadable - that is the thing being tested.

Restart the game after writing: the camera is read once at load.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nbapg import gameconfig, gamepath, modmanager


def _presets() -> dict[str, dict[str, str]]:
    root = gamepath.resolve_game_root()
    if root is None:
        raise SystemExit("NBA Playgrounds not found.")
    return gameconfig.camera_presets(modmanager.ModManager(root).config_original())


def _show(path: Path) -> None:
    values = gameconfig.user_camera(path)
    print(f"\n{path}")
    if not values:
        print("  no override - the game reads its own camera")
        return
    for key, value in values.items():
        print(f"  {key} = {value}")


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--") and "=" not in a]
    flags = {a for a in argv if a.startswith("--")}
    overrides = dict(a.split("=", 1) for a in argv
                     if "=" in a and not a.startswith("--"))
    command = args[0] if args else "status"
    path = gameconfig.user_config_path()

    if command == "status":
        _show(path)
        return 0

    if command == "restore":
        print("removed" if gameconfig.clear_user_camera(path) else "nothing to remove")
        _show(path)
        return 0

    presets = _presets()
    shipped = presets[gameconfig.BROADCAST]

    if command == "yaw":
        # The only rotation lever the class has. `Rotation` is static and
        # nothing rotates the camera by possession, so a wide `MaxYaw` is the
        # closest thing to a camera that turns to follow the ball.
        if len(args) < 2:
            raise SystemExit("yaw needs an angle, e.g. `yaw 90`")
        values = dict(presets[gameconfig.DRIVE])
        values["MaxYaw"] = args[1]
        values["MaxYawSpeed"] = "90"
        label = f"Drive with MaxYaw={args[1]}"
    else:
        names = {"broadcast": gameconfig.BROADCAST, "arcade": gameconfig.ARCADE,
                 "drive": gameconfig.DRIVE}
        if command not in names:
            raise SystemExit(f"unknown camera '{command}' "
                             f"({', '.join(sorted(names))}, yaw, status, restore)")
        values = dict(presets[names[command]])
        label = names[command]

    if "--draw-limits" in flags:
        values["DrawLimits"] = "True"
    if overrides:
        unknown = [k for k in overrides if k not in gameconfig.CAMERA_KEYS]
        if unknown:
            raise SystemExit(f"not camera settings: {', '.join(unknown)}")
        values.update(overrides)
        label += " with " + ", ".join(f"{k}={v}" for k, v in overrides.items())

    changed = {k: v for k, v in values.items() if v != shipped.get(k)}
    if not changed:
        gameconfig.clear_user_camera(path)
        print(f"{label} is the game's own camera; the override was removed.")
        _show(path)
        return 0

    gameconfig.write_user_camera(changed, path)
    print(f"wrote {label} - {len(changed)} key(s) changed from the shipped camera")
    _show(path)
    print("\nRestart the game to see it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
