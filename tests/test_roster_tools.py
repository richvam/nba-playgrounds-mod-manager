"""Package rewriting and the roster tools, verified against the real install.

Covers the byte-exact package round trip, name/team/trivia edits, roster
import/export, copy-between-players and apply-to-all. Creates and then removes
only the manager's own override pak. Run:

    python tests/test_roster_tools.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, roster, upackage, upak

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

    tmp = tempfile.mkdtemp(prefix="nbapg_tools_")
    ok_state = True
    try:
        print("\npackage round trip")
        assets = sorted(n for n in mm.archive.names() if roster.is_player_asset(n))
        identical = 0
        for asset in assets:
            data = mm.read_original(asset)
            if upackage.read_package(data).to_bytes() == data:
                identical += 1
        check("every player package rewrites byte-for-byte",
              identical == len(assets), f"{identical}/{len(assets)}")

        print("\nFName hashes")
        sample = mm.read_original(assets[0])
        package = upackage.read_package(sample)
        matched = 0
        for entry in package.names:
            low, high = upackage.name_hashes(entry.text)
            rebuilt = upackage.encode_fstring(entry.text) + bytes([low & 0xFF, low >> 8,
                                                                   high & 0xFF, high >> 8])
            if rebuilt == entry.raw:
                matched += 1
        check("recomputed name entries match the shipped bytes",
              matched == len(package.names), f"{matched}/{len(package.names)}")

        players = mm.players()
        gordon = next(p for p in players if p.file_name == "059_Aaron_Gordon")

        print("\nidentity round trip")
        identity = mm.player_identity(gordon.asset)
        check("name splits into first and last",
              (identity["first_name"], identity["last_name"]) == ("Aaron", "Gordon"),
              f"{identity['first_name']} / {identity['last_name']}")
        check("team resolves", identity["team"] == "OrlandoMagic", identity["team"])
        check("trivia reads", identity["did_you_know"].startswith("<br>"),
              identity["did_you_know"][:40])
        check("all identity fields editable for a base player",
              all(identity["editable"].values()), str(identity["editable"]))

        print("\nteams")
        teams = mm.teams()
        check("team list found", len(teams) >= 30, f"{len(teams)} teams")
        check("known teams present",
              {"BostonCeltics", "MiamiHeat", "OrlandoMagic"} <= set(teams))

        print("\nediting name, team and trivia")
        record = mm.edit_player(gordon.asset, {"DNK": 10}, {
            "first_name": "Aaron", "last_name": "Gordonius",
            "short_name": "A. Gordonius", "team": "BostonCeltics",
            "did_you_know": "<br>He dunks from the logo.",
        }, label="Gordon")
        check("record captures both kinds of change",
              record is not None and record.edits == {"DNK": 10}
              and set(record.identity) == {"last_name", "short_name", "team", "did_you_know"},
              str(record.identity) if record else "")

        after = mm.player_identity(gordon.asset)
        check("last name changed", after["last_name"] == "Gordonius", after["last_name"])
        check("first name preserved", after["first_name"] == "Aaron", after["first_name"])
        check("team changed", after["team"] == "BostonCeltics", after["team"])
        check("trivia changed",
              after["did_you_know"] == "<br>He dunks from the logo.", after["did_you_know"])
        check("facts left alone",
              after["facts"].startswith("<br>Aaron was selected"), after["facts"][:36])
        check("number changed too", mm.player_fields(gordon.asset)["DNK"].value == 10)

        print("\nthe game's view of it")
        combined = upak.PakArchive(mm.pak_paths + [str(mm.mod_pak_path)])
        check("mod pak wins", combined.source_pak(gordon.asset) == str(mm.mod_pak_path))
        modded = combined.read(gordon.asset)
        check("modded package still parses cleanly",
              upackage.read_package(modded).to_bytes() == modded)
        reparsed = roster.parse_player(modded, gordon.asset)
        check("name reads back from the pak",
              reparsed.get("CharacterName") == "Aaron Gordonius",
              str(reparsed.get("CharacterName")))
        check("team reads back from the pak", reparsed.team() == "BostonCeltics",
              reparsed.team())
        check("trivia reads back from the pak",
              reparsed.text_of("DidYouKnow") == "<br>He dunks from the logo.")
        combined.close()

        print("\nexport and re-import are lossless")
        mm.restore_all()
        for suffix in (".json", ".csv"):
            path = os.path.join(tmp, "roster" + suffix)
            count = mm.export_roster(path)
            check(f"{suffix} export wrote every player", count == len(players), str(count))
            result = mm.import_roster(path)
            check(f"{suffix} re-import changes nothing",
                  result["applied"] == 0 and result["unchanged"] == count,
                  f"applied={result['applied']} unchanged={result['unchanged']}")
            check(f"{suffix} every row matched a player",
                  not result["unmatched"], str(result["unmatched"][:3]))
            check(f"{suffix} no mod pak created", not mm.mod_pak_path.exists())

        print("\nedited roster survives export and import")
        mm.edit_player(gordon.asset, {"DNK": 10, "Weight": 250},
                       {"last_name": "Gordonius", "team": "MiamiHeat"}, label="Gordon")
        path = os.path.join(tmp, "edited.json")
        mm.export_roster(path)
        mm.restore_all()
        check("cleared before re-import", mm.mod_count == 0)
        result = mm.import_roster(path)
        check("re-import restores the edit", result["applied"] == 1, str(result["applied"]))
        back = mm.player_identity(gordon.asset)
        check("name came back", back["last_name"] == "Gordonius", back["last_name"])
        check("team came back", back["team"] == "MiamiHeat", back["team"])
        check("numbers came back",
              mm.player_fields(gordon.asset)["Weight"].value == 250)
        mm.restore_all()

        print("\ncopy attributes between players")
        target = next(p for p in players if p.file_name == "004_Ben_Wallace")
        record, skipped = mm.copy_player_attributes(gordon.asset, target.asset)
        source_fields = mm.player_fields(gordon.asset)
        target_fields = mm.player_fields(target.asset)
        shared = [k for k in roster.ALL_FIELDS if k not in skipped]
        same = all(roster.same_value(roster.ALL_FIELDS[k].kind,
                                     target_fields[k].value, source_fields[k].value)
                   for k in shared)
        check("copied attributes match the source", same,
              f"{len(shared)} compared, {len(skipped)} skipped")
        check("copy did not touch the source name",
              mm.player_identity(target.asset)["last_name"] != "Gordon",
              mm.player_identity(target.asset)["last_name"])
        mm.restore_all()

        print("\ncopy including identity")
        record, _ = mm.copy_player_attributes(gordon.asset, target.asset,
                                              keys=[], include_identity=True)
        copied = mm.player_identity(target.asset)
        check("identity copied too",
              copied["last_name"] == "Gordon" and copied["team"] == "OrlandoMagic",
              f"{copied['last_name']} / {copied['team']}")
        mm.restore_all()

        print("\napply a value to every player")
        changed, skipped_count, errors = mm.apply_field_to_all({"STM": 10})
        check("bulk apply reported no errors", not errors, str(errors[:2]))
        check("most players changed", changed > 250, f"changed={changed} skipped={skipped_count}")
        values = [mm.player_fields(p.asset)["STM"].value for p in mm.players()[:40]]
        check("sampled players all read back as 10", set(values) == {10}, str(sorted(set(values))))
        check("mod pak holds them all",
              mm.mod_pak_path.is_file() and mm.roster_mod_count == changed,
              f"{mm.roster_mod_count} mods")
        mm.restore_all()
        check("restore clears the bulk edit", mm.mod_count == 0
              and not mm.mod_pak_path.exists())
        check("values returned to shipped",
              mm.player_fields(gordon.asset)["STM"].value == 6,
              str(mm.player_fields(gordon.asset)["STM"].value))

        print("\nrejecting bad input")
        try:
            mm.edit_player(gordon.asset, {}, {"team": "NotARealTeam"})
            check("unknown team rejected", False, "no error raised")
        except modmanager.ModManagerError as exc:
            check("unknown team rejected", "unknown team" in str(exc), str(exc))

        bad = os.path.join(tmp, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write('{"format": "something-else", "players": []}')
        try:
            mm.import_roster(bad)
            check("foreign file rejected", False, "no error raised")
        except modmanager.ModManagerError:
            check("foreign file rejected", True)

        ok_state = mm.mod_count == 0

    finally:
        try:
            if mm.mod_count or mm.mod_pak_path.exists():
                mm.restore_all()
        except Exception as exc:
            print(f"  cleanup warning: {exc}")
        mm.close()
        shutil.rmtree(tmp, ignore_errors=True)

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
