"""The Camera page, driven the way a user drives it.

Builds the real page against the real install with a stand-in host app, then
loads presets, edits fields and applies and restores through the widgets. The
one thing it must never do is disturb the player's own `Game.ini`, so it points
the config layer at a scratch folder for the duration.

Needs a desktop session (it creates a hidden Tk window). Run:
    python tests/test_ui_camera.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import tkinter as tk
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nbapg import gameconfig, gamepath, modmanager

from test_ui_campaign import FakeApp

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZCameraTest_P.pak"
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root_path = gamepath.resolve_game_root()
    if root_path is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2

    # The camera lives in the player's own config, not the mod pak, so the
    # whole run is pointed at a scratch LOCALAPPDATA before anything is read.
    scratch = tempfile.mkdtemp(prefix="nbapg-camera-")
    os.environ["LOCALAPPDATA"] = scratch
    game_ini = gameconfig.user_config_path()
    print(f"game root:  {root_path}")
    print(f"scratch ini: {game_ini}")

    # A scratch store must never meet the real pak: it looks like an orphan.
    mm = modmanager.ModManager(root_path, pak_name=TEST_PAK)

    try:
        window = tk.Tk()
    except tk.TclError as exc:
        print(f"no desktop session available: {exc}")
        return 2
    window.withdraw()

    from ui import camera as ui_camera

    app = FakeApp(mm)
    page = ui_camera.CameraPage(window, app)

    try:
        # ------------------------------------------------------------ load
        print("\nloading")
        page.load()
        check("no errors while loading", not app.errors and not app.worker.errors,
              "; ".join(app.worker.errors))
        check("the page loaded", page.loaded)
        # Every key the game ships gets a row. The three the class reflects but
        # the shipped block never sets have no value to show beside them, so
        # they are writable without being drawn.
        shipped_keys = [k for k in gameconfig.CAMERA_KEYS
                        if k not in gameconfig.EXTRA_CAMERA_KEYS]
        check("a row for every shipped camera key",
              len(page.rows) == len(shipped_keys), f"{len(page.rows)} rows")
        check("the extra keys are writable but not drawn",
              all(k in gameconfig.CAMERA_KEYS and k not in page.rows
                  for k in gameconfig.EXTRA_CAMERA_KEYS))
        check("it opens on Broadcast", page.preset_var.get() == gameconfig.BROADCAST,
              page.preset_var.get())
        check("and says the camera is stock",
              page.state_var.get() == "Stock camera", page.state_var.get())
        check("it says where the settings go",
              "Game.ini" in page.where_var.get()
              and "Restore All" in page.where_var.get())

        # --------------------------------------------------------- widgets
        print("\nfields follow the value's shape")
        check("a number gets one field", page.rows["FieldOfView"].kind == "number")
        check("a rotation gets one field per axis",
              page.rows["Rotation"].kind == "vector"
              and page.rows["Rotation"].names == ["X", "Y", "Z"])
        check("a True/False gets a tick", page.rows["bEnableCameraLag"].kind == "bool")
        check("the shipped field of view is shown",
              page.rows["FieldOfView"].read() == "30",
              page.rows["FieldOfView"].read())
        check("the shipped rotation reads back unchanged",
              page.rows["Rotation"].read() == page.shipped["Rotation"],
              page.rows["Rotation"].read())

        # --------------------------------------------------------- presets
        print("\npresets")
        check("three presets plus Custom",
              list(page.preset_box.cget("values"))
              == [gameconfig.BROADCAST, gameconfig.ARCADE, gameconfig.DRIVE,
                  gameconfig.CUSTOM],
              str(list(page.preset_box.cget("values"))))
        page.preset_var.set(gameconfig.ARCADE)
        page._load_preset()
        check("Arcade loads the developers' own values",
              page.values["FieldOfView"] == "35"
              and page.values["HeightOffset"] == "164"
              and page.values["SideTeamOffset"] == "100")
        check("the fields show it", page.rows["FieldOfView"].read() == "35")
        check("changed keys are marked",
              str(page.rows["FieldOfView"].label.cget("foreground"))
              == ui_camera.CHANGED_COLOUR)
        check("unchanged keys are not",
              str(page.rows["XSpeed"].label.cget("foreground")) == "")
        check("the state line counts them",
              "6 setting(s) changed" in page.state_var.get(), page.state_var.get())
        check("Drive is labelled an experiment",
              "experiment" in gameconfig.PRESET_BLURBS[gameconfig.DRIVE])

        # ---------------------------------------------------------- typing
        print("\nediting by hand")
        page.rows["FieldOfView"].vars[0].set("48")
        check("a typed number reaches the model", page.values["FieldOfView"] == "48")
        check("typing moves the preset to Custom",
              page.preset_var.get() == gameconfig.CUSTOM, page.preset_var.get())
        page.rows["Rotation"].vars[0].set("-25")
        check("a vector is reassembled from its parts",
              page.values["Rotation"] == "(X=-25,Y=-90,Z=0)", page.values["Rotation"])
        page.rows["FieldOfView"].reset()
        check("reset puts the shipped value back",
              page.values["FieldOfView"] == "30"
              and page.rows["FieldOfView"].read() == "30")

        # ----------------------------------------------------------- apply
        print("\napply and restore")
        page.preset_var.set(gameconfig.ARCADE)
        page._load_preset()
        page._apply()
        check("apply reported no error", not app.errors and not app.worker.errors,
              "; ".join(app.worker.errors))
        check("the config file was written", game_ini.is_file())
        written = gameconfig.user_camera(game_ini)
        check("only the changed keys are written",
              set(written) == set(gameconfig.ARCADE_CAMERA), str(sorted(written)))
        check("the manager reads the new camera back",
              mm.effective_camera()["FieldOfView"] == "35")
        check("the state line says applied",
              "applied" in page.state_var.get()
              and "not applied" not in page.state_var.get(), page.state_var.get())

        # A fresh page must recognise what is installed.
        second = ui_camera.CameraPage(window, FakeApp(mm))
        second.load()
        check("a fresh page names the installed preset",
              second.preset_var.get() == gameconfig.ARCADE, second.preset_var.get())

        # Applying the shipped camera is the same as having none.
        page.preset_var.set(gameconfig.BROADCAST)
        page._load_preset()
        page._apply()
        check("applying the stock camera removes the override",
              not gameconfig.user_camera(game_ini))
        check("and the page says so", page.state_var.get() == "Stock camera",
              page.state_var.get())

        page.preset_var.set(gameconfig.DRIVE)
        page._load_preset()
        page._apply()
        written = gameconfig.user_camera(game_ini)
        check("Drive writes its keys",
              written.get("Rotation") == "(X=-30,Y=180,Z=0)", str(written.get("Rotation")))
        # The offsets that pan the shipped sideline camera sideways dolly this
        # one straight at the play, which is what made it appear to zoom in on
        # a change of possession. They have to reach the file as zero.
        check("Drive zeroes the offsets that would dolly it",
              all(written.get(key) == "0" for key in
                  ("SideTeamOffset", "CameraLagSideOffset", "OtherSideX")),
              str({k: written.get(k) for k in
                   ("SideTeamOffset", "CameraLagSideOffset", "OtherSideX")}))
        # Tried both ways in game; both still docked the camera before the tip
        # off, and off framed better otherwise, so Drive leaves it at shipped.
        check("Drive leaves the soft limits at the shipped value",
              "UseLimits" not in written, str(written.get("UseLimits")))
        # The threshold that decides whether the camera updates its transform at
        # all. At the shipped 0.95 nothing moves coherently enough before a tip
        # off to pass it, so the camera keeps its initial pose until the players
        # break - which head-on reads as being stuck zoomed in.
        check("Drive loosens the move-dot threshold",
              float(written["MoveDotRequiredToUpdateCameraTrans"])
              < float(gameconfig.read_camera(mm.config_original())
                      ["MoveDotRequiredToUpdateCameraTrans"]),
              written["MoveDotRequiredToUpdateCameraTrans"])
        # Camera lag trails the target along the view axis here, so slack that
        # is a soft pan from the sideline is a zoom pump head-on: the leash has
        # to be shorter than the shipped one, not longer.
        stock_lag = float(gameconfig.read_camera(mm.config_original())
                          ["CameraLagMaxDistance"])
        check("Drive shortens the camera lag rather than lengthening it",
              float(written["CameraLagMaxDistance"]) < stock_lag,
              f"{written['CameraLagMaxDistance']} vs {stock_lag:g}")
        # Widening these let the camera leave the court and finish inside the
        # concrete on a made basket. They are a safety volume, not a framing
        # control, and Drive has no business touching them.
        check("Drive leaves the bounds and XSpeed alone",
              not ({"BoundsMin", "BoundsMax", "XSpeed"} & set(written)),
              str(sorted(written)))
        page._restore()
        check("restore clears the section", not gameconfig.user_camera(game_ini))
        check("and the page is back to Broadcast",
              page.preset_var.get() == gameconfig.BROADCAST
              and page.values == page.shipped)

        # ------------------------------------------------- other people's keys
        print("\nsomeone else's config")
        game_ini.write_text("[/Script/Engine.GameSession]\nMaxPlayers=4\n",
                            encoding="utf-8")
        page.preset_var.set(gameconfig.ARCADE)
        page._load_preset()
        page._apply()
        text = game_ini.read_text(encoding="utf-8")
        check("a section we did not write survives", "MaxPlayers=4" in text)
        page._restore()
        check("and is still there after a restore",
              "MaxPlayers=4" in game_ini.read_text(encoding="utf-8"))
    finally:
        try:
            gameconfig.clear_user_camera(game_ini)
        except Exception:
            pass
        window.destroy()

    check("the mod pak was never touched",
          mm.mod_count == 0 and not mm.mod_pak_path.exists())

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
