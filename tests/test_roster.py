"""Roster parsing and editing, verified against the real install.

Creates and then removes only the manager's own override pak. Run:
    python tests/test_roster.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, roster, upak

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2

    mm = modmanager.ModManager(root)
    print(f"game root: {mm.game_root}")
    if mm.mod_count or mm.mod_pak_path.exists():
        print(f"\nrefusing to run: {mm.mod_count} mod(s) already active.")
        return 2

    ok_state = True
    try:
        print("\nroster discovery")
        players = mm.players()
        check("all player assets parse", len(players) == 351, f"{len(players)} players")
        check("players sorted by name",
              all(a.sort_key <= b.sort_key for a, b in zip(players, players[1:])))
        gordon = next((p for p in players if p.file_name == "059_Aaron_Gordon"), None)
        check("sample player found", gordon is not None)
        if gordon is None:
            return 1
        check("player metadata read", gordon.name == "Aaron Gordon" and gordon.team == "OrlandoMagic",
              f"{gordon.name} / {gordon.team} / {gordon.archetype}")

        print("\nvalues match the in-game card")
        f = mm.player_fields(gordon.asset)
        card = {k: f[k].value for k in ("DNK", "PT3", "PT2", "STL", "BLK", "SPD", "STM", "RBD")}
        expected = {"DNK": 9, "PT3": 4, "PT2": 7, "STL": 5, "BLK": 4, "SPD": 7, "STM": 6, "RBD": 7}
        check("card stats decode correctly", card == expected, str(card))
        check("height decodes correctly",
              (f["HeightFeet"].value, f["HeightInches"].value) == (6, 9),
              f"{f['HeightFeet'].value}ft {f['HeightInches'].value}in")
        check("weight decodes correctly", f["Weight"].value == 220, str(f["Weight"].value))

        print("\ninheritance")
        variant = next((p for p in players if p.file_name == "301_Shaquille_O_Neal_MIAMI"), None)
        base = next((p for p in players if p.file_name == "050_Shaquille_O_Neal"), None)
        check("variant found", variant is not None and base is not None)
        if variant and base:
            check("variant points at the base player",
                  variant.parent.endswith("050_Shaquille_O_Neal.uasset"), variant.parent)
            vf = mm.player_fields(variant.asset)
            bf = mm.player_fields(base.asset)
            check("variant inherits the base player's weight",
                  vf["Weight"].value == bf["Weight"].value, str(vf["Weight"].value))
            check("inherited fields are marked not-stored", not vf["Weight"].stored)
            check("base player's own fields are stored", bf["Weight"].stored)

        print("\nfloat32 comparison")
        check("float32 round trip is stable",
              roster.same_value("float", 66.8, roster.as_float32(66.8)))
        check("genuine float change is detected",
              not roster.same_value("float", 66.8, 70.0))
        check("int comparison exact", roster.same_value("int", 7, 7)
              and not roster.same_value("int", 7, 8))

        print("\nediting")
        edits = {"DNK": 10, "PT3": 9, "Weight": 250, "HeightFeet": 7, "HeightInches": 2,
                 "DunkStat": 99, "SprintSpeed": 900.0}
        record = mm.edit_player(gordon.asset, edits, label=gordon.name)
        check("edit recorded", record is not None and record.kind == modmanager.ROSTER)
        check("only edited fields stored", record is not None and set(record.edits) == set(edits),
              str(sorted(record.edits)) if record else "")
        check("counted as a roster mod",
              mm.roster_mod_count == 1 and mm.texture_mod_count == 0)
        check("mod pak written", mm.mod_pak_path.is_file())

        print("\nthe game's view of it")
        combined = upak.PakArchive(mm.pak_paths + [str(mm.mod_pak_path)])
        check("mod pak wins over shipped paks",
              combined.source_pak(gordon.asset) == str(mm.mod_pak_path))
        data = combined.read(gordon.asset)
        check("asset length unchanged", len(data) == mm.archive.size_of(gordon.asset),
              f"{len(data)} vs {mm.archive.size_of(gordon.asset)}")
        edited = roster.parse_player(data, gordon.asset)
        check("edited asset re-parses", edited is not None)
        if edited:
            got = {k: edited.get(k, data) for k in edits}
            same = all(roster.same_value(roster.ALL_FIELDS[k].kind, got[k], v)
                       for k, v in edits.items())
            check("every edited value round-trips", same, str(got))
            untouched = edited.get("PT2", data)
            check("untouched fields are unchanged", untouched == 7, str(untouched))
        combined.close()

        print("\nno-op edits")
        original = mm.player_original_fields(gordon.asset)
        same_as_shipped = {"PT2": original["PT2"].value,
                           "FreeThrowPercent": original["FreeThrowPercent"].value}
        mm.restore(gordon.asset)
        result = mm.edit_player(gordon.asset, same_as_shipped, label=gordon.name)
        check("writing shipped values creates no mod", result is None and mm.mod_count == 0)
        check("no mod pak left behind", not mm.mod_pak_path.exists())

        print("\nrejecting impossible edits")
        if variant:
            try:
                mm.edit_player(variant.asset, {"Weight": 200})
                check("inherited field rejected", False, "no error raised")
            except modmanager.ModManagerError as exc:
                check("inherited field rejected", "cannot be changed" in str(exc), str(exc))
        try:
            mm.edit_player(gordon.asset, {"NotAField": 1})
            check("unknown field rejected", False, "no error raised")
        except modmanager.ModManagerError:
            check("unknown field rejected", True)

        print("\nclamping")
        mm.edit_player(gordon.asset, {"DNK": 999}, label=gordon.name)
        clamped = mm.player_fields(gordon.asset)["DNK"].value
        check("out-of-range value clamped", clamped == 10, str(clamped))

        print("\nrestore")
        check("restore removes the mod", mm.restore(gordon.asset))
        check("mod pak removed", not mm.mod_pak_path.exists())
        back = mm.player_fields(gordon.asset)
        check("values return to shipped",
              {k: back[k].value for k in ("DNK", "PT3", "PT2", "STL", "BLK", "SPD", "STM", "RBD")}
              == expected)
        check("height and weight restored",
              (back["HeightFeet"].value, back["HeightInches"].value, back["Weight"].value)
              == (6, 9, 220))
        ok_state = mm.mod_count == 0

    finally:
        try:
            if mm.mod_count or mm.mod_pak_path.exists():
                mm.restore_all()
        except Exception as exc:
            print(f"  cleanup warning: {exc}")
        mm.close()

    print()
    check("install left clean", ok_state and not mm.mod_pak_path.exists())
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
