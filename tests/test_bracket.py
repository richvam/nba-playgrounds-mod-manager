"""Bracket generator: themes, seeds, difficulty curve - in a sandbox.

    python tests/test_bracket.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_bracket_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, tips  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZBracketTest_P.pak"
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
        import json
        from nbapg import bracket, campaign
        opponents = mm.bracket_opponents()
        check("opponents have rarities", {o.rarity for o in opponents} >= {"Common", "Legendary"})
        for theme in bracket.THEMES:
            edits = mm.generate_bracket(theme, 7)
            check(f"{theme}: repeatable", edits == mm.generate_bracket(theme, 7)
                  and edits != mm.generate_bracket(theme, 8))
            ok = all(len({*(n for r in e["rounds"].values() for n in r["Opponents"])}) == 8
                     for e in edits.values())
            check(f"{theme}: 13 tournaments, 8 different opponents each",
                  len(edits) == 13 and ok)
        by_class = {o.class_name: o for o in opponents}
        legends = mm.generate_bracket("Legends only", 3)
        check("legends are all Legendary", all(
            by_class[n].rarity == "Legendary"
            for e in legends.values() for r in e["rounds"].values() for n in r["Opponents"]))
        teams = mm.generate_bracket("One team per tournament", 3)
        check("one team per tournament", all(
            len({by_class[n].team for r in e["rounds"].values() for n in r["Opponents"]}) == 1
            for e in teams.values()))
        rising = mm.generate_bracket("Shuffle", 5, rising=True)
        mm.apply_campaign(json.loads(json.dumps(rising)))
        camp = mm.campaign()
        levels = [r.ai_level for t in camp.tournaments for r in t.rounds]
        order = campaign.enum_values(camp, "EAILevel")
        check("rising difficulty never goes down",
              [order.index(x) for x in levels] == sorted(order.index(x) for x in levels)
              and levels[0] != levels[-1], f"{levels[0]} .. {levels[-1]}")
        first = camp.tournaments[0].rounds[0].opponents
        check("the applied bracket reads back", first == rising["T001"]["rounds"][0]["Opponents"])
        print("arena and packs")
        camp0 = mm.shipped_campaign()
        arenas = campaign.arena_classes(camp0)
        check("13 arenas", len(arenas) == 13 and "Arena_Miami_C" in arenas)
        mm.apply_campaign({"T002": {"Arena": "Arena_Miami_C",
                                    "Packs": {"NumPacks": 4, "PacksAreGold": False,
                                              "ProbabilityLegendary": 25.0}}})
        t2 = mm.campaign().by_uid("T002")
        check("arena swapped", t2.arena == "Arena_Miami_C")
        check("pack reward written", t2.packs["NumPacks"] == 4 and t2.packs["PacksAreGold"] is False
              and t2.packs["ProbabilityLegendary"] == 25.0, str(t2.packs))
        check("other tournaments untouched",
              mm.campaign().by_uid("T003").packs == camp0.by_uid("T003").packs)
        for bad in ({"Arena": "Arena_Mars_C"}, {"Packs": {"NumPacks": 99}},
                    {"Packs": {"Nonsense": 1}}):
            try:
                mm.apply_campaign({"T001": bad})
                check(f"refuses {bad}", False)
            except modmanager.ModManagerError:
                pass
        check("bad edits refused", mm.campaign().by_uid("T001").arena == "Arena_NewYork_C")
        mm.commit()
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
