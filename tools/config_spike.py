"""The config-delivery spike: how does a change to a config key reach the game?

Everything the manager ships today is a `.uasset`. The camera and the match
rules are not - they are keys in `NBAPlaygrounds/Config/DefaultGame.ini` - and
which delivery route a cooked build honours could not be settled by decoding
bytes. This installs the smallest unmistakable change, a 60 degree field of
view in place of the shipped 30, and takes it out again.

    python tools/config_spike.py install        # the user Game.ini layer
    python tools/config_spike.py install --pak  # the override pak (does NOT work)
    python tools/config_spike.py status
    python tools/config_spike.py restore

Result so far: `--pak` was tried first and the camera did not change, so a
cooked build ignores an overridden `DefaultGame.ini` from a later pak. The
default route is the user config layer, which UE4 merges over the packaged
file. It is a file in the player's own Saved folder, alongside the save game.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gameconfig, gamepath, modmanager


def show(mm: modmanager.ModManager) -> None:
    values = mm.effective_camera()
    user = mm.user_camera()
    print(f"user Game.ini:   {mm.user_camera_path()}")
    print(f"  overrides      {', '.join(f'{k}={v}' for k, v in user.items()) or 'nothing'}")
    print(f"pak DefaultGame: {'overridden' if mm.config_modded() else 'shipped'}")
    print(f"effective camera FieldOfView={values.get('FieldOfView')} "
          f"Rotation={values.get('Rotation')}")
    print(f"mod pak:         {mm.mod_pak_path.name}"
          f"{'' if mm.mod_pak_path.exists() else ' (not installed)'}, "
          f"{mm.mod_count} mod(s)")


def main(argv: list[str]) -> int:
    args = [a for a in argv[1:] if not a.startswith("-")]
    via_pak = "--pak" in argv
    action = (args[0] if args else "status").lower()
    if action not in {"install", "restore", "status"}:
        print(__doc__)
        return 2

    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found.")
        return 2
    mm = modmanager.ModManager(root)

    if action == "install":
        if via_pak:
            mm.camera_spike()
            print("Installed FieldOfView=60 as a pak override.")
            print("This route was already tested and did not work; expect no change.\n")
        else:
            path = mm.user_camera_spike()
            print(f"Installed FieldOfView=60 in {path}.\n")
        show(mm)
        print("\nNow launch the game and start any match.")
        print("  camera visibly wider -> this route works; camera presets and")
        print("                          rules sliders are unblocked.")
        print("  camera unchanged     -> this route does not reach the game.")
        print("\nAfterwards: python tools/config_spike.py restore")
        return 0

    if action == "restore":
        removed = []
        if mm.restore_user_camera():
            removed.append("the user Game.ini section")
        if mm.config_modded():
            mm.restore_config()
            removed.append("the pak override")
        print(f"Removed {' and '.join(removed) if removed else 'nothing'}.\n")

    show(mm)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
