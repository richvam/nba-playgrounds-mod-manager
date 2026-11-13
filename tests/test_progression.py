"""Progression sliders: XP, rank thresholds and pack prices - in a sandbox.

    python tests/test_progression.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_prog_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, tips  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZProgTest_P.pak"
CONTENT = rosteradd.DEFAULT_CONTENT_ASSET
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("game not found; skipped.")
        return 0
    real_pak = gamepath.mod_pak_path(root)
    real_before = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    try:
        from nbapg import roster, sliders
        stock = mm.slider_stock()
        check("progression stock reads", stock.get("GoldCardsPackPrice") == 1000
              and stock.get("CharacterExperienceForLevel2") == 600)
        check("ranks start at the shipped thresholds", mm.level_thresholds()[1:] == (600, 1600)
              or 600 in mm.level_thresholds(), str(mm.level_thresholds()))
        mm.set_loading_tips({0: "Tip kept."})
        values = dict(stock)
        values.update({"ExperienceWinOffline": 500, "GoldCardsPackPrice": 10,
                       "CharacterExperienceForLevel2": 300})
        mm.apply_sliders(values, preset="Custom")
        listing = rosteradd.read_roster_list(mm.read_effective(CONTENT))
        got = {p.name: roster.read_value(listing.blob, p, listing.names)
               for p in listing.properties}
        check("the values are written", got["ExperienceWinOffline"] == 500
              and got["GoldCardsPackPrice"] == 10 and got["CharacterExperienceForLevel2"] == 300,
              str({k: got[k] for k in ("ExperienceWinOffline", "GoldCardsPackPrice")}))
        check("tips survive the slider rebuild", tips.read_tips(mm.read_effective(CONTENT))[0]
              == "Tip kept.")
        check("the roster list survives", listing.count >= 351)
        check("rank thresholds follow", 300 in mm.level_thresholds(), str(mm.level_thresholds()))
        mm.commit()
        mm.restore_sliders()
        check("restoring sliders keeps the tips", mm.tip_edits() == {0: "Tip kept."}
              and CONTENT in mm.modded_assets())
        listing = rosteradd.read_roster_list(mm.read_effective(CONTENT))
        got = {p.name: roster.read_value(listing.blob, p, listing.names) for p in listing.properties}
        check("and puts the prices back", got["GoldCardsPackPrice"] == 1000)
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        test_pak = gamepath.mod_pak_path(root).with_name(TEST_PAK)
        if test_pak.exists():
            test_pak.unlink()
        shutil.rmtree(_STORE, ignore_errors=True)

    real_after = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    check("the real override pak was never touched", real_after == real_before)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
