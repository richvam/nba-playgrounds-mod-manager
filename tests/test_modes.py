"""Game modes: validation, file round trip, and what apply_mode calls.

    python tests/test_modes.py

No game install is touched: apply_mode runs against a stand-in manager that
records calls, so the real mod pak and Game.ini are never written.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nbapg import modes  # noqa: E402
from nbapg.modmanager import ModManager  # noqa: E402

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


class Recorder:
    """Just enough of ModManager for apply_mode."""
    apply_mode = ModManager.apply_mode

    def __init__(self):
        self.calls = []

    def apply_rules(self, values):
        self.calls.append(("rules", dict(values)))

    def restore_sliders(self):
        self.calls.append(("sliders", "restore"))

    def slider_presets(self):
        return {name: {"x": i} for i, name in enumerate(modes.sliders.PRESET_NAMES)}

    def apply_sliders(self, values, preset=""):
        self.calls.append(("sliders", preset))

    def camera_presets(self):
        return {name: {} for name in (modes.gameconfig.BROADCAST,
                                      modes.gameconfig.ARCADE, modes.gameconfig.DRIVE)}

    def apply_user_camera(self, values):
        self.calls.append(("camera", "set"))


def main() -> int:
    print("built-in modes")
    for mode in modes.BUILT_IN:
        try:
            mode.validate()
            check(f"{mode.name!r} is valid", True)
        except modes.ModeError as exc:
            check(f"{mode.name!r} is valid", False, str(exc))

    print("\nfiles")
    with tempfile.TemporaryDirectory() as tmp:
        for mode in modes.BUILT_IN:
            path = modes.save(mode, Path(tmp) / (mode.name + modes.FILE_SUFFIX))
            check(f"{mode.name!r} round-trips", modes.load(path) == mode)
    for bad in ('{"format": 1, "name": "x", "sliders": "Godlike"}',
                '{"format": 1, "name": "x", "rules": {"ShotClock": "0"}}',
                '{"format": 99, "name": "x"}', "not json"):
        try:
            modes.from_json(bad)
            check(f"refuses {bad[:40]}", False)
        except modes.ModeError:
            check(f"refuses {bad[:40]}", True)

    print("\napplying")
    rec = Recorder()
    rec.apply_mode(modes.BY_NAME["Threes count four"])
    check("a rules-only mode leaves sliders and camera alone",
          rec.calls == [("rules", {"FarPointValue": "4"})], str(rec.calls))
    rec = Recorder()
    rec.apply_mode(modes.BY_NAME[modes.SHIPPED])
    check("Shipped restores all three",
          rec.calls == [("rules", {}), ("sliders", "restore"), ("camera", "set")],
          str(rec.calls))
    rec = Recorder()
    rec.apply_mode(modes.BY_NAME["Arcade chaos"])
    check("Arcade chaos sets a slider preset and the camera",
          ("sliders", "Rookie") in rec.calls and ("camera", "set") in rec.calls)

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
