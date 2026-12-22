"""The order of a team's players: the rule, PG1's manager and the Teams list.

PG1 only: PG2 sorts each team by rarity and last name in its own program.

    python tests/test_teamorder.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import tkinter as tk
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_order_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, teamorder  # noqa: E402
from ui_order import OrderBox  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZOrderTest_P.pak"
CONTENT = modmanager.DEFAULT_CONTENT_ASSET
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def rule() -> None:
    print("the rule")
    listed = list("aXbYcd")
    team_of = {"a": "1", "b": "1", "c": "1", "d": "1", "X": "2", "Y": "2"}

    def after(orders):
        return "".join(listed[i] for i in teamorder.arrange(listed, team_of, orders))
    check("no order changes nothing", after({}) == "aXbYcd")
    check("a team is dealt out over its own places only", after({"1": "dcba"}) == "dXcYba")
    check("players left out follow in the usual order", after({"1": "c"}) == "cXaYbd")
    check("strangers and repeats are passed over", after({"1": ["Y", "?", "b", "b"]}) == "bXaYcd")
    check("two teams at once", after({"1": "bacd", "2": "YX"}) == "bYaXcd")


def box() -> None:
    print("\nthe list")
    root = tk.Tk()
    root.withdraw()
    said = []
    w = OrderBox(root, lambda team, keys: said.append((team, keys)))
    players = [(k, k.upper()) for k in "abcde"]

    def pick(*places):
        w.list.selection_clear(0, "end")
        for i in places:
            w.list.selection_set(i)
    w.set_team("one", players, list("abcde"), {"a": 1, "b": 9, "c": 5, "d": 9, "e": 2})
    check("nothing to use at first", str(w.apply_button["state"]) == "disabled")
    pick(2)
    w.shift(-1)
    check("up", "".join(w.keys) == "acbde" and w.list.curselection() == (1,))
    pick(1, 3)
    w.shift(1)
    check("two apart move together", "".join(w.keys) == "abced", "".join(w.keys))
    pick(2, 4)
    w.shift(1)
    check("the last one stops the move", "".join(w.keys) == "abced")
    w.shift(-5)
    check("to the top, order kept", "".join(w.keys) == "cdabe")
    pick(0)
    w.shift(5)
    check("to the bottom", "".join(w.keys) == "dabec")
    w.set_team("two", [("x", "X")], ["x"])
    w.set_team("one", players, list("abcde"), {"b": 9, "d": 9})
    check("an order not used yet waits while another team is shown",
          "".join(w.keys) == "dabec")
    w.apply()
    check("using it hands over the order", said == [("one", list("dabec"))])
    w.set_team("one", [(k, k.upper()) for k in "dabec"], list("abcde"), {"b": 9, "d": 8})
    w.by_rating()
    check("best first", "".join(w.keys) == "bdace", "".join(w.keys))
    w.by_name()
    w.apply()
    check("the game's own order is handed over as none", said[-1] == ("one", []))
    root.destroy()


def manager(root) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_order_"))
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    test_pak = mm.mod_pak_path

    def names(team="ChicagoBulls"):
        return [p.file_name for p in mm.team_order(team)]

    def written():
        return rosteradd.read_roster_list(mm.read_effective(CONTENT)).entries
    try:
        print("\nthe game's list")
        shipped = names()
        listed = rosteradd.read_roster_list(mm.read_original(CONTENT)).entries
        check("the Bulls read in the order seen in game",
              shipped[:3] == ["355_Dennis_Rodman_Chicago", "049_Scottie_Pippen", "283_Bill_Cartwright"],
              str(shipped[:3]))
        check("a Hawk who only inherits his team is there",
              any("Pettit" in n for n in names("AtlantaHawks")))

        print("\nsetting an order")
        want = shipped[::-1]
        check("it reports a change", mm.set_team_order("ChicagoBulls", want))
        check("it reads back", names() == want)
        now = written()
        ours = {rosteradd.package_path_of(n) for n in shipped}
        check("the list holds the same players", sorted(now) == sorted(listed))
        check("nobody else moved",
              all(a == b for a, b in zip(now, listed) if b not in ours))
        check("the list has the Bulls in that order",
              [p.rsplit("/", 1)[-1] for p in now if p in ours] == want)
        check("the same again is no change", not mm.set_team_order("ChicagoBulls", want))
        for bad in (("NoSuchTeam", []), ("ChicagoBulls", ["104_LeBron_James"])):
            try:
                mm.set_team_order(*bad)
                check(f"{bad} is refused", False)
            except modmanager.ModManagerError:
                check(f"{bad[0]} with {bad[1] or 'nothing'} is refused", names() == want)

        print("\nwith other edits")
        mm.set_loading_tips({0: "Dunk early."})
        check("tips and order share the file",
              mm.loading_tips()[0] == "Dunk early." and written() == now)
        mm.set_loading_tips({})
        check("and the order stays when the tips go", written() == now)
        record = mm.add_player(mm.team_order("ChicagoBulls")[0].asset, "New", "Bull",
                               team="ChicagoBulls")
        new = record.asset.rsplit("/", 1)[-1].removesuffix(".uasset")
        check("an added player goes last", names() == want + [new], str(names()[-2:]))
        mm.set_team_order("ChicagoBulls", [new] + want)
        ours_now = ours | {rosteradd.package_path_of(new)}
        check("and can go first", names()[0] == new
              and next(p for p in written() if p in ours_now).endswith(new))
        leaver = want[0]
        asset = next(p.asset for p in mm.players() if p.file_name == leaver)
        mm.move_players_to_team([asset], "BostonCeltics")
        spots = [p for p in written() if p in ours_now
                 and not p.endswith(leaver)]
        check("a player who leaves takes nobody's place",
              leaver not in names() and leaver in names("BostonCeltics")
              and [p.rsplit("/", 1)[-1] for p in spots] == names())
        mm.restore(asset)
        check("and comes back to where he was put", names() == [new] + want)
        mm.restore(record.asset)
        check("removing the added player keeps the rest", names() == want)

        print("\nsaving, undo and packs")
        mm.commit()
        mm.set_team_order("ChicagoBulls", [])
        check("no order is the game's order, and leaves nothing behind",
              names() == shipped and CONTENT not in mm.modded_assets()
              and not mm.team_orders())
        mm.checkpoint("order dropped")
        mm.history.capture("order dropped")
        mm.undo()
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
        check("undo and a fresh start bring it back", names() == want)
        path = tmp / "order.pgmod"
        pack = modpack.export(mm, path, "Order")
        check("the order is exported", any(e.kind == modpack.LINE_UP for e in pack.entries))
        mm.restore_all()
        check("restoring everything drops it", names() == shipped)
        mm.set_team_order("BostonCeltics", names("BostonCeltics")[::-1])
        boston = names("BostonCeltics")
        done, problems = modpack.install(mm, modpack.read(path), work_dir=tmp / "x")
        check("a pack brings its teams and leaves the others",
              not problems and names() == want and names("BostonCeltics") == boston,
              str(problems))
        mm.set_team_order("ChicagoBulls", [want[3]])
        clash = [c for c in modpack.conflicts(mm, modpack.read(path))
                 if c.entry.kind == modpack.LINE_UP]
        check("two orders for one team are a conflict", len(clash) == 1 and not clash[0].same)
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        test_pak.unlink(missing_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    rule()
    box()
    root = gamepath.resolve_game_root()
    if root is None:
        print("game not found; the rest is skipped.")
    else:
        manager(root)
    shutil.rmtree(_STORE, ignore_errors=True)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
