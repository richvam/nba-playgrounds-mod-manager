"""Match rules written to the user Game.ini.

    python tests/test_rules.py

Works on a temporary Game.ini only; the shipped-values check reads the game's
DefaultGame.ini when an install is found and is skipped otherwise.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nbapg import gameconfig as g, gamepath  # noqa: E402

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        ini = Path(tmp) / "Game.ini"
        ini.write_bytes(b"[/Script/NBAPlaygrounds.NBSideCamera]\r\nFieldOfView=70\r\n")

        g.write_user_rules({"RoundTime": "120", "FarPointValue": "4"}, ini)
        check("rules read back", g.user_rules(ini) == {"RoundTime": "120", "FarPointValue": "4"})
        text = ini.read_bytes().decode()
        check("each rule lands in its own section",
              "[/Script/NBAPlaygrounds.NBGame_Match]\r\nRoundTime=120" in text
              and "[/Script/NBAPlaygrounds.NBGameMode]\r\nFarPointValue=4" in text)
        check("the camera section is kept", g.user_camera(ini) == {"FieldOfView": "70"})

        g.write_user_rules({"RoundTime": "120"}, ini)
        check("a rule taken out of the set is removed", g.user_rules(ini) == {"RoundTime": "120"})
        check("no empty section is left behind", "NBGameMode" not in ini.read_text())

        check("restore removes the rules", g.clear_user_rules(ini) and not g.user_rules(ini))
        check("restore keeps the camera", g.user_camera(ini) == {"FieldOfView": "70"})
        check("restoring twice is a no-op", not g.clear_user_rules(ini))

        for bad in ({"ShotClock": "0"}, {"RoundTime": "abc"}, {"Bogus": "1"}):
            try:
                g.validate_rules(bad)
                check(f"refuses {bad}", False)
            except g.ConfigError:
                check(f"refuses {bad}", True)

        for name, preset in g.RULE_PRESETS.items():
            try:
                g.validate_rules(preset)
                check(f"preset {name!r} is valid", True)
            except g.ConfigError as exc:
                check(f"preset {name!r} is valid", False, str(exc))

    root = gamepath.resolve_game_root()
    if root:
        from nbapg.modmanager import ModManager
        shipped = ModManager(root).shipped_rules()
        check("every rule is read from the shipped config",
              set(shipped) == set(g.RULE_BY_KEY), str(shipped))

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
