"""Rating tools: tables, sync, overall, randomiser - in a sandbox.

    python tests/test_ratings.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_ratings_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, tips  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZRatingsTest_P.pak"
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
        from nbapg import ratings
        t = mm.rating_tables()
        check("dunk table is the game's", t["DunkStat"][7] == 85 and t["DunkStat"][10] == 100)
        check("speed tiers are the game's", t["SprintSpeed"][5] == 670 and t["SprintSpeed"][10] == 810)
        check("2PT is not linked", "TwoPointShotStat" not in t)
        check("overall is the card mean x10", ratings.overall(
            {k: 5 for k in ratings.CARD_KEYS}) == 50)

        players = [p for p in mm.players() if not p.is_variant]
        p = next(x for x in players if not ratings.out_of_step(
            {k: f.value for k, f in mm.player_fields(x.asset).items()}, t))
        fields = {k: f.value for k, f in mm.player_fields(p.asset).items()}
        dnk = int(fields["DNK"])
        new_dnk = 10 if dnk < 10 else 1
        mm.edit_player(p.asset, {"DNK": new_dnk}, apply=False)
        mm._invalidate_roster()
        row = next(r for r in mm.ratings_overview() if r["asset"] == p.asset)
        check("a card edit puts dunk out of step", "DunkStat" in row["out_of_step"],
              str(row["out_of_step"]))
        changed, errors = mm.sync_ratings([p.asset])
        after = {k: f.value for k, f in mm.player_fields(p.asset).items()}
        check("sync sets dunk and alley-oop from the card", changed == 1 and not errors
              and after["DunkStat"] == t["DunkStat"][new_dnk]
              and after["AlleyOopStat"] == t["AlleyOopStat"][new_dnk], str(errors))
        check("and touches nothing else", after["TwoPointShotStat"] == fields["TwoPointShotStat"])

        sample = [x.asset for x in players[:12]]
        mm.restore_all()
        mm.randomize_ratings(sample, seed=11, spread=3)
        first = {a: {k: f.value for k, f in mm.player_fields(a).items()
                     if f.stored or k in ratings.CARD_KEYS} for a in sample}
        mm.restore_all()
        mm.randomize_ratings(sample, seed=11, spread=3)
        second = {a: {k: f.value for k, f in mm.player_fields(a).items()
                      if f.stored or k in ratings.CARD_KEYS} for a in sample}
        check("randomising is repeatable by seed", first == second)
        check("cards stay within 1-10", all(1 <= v[k] <= 10 for v in first.values()
                                            for k in ratings.CARD_KEYS if v.get(k) is not None))
        bad = {a.rsplit("/", 1)[-1]: (ratings.out_of_step(v, t),
                                      {k: v.get(k) for k in ratings.out_of_step(v, t)})
               for a, v in first.items() if ratings.out_of_step(v, t)}
        check("randomised players are in step where they store ratings", not bad, str(bad))
        variant = next((x for x in mm.players() if x.is_variant), None)
        if variant is not None:
            changed, errors = mm.sync_ratings([variant.asset])
            check("an alternate-team entry does not error", not errors, str(errors))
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
