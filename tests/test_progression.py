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


def _array_size(data: bytes) -> int:
    listing = rosteradd.read_roster_list(data)
    return next(p.size for p in listing.properties if p.name == "CardsPacksConfigLevel")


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
        # ---- level-up packs: fields of one element of an array of structs
        tier0 = "CardsPacksConfigLevel[0]."
        check("level-up pack tiers read", stock.get(tier0 + "ProbabilityCommon") == 95
              and stock.get(tier0 + "GivenPacksAreGold") == 0
              and stock.get("CardsPacksConfigLevel[3].GivenPacksAreGold") == 1
              and len([k for k in stock if k.startswith("CardsPacksConfigLevel")]) == 48)
        shipped = mm.read_original(CONTENT)
        check("an unchanged set rebuilds nothing",
              sliders.build_assets(mm.read_original, stock, []) == {})
        values.update({tier0 + "ProbabilityLegendary": 40, tier0 + "GivenPacksAreGold": 1,
                       tier0 + "NumPacksGiven": 2})
        mm.apply_sliders(values, preset="Custom")
        effective = mm.read_effective(CONTENT)
        got = sliders.read_globals(lambda a: effective if a == CONTENT else mm.read_original(a))
        check("level-up pack fields are written", got[tier0 + "ProbabilityLegendary"] == 40
              and got[tier0 + "GivenPacksAreGold"] == 1 and got[tier0 + "NumPacksGiven"] == 2,
              str({k: got[tier0 + k] for k in ("ProbabilityLegendary", "GivenPacksAreGold")}))
        check("other tiers are untouched",
              got["CardsPacksConfigLevel[1].ProbabilityLegendary"] == 10)
        check("edited in place: the level-pack array keeps its size",
              _array_size(effective) == _array_size(shipped))
        check("tips survive the level-pack rebuild",
              tips.read_tips(effective)[0] == "Tip kept.")
        set_path = Path(tempfile.mkdtemp(prefix="nbapg_prog_set_")) / "packs.json"
        sliders.save_set(set_path, values, name="packs")
        loaded, _meta = sliders.load_set(set_path)
        check("a slider set carries the level-pack fields",
              loaded.get(tier0 + "ProbabilityLegendary") == 40
              and loaded.get(tier0 + "GivenPacksAreGold") == 1)
        shutil.rmtree(set_path.parent, ignore_errors=True)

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
