"""Team editor: rename, move players, boost, packs - in a private sandbox.

    python tests/test_teams.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_teams_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, roster  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZTeamsTest_P.pak"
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
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_teams_"))
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    test_pak = mm.mod_pak_path
    try:
        print("rename")
        check("the shipped name reads", mm.team_display_name("ChicagoBulls") == "Chicago Bulls")
        mm.rename_team("ChicagoBulls", "Windy City Bulls")
        check("the new name reads back", mm.team_display_name("ChicagoBulls") == "Windy City Bulls")
        check("the shipped name is still known",
              mm.team_display_name("ChicagoBulls", original=True) == "Chicago Bulls")
        mm.commit()
        archive_names = __import__("nbapg.upak", fromlist=["x"]).read_index(str(test_pak))[1]
        check("the renamed team is in the pak", mm.team_asset("ChicagoBulls") in archive_names)
        mm.rename_team("ChicagoBulls", "Chicago Bulls")
        check("renaming back to shipped removes the mod",
              mm.team_asset("ChicagoBulls") not in mm.modded_assets())

        print("\nlogos")
        from PIL import Image
        logos = mm.team_logos("ChicagoBulls")
        check("the Bulls point at six logo images", len(logos) == 6, str(logos))
        art = tmp / "logo.png"
        Image.new("RGBA", (300, 200), (10, 200, 30, 255)).save(art)
        count, errors = mm.repaint_team_logos("ChicagoBulls", art)
        check("all six repaint", count == 6 and not errors, str(errors))
        big = next(x for x in logos if "TeamLogos_Bg" in x)
        img = mm.load_image(big)
        w, h = img.size
        check("a free logo is centred, not stretched",
              img.getpixel((w // 2, h // 2))[1] > 150 and img.getpixel((w // 2, 2))[3] < 20)
        tile = next(x for x in logos if x.endswith("TeamLogo_05.uasset"))
        shipped, now = mm.load_image(tile, modded=False), mm.load_image(tile)
        diff = sum(abs(p - q) for p, q in zip(shipped.getchannel("A").getdata(),
                                              now.getchannel("A").getdata()))
        check("a tile keeps its shipped outline", diff < w * 4, str(diff))
        mm.commit()
        names = __import__("nbapg.upak", fromlist=["x"]).read_index(str(test_pak))[1]
        check("the logos are in the pak", all(x in names for x in logos))
        check("the greyed team grid follows", modmanager.GREYED_PICKER in mm.modded_assets())
        check("shipped logos restores all six", mm.restore_team_logos("ChicagoBulls") == 6
              and not any(x in mm.modded_assets() for x in logos + [modmanager.GREYED_PICKER]))

        print("\nmove and boost")
        movers = [p for p in mm.players() if p.team == "BostonCeltics"][:2]
        moved, errors = mm.move_players_to_team([p.asset for p in movers], "ChicagoBulls")
        check("two players move", moved == 2 and not errors, str(errors))
        mm._players = None
        now = {p.asset: p.team for p in mm.players()}
        check("they are on the new team", all(now[p.asset] == "ChicagoBulls" for p in movers))
        stat = roster.CARD_STATS[0]
        changed, skipped, errors = mm.boost_team("ChicagoBulls", {stat.key: 10})
        bulls = mm.team_players("ChicagoBulls")
        values = [roster.parse_player(mm.read_effective(p.asset), p.asset).get(stat.key)
                  for p in bulls]
        check("boost reaches the whole team, movers included",
              not errors and all(v in (10, None) for v in values)
              and values.count(10) >= len(values) - 2, f"{values} {errors}")
        # None: an alternate-team entry that inherits stats from its main
        # player rather than storing them.
        record = mm._mods[movers[0].asset]
        check("a mover keeps his move after the boost",
              record.identity.get("team") == "ChicagoBulls" and record.edits.get(stat.key) == 10,
              f"{record.identity} {record.edits}")

        print("\npacks")
        mm.rename_team("ChicagoBulls", "Windy City Bulls")
        path = tmp / "teams.pgmod"
        pack = modpack.export(mm, path, "Teams")
        check("the team name is exported", any(e.kind == "team" for e in pack.entries))
        mm.restore(mm.team_asset("ChicagoBulls"))
        done, problems = modpack.install(mm, modpack.read(path), work_dir=tmp / "x")
        check("and installs back", not problems
              and mm.team_display_name("ChicagoBulls") == "Windy City Bulls", str(problems))
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        if test_pak.exists():
            test_pak.unlink()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(_STORE, ignore_errors=True)

    real_after = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    check("the real override pak was never touched", real_after == real_before)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
