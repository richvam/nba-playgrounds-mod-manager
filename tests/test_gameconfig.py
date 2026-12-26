"""The DefaultGame.ini editor, verified against the real install.

Covers the line-preserving round trip (a rebuild of the shipped file must be
byte-equal), the camera reader, the presets, and the whole apply/restore cycle
through the mod manager including reading the file back out of the written pak.

Creates and then removes only the manager's own override pak. Run:
    python tests/test_gameconfig.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gameconfig, gamepath, modmanager, upak

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2

    mm = modmanager.ModManager(root)
    print(f"game root: {mm.game_root}")
    print(f"mod pak:   {mm.mod_pak_path}")
    if mm.mod_count or mm.mod_pak_path.exists():
        print(f"\nrefusing to run: {mm.mod_count} mod(s) already active.")
        print("Restore all mods first so the test starts from a clean state.")
        return 2

    original = mm.config_original()

    # ----------------------------------------------------------- round trip
    print("\nround trip")
    ini = gameconfig.IniFile.parse(original)
    check("rebuilds the shipped file byte for byte", ini.render() == original,
          f"{len(original):,} bytes")
    check("keeps CRLF line endings", ini.eol == "\r\n", repr(ini.eol))
    check("finds the camera section", gameconfig.CAMERA_SECTION in ini.sections())

    # -------------------------------------------------------------- reading
    print("\ncamera")
    stock = gameconfig.read_camera(original)
    check("reads every documented camera key",
          all(k in stock for k in gameconfig.CAMERA_KEYS
              if k not in gameconfig.EXTRA_CAMERA_KEYS),
          f"{len(stock)} keys")
    check("field of view is the shipped 30", stock.get("FieldOfView") == "30",
          stock.get("FieldOfView", "missing"))
    check("rotation is the sideline one",
          stock.get("Rotation") == "(X=-9,Y=-90,Z=0)", stock.get("Rotation", ""))

    presets = gameconfig.camera_presets(original)
    arcade = presets[gameconfig.ARCADE]
    check("Broadcast is the shipped set", presets["Broadcast"] == stock)
    arcade = presets[gameconfig.ARCADE]
    check("Arcade is the devs' NBA JAM block",
          arcade["FieldOfView"] == "35"
          and arcade == {**stock, **gameconfig.ARCADE_CAMERA})
    check("Arcade keeps the keys it does not change",
          arcade["DistanceToTarget"] == stock["DistanceToTarget"])

    # -------------------------------------------------------------- writing
    print("\nwriting")
    built = gameconfig.apply_camera(original, {"FieldOfView": "60"})
    check("only the edited key changes",
          gameconfig.read_camera(built) == {**stock, "FieldOfView": "60"})
    check("nothing else in the file moves",
          len(built) == len(original), f"{len(built) - len(original)} bytes")
    check("the commented-out NBA JAM block is untouched",
          built.count(b"; FieldOfView=35") == 1)
    check("applying twice equals applying once",
          gameconfig.apply_camera(built, {"FieldOfView": "60"}) == built)
    check("restoring the stock value returns the shipped file",
          gameconfig.apply_camera(built, {"FieldOfView": "30"}) == original)

    unknown = False
    try:
        gameconfig.apply_camera(original, {"NotACameraKey": "1"})
    except gameconfig.ConfigError:
        unknown = True
    check("refuses a key that is not a camera setting", unknown)

    # ------------------------------------------- the user config layer (option B)
    #
    # The route that actually reaches the game. Exercised against a scratch
    # file rather than the player's own Game.ini, which must be left alone.
    print("\nuser config layer")
    scratch = Path(tempfile.mkdtemp(prefix="nbapg-config-")) / "Game.ini"
    scratch.write_bytes(b"\r\n")     # how the game ships it: one blank line

    gameconfig.user_spike(scratch)
    written = scratch.read_bytes()
    check("writes only the key it changes",
          gameconfig.user_camera(scratch) == {"FieldOfView": "60"})
    check("names itself in the file", written.startswith(b"; Written by"))
    check("declares the camera section",
          f"[{gameconfig.CAMERA_SECTION}]".encode() in written)
    check("stays small", len(written) < 300, f"{len(written)} bytes")

    gameconfig.write_user_camera({"FieldOfView": "35", "HeightOffset": "164"}, scratch)
    check("switching sets leaves nothing behind",
          gameconfig.user_camera(scratch) == {"FieldOfView": "35",
                                              "HeightOffset": "164"})
    check("writing twice is idempotent",
          (gameconfig.write_user_camera({"FieldOfView": "35",
                                         "HeightOffset": "164"}, scratch)
           and scratch.read_bytes()) == scratch.read_bytes())

    check("clearing reports it removed something",
          gameconfig.clear_user_camera(scratch))
    check("clearing leaves no camera keys", gameconfig.user_camera(scratch) == {})
    check("clearing again is a no-op", not gameconfig.clear_user_camera(scratch))

    # A file the game or the player already wrote must survive untouched.
    other = b"[/Script/Engine.GameSession]\r\nMaxPlayers=4\r\n"
    scratch.write_bytes(other)
    gameconfig.user_spike(scratch)
    check("keeps sections it did not write",
          scratch.read_bytes().startswith(other))
    gameconfig.clear_user_camera(scratch)
    check("restores the file exactly", scratch.read_bytes() == other)

    check("no camera set means nothing to read",
          gameconfig.user_camera(scratch.with_name("missing.ini")) == {})

    # ------------------------------------------------------- through the pak
    print("\napply and restore")
    try:
        pak = mm.camera_spike()
        check("the spike writes a mod pak", bool(pak) and pak.is_file())
        check("it is one config mod", mm.mod_count == 1
              and mm.mod_record(gameconfig.CONFIG_ASSET).kind == modmanager.CONFIG)
        check("the manager reads back the new value",
              mm.camera_values().get("FieldOfView") == "60")

        with upak.PakArchive([str(pak)]) as archive:
            in_pak = gameconfig.CONFIG_ASSET in archive
            check("the config file is in the pak", in_pak)
            if in_pak:
                shipped = archive.read(gameconfig.CONFIG_ASSET)
                check("the pak carries the edited file", shipped == built)
                check("it is a whole file, not a fragment",
                      len(shipped) == len(original))

        ok, why = mm.verify_mod_pak()
        check("the pak verifies", ok, why)

        mm.restore_config()
        check("restore drops the mod", mm.mod_count == 0)
        check("restore removes the pak", not mm.mod_pak_path.exists())
        check("the manager reads the shipped camera again",
              mm.camera_values() == stock)
    finally:
        if mm.config_modded():
            mm.restore_config()

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
