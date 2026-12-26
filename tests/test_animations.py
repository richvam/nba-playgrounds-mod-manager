"""Signature animation sets copied between players, against a real install.

The override pak is redirected to a temporary folder and the mod store to a
temporary LOCALAPPDATA, so the game folder is never written. Run:
    python tests/test_animations.py
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILURES: list[str] = []
PARAMS = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
HARDAWAY = PARAMS + "003_Anfernee_Hardaway.uasset"     # stores no *Variations
PIPPEN = PARAMS + "049_Scottie_Pippen.uasset"          # DunkVariations
HARDEN = PARAMS + "088_James_Harden.uasset"            # ShootVariations
BIRD = PARAMS + "037_Larry_Bird.uasset"                # ShootVariations of his own
DEFAULT = PARAMS + "_Default.uasset"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def _paks(root) -> list[str]:
    """The game's paks and the real override; other suites' test paks may come and go."""
    from nbapg import gamepath
    return sorted(p.name for p in gamepath.paks_dir(root).iterdir() if "Test_P" not in p.name)


def own_bytes(data: bytes) -> dict:
    """(name, array index) -> tag+value bytes of every property except the arrays."""
    from nbapg import animations, roster
    player = roster.parse_player(data)
    return {(p.name, p.array_index): player.blob[p.tag_at:p.value_at + p.size]
            for p in player.properties if p.name not in animations.ACTIONS.values()}


def main() -> int:
    sandbox = tempfile.mkdtemp(prefix="nbapg_anims_")
    os.environ["LOCALAPPDATA"] = sandbox

    from nbapg import animations, gamepath, modmanager, roster, upackage, upak

    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        shutil.rmtree(sandbox, ignore_errors=True)
        return 2

    pak_path = Path(sandbox) / "anims_test_mod.pak"

    class SandboxManager(modmanager.ModManager):
        @property
        def mod_pak_path(self) -> Path:          # never the game folder
            return pak_path

    paks_before = _paks(root)
    mm = SandboxManager(root)
    try:
        hardaway = mm.read_original(HARDAWAY)
        pippen = mm.read_original(PIPPEN)
        harden = mm.read_original(HARDEN)
        bird = mm.read_original(BIRD)
        order = [p.name for p in roster.parse_player(mm.read_original(DEFAULT)).properties]

        print("\nstorage")
        pip = roster.parse_player(pippen)
        cdo = mm_name = pip.package.name_text(pip.package.exports[pip.cdo_index].object_name[0])
        check("Pippen's dunks live on the CDO", cdo.startswith("Default__") and
              "DunkVariations" in pip.by_name, mm_name)
        check("Hardaway stores no animation set", not animations.overridden_actions(hardaway))
        check("_Default stores every action",
              set(animations.overridden_actions(mm.read_original(DEFAULT))) == set(animations.ACTIONS))

        print("\ngraft into a player lacking the properties")
        out = animations.copy_sets(hardaway, {"Dunk": pippen, "Shoot": harden}, order)
        player = roster.parse_player(out)
        check("parses back as a player", player is not None)
        check("re-serialises byte-exact", upackage.read_package(out).to_bytes() == out)
        check("Dunk set matches Pippen's (only indices remapped)",
              animations.compare_sets(out, pippen, "Dunk") == "",
              animations.compare_sets(out, pippen, "Dunk"))
        check("Shoot set matches Harden's (only indices remapped)",
              animations.compare_sets(out, harden, "Shoot") == "",
              animations.compare_sets(out, harden, "Shoot"))
        check("every other property is byte-identical", own_bytes(out) == own_bytes(hardaway))
        names = [p.name for p in player.properties]
        check("arrays sit in _Default's property order",
              names.index("ShootVariations") < names.index("DunkVariations")
              < names.index("OnePointShotStat"))
        check("signature dunk is referenced", any(
            m.endswith("BT01_Dunk_Pippen") for m in animations.montages(out, "Dunk")))
        check("same montages as the sources",
              animations.montages(out, "Dunk") == animations.montages(pippen, "Dunk")
              and animations.montages(out, "Shoot") == animations.montages(harden, "Shoot"))
        missing = [p for p in animations.package_paths(
            animations.montages(out, "Dunk") + animations.montages(out, "Shoot"))
            if not mm.resolve_asset(animations.asset_of_package(p))]
        check("every montage package is in the shipped paks", not missing, str(missing[:3]))
        pkg = upackage.read_package(out)
        bad = [i for i, imp in enumerate(pkg.imports)
               if imp.outer_index < -len(pkg.imports) or imp.outer_index > 0]
        check("every import's outer is a valid import", not bad)
        montage_imports = [i for i in pkg.imports
                           if pkg.name_text(i.class_name[0]) == "AnimMontage"]
        check("each montage import has a Package outer", all(
            pkg.name_text(pkg.import_at(i.outer_index).class_name[0]) == "Package"
            for i in montage_imports))
        again = animations.copy_sets(out, {"Dunk": pippen, "Shoot": harden}, order)
        check("copying again adds nothing", again == out)

        print("\nreplace in a player that has the property")
        bird_out = animations.copy_sets(bird, {"Shoot": harden}, order)
        check("Bird's Shoot set is now Harden's",
              animations.compare_sets(bird_out, harden, "Shoot") == "")
        check("Bird keeps the same property list", [p.name for p in roster.parse_player(
            bird_out).properties] == [p.name for p in roster.parse_player(bird).properties])
        check("and every other property", own_bytes(bird_out) == own_bytes(bird))
        check("round-trips", upackage.read_package(bird_out).to_bytes() == bird_out)

        print("\nremove")
        back = animations.remove_sets(out, ["Dunk", "Shoot"])
        check("removing puts the property list back", [p.name for p in roster.parse_player(
            back).properties] == [p.name for p in roster.parse_player(hardaway).properties])
        check("and the property bytes", own_bytes(back) == own_bytes(hardaway))

        print("\nsurvey: every shipped set copies into Hardaway exactly")
        count = errors = 0
        for entry in mm.players():
            data = mm.read_original(entry.asset)
            for action in animations.overridden_actions(data):
                count += 1
                try:
                    grafted = animations.copy_sets(hardaway, {action: data}, order)
                    if (animations.compare_sets(grafted, data, action)
                            or upackage.read_package(grafted).to_bytes() != grafted):
                        errors += 1
                except animations.AnimationError:
                    errors += 1
        check("all shipped sets copy and compare", count > 40 and errors == 0,
              f"{count} sets, {errors} errors")

        print("\nmod manager: added player")
        dunkers = [e.asset for e in mm.animation_sources("Dunk")]
        check("Pippen is listed as a Dunk source", PIPPEN in dunkers, f"{len(dunkers)} sources")
        check("_Default is not", DEFAULT not in dunkers)
        record = mm.add_player(HARDAWAY, "Test", "Dunker", team="ChicagoBulls", index=388,
                               apply=False)
        asset = record.asset
        mm.copy_animation_set(asset, PIPPEN, ["Dunk"], apply=False)
        mm.copy_animation_set(asset, HARDEN, ["Shoot"])
        current = mm.read_effective(asset)
        check("added player has Pippen's dunks",
              animations.compare_sets(current, pippen, "Dunk") == "")
        check("and Harden's shots", animations.compare_sets(current, harden, "Shoot") == "")
        check("baseline carries them too",
              animations.compare_sets(mm.read_original(asset), pippen, "Dunk") == "")
        check("recorded", mm.mod_record(asset).animations == {"Dunk": PIPPEN, "Shoot": HARDEN})
        check("player_animations reports the sources",
              mm.player_animations(asset)["Dunk"] == PIPPEN
              and mm.player_animations(asset)["Pass"] == "")
        mm.edit_player(asset, {"DNK": 9})
        current = mm.read_effective(asset)
        check("a stat edit keeps them", animations.compare_sets(current, pippen, "Dunk") == ""
              and mm.player_fields(asset)["DNK"].value == 9)
        check("pak verifies", mm.verify_mod_pak()[0], mm.verify_mod_pak()[1])
        with upak.PakArchive([str(mm.mod_pak_path)]) as pak:
            check("the pak carries the grafted player", pak.read(asset) == current)
        mm.copy_animation_set(asset, None, ["Shoot"])
        check("resetting drops just that set", "Shoot" not in animations.overridden_actions(
            mm.read_effective(asset)) and "Dunk" in animations.overridden_actions(
            mm.read_effective(asset)))

        print("\nmod manager: shipped player")
        mm.copy_animation_set(BIRD, HARDEN, ["Shoot"])
        check("Bird gets Harden's shots",
              animations.compare_sets(mm.read_effective(BIRD), harden, "Shoot") == "")
        mm.edit_player(BIRD, {"DNK": 3})
        check("a later stat edit re-applies them",
              animations.compare_sets(mm.read_effective(BIRD), harden, "Shoot") == "")
        mm.edit_player(BIRD, {})
        check("dropping the stat edit keeps the set", mm.is_modded(BIRD) and
              animations.compare_sets(mm.read_effective(BIRD), harden, "Shoot") == "")
        mm.copy_animation_set(BIRD, None, ["Shoot"])
        check("resetting restores the shipped Bird", not mm.is_modded(BIRD))

        print("\nindividual moves")
        default = mm.read_original(DEFAULT)
        for action in animations.ACTIONS:
            moves = animations.list_moves(default, action)
            rebuilt = animations.build_set(default, action,
                                           [(default, m.index, None, None) for m in moves])
            if rebuilt != default:
                check(f"{action}: all of _Default's moves rebuild it byte for byte", False)
                break
        else:
            check("every action: all of _Default's moves rebuild it byte for byte", True)
        stock_sig = [m for m in animations.list_moves(default, "Dunk")
                     if m.montage == "BT01_Dunk_Pippen"]
        own_sig = [m for m in animations.list_moves(pippen, "Dunk")
                   if m.montage == "BT01_Dunk_Pippen"]
        check("Pippen's dunk ships in the stock set switched off, and on in his",
              stock_sig and all(m.disabled for m in stock_sig)
              and own_sig and not any(m.disabled for m in own_sig)
              and {m.key for m in stock_sig} == {m.key for m in own_sig})
        pool = mm.move_pool("Dunk")
        sig = next(p for p in pool if p["label"].startswith("Dunk_Pippen"))
        check("the move pool lists each move once, crediting who plays it",
              len(pool) >= 77 and pool[0]["stock"] and not sig["stock"]
              and "Scottie Pippen" in sig["owners"]
              and len({(p["from"], p["index"]) for p in pool}) == len(pool),
              f"{len(pool)} moves, Pippen's dunk: {sig['owners']}")
        picks = [{"from": DEFAULT, "index": 0}, {"from": DEFAULT, "index": 1, "disabled": True},
                 {"from": DEFAULT, "index": 2, "weight": 9}, {"from": sig["from"], "index": sig["index"], "disabled": False}]
        mm.set_animation_moves(BIRD, "Dunk", picks)
        bird_moves = animations.list_moves(mm.read_effective(BIRD), "Dunk", BIRD)
        check("Bird plays exactly the picked dunks",
              [m.montage for m in bird_moves] == ["BT01_Dunk_01", "BT01_Dunk_01", "BT01_Dunk_02",
                                                  "BT01_Dunk_Pippen"],
              str([m.montage for m in bird_moves]))
        check("with the switched-off and reweighted ones as set",
              [m.disabled for m in bird_moves] == [False, True, False, False]
              and bird_moves[2].weight == 9)
        check("the rest of Bird is byte-identical", own_bytes(mm.read_effective(BIRD))
              == own_bytes(bird))
        check("the montage package of the signature dunk resolves", not [
            p for p in animations.package_paths(animations.montages(mm.read_effective(BIRD), "Dunk"))
            if not mm.resolve_asset(animations.asset_of_package(p))])
        stored = mm.mod_record(BIRD).animations["Dunk"]
        check("stored as picks, only what differs", stored[1] == {"from": DEFAULT, "index": 1,
                                                                "disabled": True}
              and stored[0] == {"from": DEFAULT, "index": 0})
        listed = mm.animation_moves(BIRD, "Dunk")
        check("the editor reads the set back with labels and flags",
              [m["disabled"] for m in listed] == [False, True, False, False]
              and listed[3]["label"].startswith("Dunk_Pippen") and listed[2]["weight"] == 9)
        mm.edit_player(BIRD, {"DNK": 4})
        check("a stat edit rebuilds the picked set", [m.montage for m in animations.list_moves(
            mm.read_effective(BIRD), "Dunk", BIRD)][-1] == "BT01_Dunk_Pippen")
        mm.edit_player(BIRD, {})
        check("stock Bird's shot set comes back as its own moves",
              [m["from"] for m in mm.animation_moves(BIRD, "Shoot")][:1] == [BIRD])
        mm.set_animation_moves(BIRD, "Dunk", [{"from": DEFAULT, "index": i}
                                              for i in range(len(animations.list_moves(default, "Dunk")))])
        check("picking exactly the shipped set is no edit", not mm.is_modded(BIRD))
        mm.set_animation_moves(asset, "Pass", [{"from": DEFAULT, "index": 0},
                                               {"from": DEFAULT, "index": 1}])
        check("an added player takes a picked set too",
              len(animations.list_moves(mm.read_effective(asset), "Pass", asset)) == 2
              and len(animations.list_moves(mm.read_original(asset), "Pass", asset)) == 2)
        mm.set_animation_moves(asset, "Pass", None)
        check("and drops it again", "Pass" not in animations.overridden_actions(
            mm.read_effective(asset)))
        try:
            mm.set_animation_moves(BIRD, "Dunk", [{"from": DEFAULT, "index": 999}])
            check("a move that does not exist is refused", False)
        except modmanager.ModManagerError:
            check("a move that does not exist is refused", True)

        print("\nerrors")
        try:
            mm.copy_animation_set(asset, HARDAWAY, ["Dunk"], apply=False)
            check("a source without the set is refused", False)
        except modmanager.ModManagerError:
            check("a source without the set is refused", True)
        try:
            mm.copy_animation_set(asset, PIPPEN, ["Moonwalk"], apply=False)
            check("an unknown action is refused", False)
        except modmanager.ModManagerError:
            check("an unknown action is refused", True)
    finally:
        try:
            mm.restore_all()
        except Exception:
            pass
        pak_path.unlink(missing_ok=True)
        mm.close()
        check("game Paks folder untouched",
              _paks(root) == paks_before)
        shutil.rmtree(sandbox, ignore_errors=True)

    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall checks passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
