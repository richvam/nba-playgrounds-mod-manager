"""Adding players to the roster, verified against the real install.

Runs against its own app-data folder and its own override pak, so an existing
mod set is never read or written. Run:
    python tests/test_rosteradd.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILURES: list[str] = []

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZRosterAddTest_P.pak"
DONOR = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/046_Ray_Allen.uasset"
VARIANT = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/301_Shaquille_O_Neal_MIAMI.uasset"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    sandbox = tempfile.mkdtemp(prefix="nbapg_rosteradd_")
    os.environ["LOCALAPPDATA"] = sandbox
    os.environ["NBAPG_MOD_PAK_NAME"] = TEST_PAK

    from nbapg import gamepath, modmanager, roster, rosteradd, upak

    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        shutil.rmtree(sandbox, ignore_errors=True)
        return 2

    mm = modmanager.ModManager(root, pak_name=TEST_PAK)
    print(f"game root: {mm.game_root}")
    print(f"sandbox:   {sandbox}")

    try:
        shipped = mm.players()
        print(f"\nroster list ({len(shipped)} shipped players)")
        listing = rosteradd.read_roster_list(mm.read_original(modmanager.DEFAULT_CONTENT_ASSET))
        check("roster array decodes", listing.count == 351, f"{listing.count} entries")
        check("every listed player has an asset",
              all(rosteradd.asset_path_of(p.rsplit("/", 1)[-1]) in mm.archive
                  for p in listing.entries))
        check("every shipped player is listed",
              {rosteradd.package_path_of(p.asset) for p in shipped} == set(listing.entries))

        print("\nslots")
        taken = mm.taken_slots()
        check("cut slots are free", not ({0, 35, 47, 135} & taken), str(sorted(taken)[:3]))
        check("next free slot is past the shipped range",
              mm.next_character_slot() == 388, str(mm.next_character_slot()))

        print("\nadding a new player")
        record = mm.add_player(DONOR, "Test", "Rookie", short_name="T. Rookie",
                               team="BostonCeltics", index=388)
        check("record marked as added", record.is_added and record.kind == modmanager.ROSTER)
        asset = record.asset
        check("asset path follows the naming convention",
              asset.endswith("Parameters/388_Test_Rookie.uasset"), asset)

        entry = next((p for p in mm.players() if p.asset == asset), None)
        check("added player joins the roster listing", entry is not None)
        if entry is None:
            return 1
        check("identity is the new one, not the donor's",
              (entry.name, entry.uid, entry.index, entry.team, entry.short_name)
              == ("Test Rookie", "C388", 388, "BostonCeltics", "T. Rookie"),
              f"{entry.name} / {entry.uid} / {entry.index} / {entry.team}")
        check("inherits from _Default, so its own ratings are editable",
              entry.parent.endswith("/_Default.uasset"), entry.parent)
        check("ratings came across from the donor",
              mm.player_fields(asset)["DNK"].value
              == mm.player_fields(DONOR)["DNK"].value)
        check("model still points at the donor's head",
              "046_Ray_Allen_Head" in (roster.parse_player(mm.read_effective(asset),
                                                           asset).get(roster.HEAD_MESH) or ""))

        print("\nthe roster list is rewritten to match")
        listing = rosteradd.read_roster_list(mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET))
        check("roster array grew by one", listing.count == 352, f"{listing.count} entries")
        check("the new player is in it",
              listing.has(rosteradd.package_path_of(asset)))
        check("the shipped 351 are untouched and in order",
              listing.entries[:351] == rosteradd.read_roster_list(
                  mm.read_original(modmanager.DEFAULT_CONTENT_ASSET)).entries)
        check("level thresholds survive the rewrite", mm.level_thresholds() == (0, 600, 1600),
              str(mm.level_thresholds()))

        print("\nboth files reach the override pak")
        _, entries = upak.read_index(str(mm.mod_pak_path))
        check("new player is in the pak", asset in entries)
        check("roster list is in the pak", modmanager.DEFAULT_CONTENT_ASSET in entries)
        check("pak verifies", mm.verify_mod_pak()[0], mm.verify_mod_pak()[1])

        # Read both files back out of the written pak the way the game will,
        # rather than trusting the copies still in memory.
        with upak.PakArchive([str(mm.mod_pak_path)]) as pak:
            from_pak = roster.describe_player(pak.read(asset), asset)
            check("new player survives the pak round trip",
                  from_pak is not None and from_pak.uid == "C388", str(from_pak))
            listed = rosteradd.read_roster_list(pak.read(modmanager.DEFAULT_CONTENT_ASSET))
            check("roster list survives the pak round trip",
                  listed.count == 352 and listed.has(rosteradd.package_path_of(asset)))
            check("every player the packed roster names can be loaded",
                  all(rosteradd.asset_path_of(p.rsplit("/", 1)[-1]) in mm.archive
                      or rosteradd.asset_path_of(p.rsplit("/", 1)[-1]) in pak
                      for p in listed.entries))

        print("\nediting an added player")
        mm.edit_player(asset, edits={"DNK": 10}, identity={"short_name": "Rook"})
        check("edit sticks", mm.player_fields(asset)["DNK"].value == 10)
        check("still marked as added", mm.mod_record(asset).is_added)
        check("still in the roster list",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 352)
        original_dnk = mm.player_fields(DONOR)["DNK"].value
        mm.edit_player(asset, edits={"DNK": original_dnk},
                       identity={"short_name": "T. Rookie"})
        check("reverting every edit keeps the player",
              mm.mod_record(asset) is not None and mm.mod_record(asset).is_added)
        check("and leaves no edits behind", not mm.mod_record(asset).edits)

        print("\nrejections")
        for name, call in (
            ("a taken slot is refused",
             lambda: mm.add_player(DONOR, "Clash", "Player", index=388)),
            ("a taken shipped slot is refused",
             lambda: mm.add_player(DONOR, "Clash", "Player", index=1)),
            ("an unknown team is refused",
             lambda: mm.add_player(DONOR, "Bad", "Team", index=389, team="Nowhere")),
            ("cloning an alternate-team entry is refused",
             lambda: mm.add_player(VARIANT, "Bad", "Donor", index=389)),
            ("a nameless player is refused",
             lambda: mm.add_player(DONOR, "", "", index=389)),
        ):
            try:
                call()
                check(name, False, "no error raised")
            except modmanager.ModManagerError as exc:
                check(name, True, str(exc)[:60])

        print("\nrestoring a cut player")
        garnett = next(c for c in rosteradd.CUT_PLAYERS if c.index == 35)
        mm.add_cut_player(garnett, DONOR)
        cut_asset = rosteradd.asset_path_of("035_Kevin_Garnett")
        player = roster.parse_player(mm.read_effective(cut_asset), cut_asset)
        check("cut player added", player is not None)
        check("uses their own skin material",
              "035_KevinGarnett" in (player.get(roster.SKIN_MATERIAL) or ""),
              player.get(roster.SKIN_MATERIAL) or "")
        check("uses their own shipped card art",
              "Cards_035_Kevin_Garnett" in (player.get(roster.LOBBY_ICON) or ""))
        check("their card art really is in the game paks",
              "NBAPlaygrounds/Content/UI/Textures/Character_Cards/"
              "Cards_035_Kevin_Garnett.uasset" in mm.archive)
        check("borrows the donor's head mesh",
              "046_Ray_Allen_Head" in (player.get(roster.HEAD_MESH) or ""))
        check("roster now holds both additions",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 353)
        check("two added players tracked", mm.added_player_count() == 2)

        print("\nrecovery after the mod list is lost")
        mm.close()
        os.remove(os.path.join(sandbox, "NBAPlaygroundsModManager", "mods", "mods.json"))
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("added players re-adopted from their own files",
              mm.added_player_count() == 2, f"{mm.added_player_count()} recovered")
        check("roster list rebuilt to match",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 353)

        print("\nremoving added players")
        mm.restore(cut_asset)
        check("roster shrinks back",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 352)
        check("removed player leaves the listing",
              all(p.asset != cut_asset for p in mm.players()))
        mm.restore_all()
        check("no mods left", mm.mod_count == 0, f"{mm.mod_count} left")
        check("roster list mod dropped too",
              mm.mod_record(modmanager.DEFAULT_CONTENT_ASSET) is None)
        check("override pak removed", not mm.mod_pak_path.exists())
        check("shipped roster is back",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 351)
    finally:
        try:
            mm.restore_all()
        except Exception:
            pass
        try:
            mm.mod_pak_path.unlink(missing_ok=True)
        except Exception:
            pass
        mm.close()
        shutil.rmtree(sandbox, ignore_errors=True)

    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall checks passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
