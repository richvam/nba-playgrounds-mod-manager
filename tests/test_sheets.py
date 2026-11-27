"""Roster update sheets: names, teams, merge, sync - in a sandbox.

    python tests/test_sheets.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_sheets_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, tips  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZSheetsTest_P.pak"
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
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_sheets_"))
    try:
        from nbapg import ratings
        example = Path(__file__).resolve().parent.parent / "docs" / "roster-update-sheet-example.csv"
        check("the example is recognised as a sheet", mm.is_update_sheet(example))
        butler = next(p for p in mm.players() if p.name == "Jimmy Butler" and not p.is_variant)
        mm.edit_player(butler.asset, {"DNK": 9}, apply=False)
        sheet = tmp / "sheet.csv"
        sheet.write_text(example.read_text(encoding="utf-8")
                         + "Nobody Atall,,,5,,,,,,,\n", encoding="utf-8")
        result = mm.import_roster(sheet, sync=True)
        mm._invalidate_roster()
        check("three players changed", result["applied"] == 3, str(result))
        check("the unknown name is reported", any("Nobody Atall" in u for u in result["unmatched"]))
        rec = mm.mod_record(butler.asset)
        check("a trade by shown team name, keeping his own edit",
              rec.identity.get("team") == "MiamiHeat" and rec.edits.get("DNK") == 9,
              f"{rec.identity} {rec.edits}")
        kd = next(p for p in mm.players() if p.name == "Kevin Durant" and not p.is_variant)
        f = {k: x.value for k, x in mm.player_fields(kd.asset).items()}
        t = mm.rating_tables()
        check("card change with gameplay synced", f["PT3"] == 9
              and f["OtherSideShotStat"] == t["OtherSideShotStat"][9], str(f["OtherSideShotStat"]))
        shaq = [p for p in mm.players() if modmanager._name_key(p.name) == "shaquilleoneal"]
        hit = [p for p in shaq if mm.is_modded(p.asset)]
        check("current_team picks one of several Shaqs",
              len(shaq) > 1 and len(hit) == 1 and hit[0].team == "LosAngelesLakers",
              str([(p.team, mm.is_modded(p.asset)) for p in shaq]))
        full = tmp / "full.csv"
        mm.export_roster(full, [butler.asset])
        check("a full export is not a sheet", not mm.is_update_sheet(full))
        mm.commit()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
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
