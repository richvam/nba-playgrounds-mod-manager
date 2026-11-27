"""The campaign editor, verified against the real install.

Covers the decode of all 13 tournaments, the byte-equal rebuild, every kind of
round edit (including one that resizes the file), the checks that keep an
invalid enum or a third opponent out, and the lifecycle through the mod
manager - including the case the manager got wrong before this feature existed:
a slider set, an added player and a campaign edit all landing in
`NBDefaultContent` at once.

Creates and then removes only the manager's own override pak. Run:
    python tests/test_campaign.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import campaign, gamepath, modmanager, rosteradd, sliders

FAILURES: list[str] = []

DEFAULT_CONTENT = rosteradd.DEFAULT_CONTENT_ASSET


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def rejects(edits: dict) -> bool:
    """True if the writer refuses these edits."""
    try:
        campaign.apply_campaign(ORIGINAL, edits)
    except campaign.CampaignError:
        return True
    return False


ORIGINAL = b""


def main() -> int:
    global ORIGINAL

    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2

    mm = modmanager.ModManager(root)
    print(f"game root: {mm.game_root}")
    print(f"mod pak:   {mm.mod_pak_path}")
    if mm.mod_count or mm.mod_pak_path.exists():
        print(f"\nrefusing to run: {mm.mod_count} mod(s) already active.")
        print("Restore all mods first so the test starts from a clean state.")
        return 2

    ORIGINAL = mm.read_original(DEFAULT_CONTENT)

    # ---------------------------------------------------------------- decode
    print("\ndecode")
    bracket = campaign.read_campaign(ORIGINAL)
    check("13 tournaments", len(bracket.tournaments) == 13,
          f"{len(bracket.tournaments)}")
    check("UIDs run T001 to T013",
          [t.uid for t in bracket.tournaments] == [f"T{i:03d}" for i in range(1, 14)])
    check("every tournament has four rounds",
          all(len(t.rounds) == 4 for t in bracket.tournaments))
    check("every round has two opponents",
          all(len(r.opponents) == campaign.OPPONENTS_PER_ROUND
              for t in bracket.tournaments for r in t.rounds))
    check("every round names an AI level and a challenge",
          all(r.ai_level.startswith("EAILevel::")
              and r.enums["ChallengeType"].startswith("ETournamentChallengeTypesEnum::")
              for t in bracket.tournaments for r in t.rounds))

    first = bracket.by_uid("T001")
    check("T001 is New York", first.city == "NewYork", first.city)
    check("T001 opens against Billups and Hill",
          first.rounds[0].opponents == ["009_Chauncey_Billups_C", "023_Grant_Hill_C"],
          ", ".join(first.rounds[0].opponents))
    check("its challenge is two threes",
          first.rounds[0].challenge_value == 2
          and first.rounds[0].description.startswith("Score 2 THREE-POINTERS"))
    last = bracket.by_uid("T013")
    check("T013's final is Bird and McHale",
          last.rounds[3].opponents == ["037_Larry_Bird_C", "036_Kevin_McHale_C"],
          ", ".join(last.rounds[3].opponents))
    check("every 8th, 4th and semi is 3 minutes, every final 5",
          all(r.minutes == (5 if r.index == 3 else 3)
              for t in bracket.tournaments for r in t.rounds))

    # ------------------------------------------------------------ round trip
    print("\nround trip")
    check("rebuilds the shipped package byte for byte",
          campaign.apply_campaign(ORIGINAL) == ORIGINAL, f"{len(ORIGINAL):,} bytes")
    check("rebuilds it byte for byte twice",
          campaign.apply_campaign(campaign.apply_campaign(ORIGINAL)) == ORIGINAL)

    # ----------------------------------------------------------------- edits
    print("\nedits")
    swap = {"T001": {"rounds": {0: {"Opponents": ["037_Larry_Bird_C",
                                                  "036_Kevin_McHale_C"]}}}}
    swapped = campaign.apply_campaign(ORIGINAL, swap)
    after = campaign.read_campaign(swapped)
    check("an opponent swap lands",
          after.by_uid("T001").rounds[0].opponents == ["037_Larry_Bird_C",
                                                       "036_Kevin_McHale_C"])
    check("a fixed-width swap does not resize the package",
          len(swapped) == len(ORIGINAL), f"{len(swapped) - len(ORIGINAL)} bytes")
    check("nothing else in the bracket moves",
          [r.opponents for t in after.tournaments for r in t.rounds][1:]
          == [r.opponents for t in bracket.tournaments for r in t.rounds][1:])

    rules = {"T001": {"CrazyEventToUnlock": "ECrazyEvents::CE_Fire",
                      "rounds": {0: {"RoundAILevel": "EAILevel::AIL_T13_Final",
                                     "RoundRarity": "EPlayerRarity::PR_Legendary",
                                     "MatchDuration": "EMatchTimeConfigs::MTC_5Mins",
                                     "ChallengeType":
                                         "ETournamentChallengeTypesEnum::TCT_Blocks",
                                     "ChallengeValue": 1}}}}
    ruled = campaign.read_campaign(campaign.apply_campaign(ORIGINAL, rules))
    edited = ruled.by_uid("T001")
    check("the round rules land",
          edited.rounds[0].ai_level == "EAILevel::AIL_T13_Final"
          and edited.rounds[0].minutes == 5
          and edited.rounds[0].enums["RoundRarity"] == "EPlayerRarity::PR_Legendary"
          and edited.rounds[0].challenge_value == 1)
    check("the Crazy Event lands",
          edited.enums["CrazyEventToUnlock"] == "ECrazyEvents::CE_Fire")

    long_text = "Perform 1 BLOCK in a game, and then do it several more times."
    grown = campaign.apply_campaign(
        ORIGINAL, {"T001": {"rounds": {0: {"ChallengeDescription": long_text}}}})
    check("a longer description resizes the package",
          len(grown) > len(ORIGINAL), f"+{len(grown) - len(ORIGINAL)} bytes")
    check("and reads back",
          campaign.read_campaign(grown).by_uid("T001").rounds[0].description == long_text)
    check("a description edit leaves the rest of the file valid",
          len(campaign.read_campaign(grown).tournaments) == 13)

    check("an added player can be put in the bracket",
          campaign.read_campaign(campaign.apply_campaign(
              ORIGINAL, {"T002": {"rounds": {3: {"Opponents": ["999_Nobody_C",
                                                               "037_Larry_Bird_C"]}}}})
          ).by_uid("T002").rounds[3].opponents == ["999_Nobody_C", "037_Larry_Bird_C"])

    # ---------------------------------------------------------------- limits
    print("\nwhat it refuses")
    check("an enum value the game does not define",
          rejects({"T001": {"rounds": {0: {"RoundAILevel": "EAILevel::AIL_T14"}}}}))
    check("a literal from the wrong enum",
          rejects({"T001": {"rounds": {0: {"RoundRarity": "EAILevel::AIL_T1"}}}}))
    check("a round that does not exist", rejects({"T001": {"rounds": {9: {}}}}))
    check("a tournament that does not exist", rejects({"T099": {}}))
    check("a third opponent",
          rejects({"T001": {"rounds": {0: {"Opponents": ["a_C", "b_C", "c_C"]}}}}))
    check("a field that is not a round setting",
          rejects({"T001": {"rounds": {0: {"Unlocked": True}}}}))
    check("a field that is not a tournament setting",
          rejects({"T001": {"Unlocked": True}}))
    check("an arena that is not one of the game's",
          rejects({"T001": {"Arena": "NotAnArena_C"}}))

    # ------------------------------------------------------- swap (reorder)
    print("\nswap")
    camp = campaign.read_campaign(ORIGINAL)
    t1, t2 = camp.tournaments[0], camp.tournaments[5]
    swapped = campaign.swap_tournaments(camp, {}, t1.uid, t2.uid)
    rebuilt = campaign.read_campaign(campaign.apply_campaign(ORIGINAL, swapped))
    n1, n2 = rebuilt.by_uid(t1.uid), rebuilt.by_uid(t2.uid)
    check("arenas trade places", n1.arena == t2.arena and n2.arena == t1.arena,
          f"{n1.arena} / {n2.arena}")
    check("opponents and difficulty trade places",
          [r.opponents for r in n1.rounds] == [r.opponents for r in t2.rounds]
          and [r.ai_level for r in n2.rounds] == [r.ai_level for r in t1.rounds])
    check("each slot keeps its own enum, rewards and round names",
          n1.enums == t1.enums and n1.packs == t1.packs
          and [r.enums["Round"] for r in n1.rounds] == [r.enums["Round"] for r in t1.rounds])
    check("the rest of the bracket is untouched",
          all(rebuilt.tournaments[i].rounds == camp.tournaments[i].rounds
              for i in range(len(camp.tournaments)) if i not in (0, 5)))
    check("swapping back gives no edits at all",
          campaign.swap_tournaments(camp, swapped, t1.uid, t2.uid) == {})
    own = {t1.uid: {"rounds": {0: {"ChallengeValue": 7}}}, "T013": {"Arena": t1.arena}}
    both = campaign.swap_tournaments(camp, own, t1.uid, t2.uid)
    check("an edit travels with its tournament",
          both[t2.uid]["rounds"][0]["ChallengeValue"] == 7 and both["T013"] == own["T013"]
          and own == {t1.uid: {"rounds": {0: {"ChallengeValue": 7}}},
                      "T013": {"Arena": t1.arena}})

    # -------------------------------------------------- through the manager
    print("\napply and restore")
    try:
        mm.apply_campaign(swap)
        check("one asset is modded", mm.mod_count == 1
              and mm.mod_record(DEFAULT_CONTENT).kind == modmanager.CAMPAIGN)
        check("the pak is written", mm.mod_pak_path.is_file())
        check("the manager reads the edit back",
              mm.campaign().by_uid("T001").rounds[0].opponents[0] == "037_Larry_Bird_C")
        check("the shipped bracket is still available",
              mm.shipped_campaign().by_uid("T001").rounds[0].opponents[0]
              == "009_Chauncey_Billups_C")
        check("the edits survive a reload",
              modmanager.ModManager(root).campaign_edits().get("T001") is not None)

        # The composition case. Before the campaign work these three features
        # each rebuilt NBDefaultContent from the shipped original, so whichever
        # was applied last silently undid the other two.
        print("\nsharing NBDefaultContent")
        donor = mm.donor_candidates()[0]
        added = mm.add_player(donor.asset, "Test", "Guy").asset
        values = dict(mm.slider_stock())
        values["PerfectShotThreshold"] = values["PerfectShotThreshold"] + 0.05
        mm.apply_sliders(values)

        listing = rosteradd.read_roster_list(mm.read_effective(DEFAULT_CONTENT))
        check("the added player survives a slider set",
              listing.has(rosteradd.package_path_of(added)),
              f"{listing.count} roster entries")
        check("the campaign edit survives both",
              mm.campaign().by_uid("T001").rounds[0].opponents[0] == "037_Larry_Bird_C")
        current = sliders.read_current(mm.read_effective)
        check("the slider survives both",
              abs(current["PerfectShotThreshold"] - values["PerfectShotThreshold"]) < 1e-6,
              f"{current['PerfectShotThreshold']:.3f}")

        mm.restore_sliders()
        check("restoring the sliders keeps the player and the campaign edit",
              rosteradd.read_roster_list(mm.read_effective(DEFAULT_CONTENT))
              .has(rosteradd.package_path_of(added))
              and mm.campaign().by_uid("T001").rounds[0].opponents[0] == "037_Larry_Bird_C")

        mm.restore_campaign()
        check("restoring the campaign keeps the player",
              rosteradd.read_roster_list(mm.read_effective(DEFAULT_CONTENT))
              .has(rosteradd.package_path_of(added)))
        check("and puts the shipped bracket back",
              mm.campaign().by_uid("T001").rounds[0].opponents[0]
              == "009_Chauncey_Billups_C")
        check("the campaign state file is gone", not mm.campaign_edits())
    finally:
        mm.restore_all()

    check("install left clean", mm.mod_count == 0 and not mm.mod_pak_path.exists())

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
