"""NBA Playgrounds 2 roster and save parsing and editing, on the real install.

Reads the PG2 paks and a copy of the save held in memory. Writes nothing
outside a temporary folder. Run:
    python tests/test_pg2roster.py
"""

from __future__ import annotations

import hashlib
import os
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import pg2, pg2roster as pr, pg2save, upackage

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def raises(fn) -> bool:
    try:
        fn()
    except pr.PG2RosterError:
        return True
    return False


def snapshot(files: pr.Files) -> dict:
    """Every property's bytes, with table indices turned into names.

    Name and import numbers may move in a rebuild, so raw 4-byte values that
    are indices are compared by what they point at.
    """
    bp = pr.parse_player(*files)
    out = {}
    for p in bp.properties:
        raw = bp.blob[p.value_at:p.value_at + p.size]
        if p.type in ("ObjectProperty", "EnumProperty", "SoftObjectProperty"):
            raw = bp._decode(p)
        out[p.name, p.array_index] = (p.type, p.extra, raw)
    return out


def structure_ok(files: pr.Files) -> str:
    """Independent checks of a rebuilt pair; returns a problem or ""."""
    uasset, uexp = files
    pkg = pg2.read_package_420(uasset, uexp)
    v = pkg.values
    if v["total_header_size"] != len(uasset):
        return "header size"
    if v["bulk_data_start_offset"] != len(uasset) + len(uexp) - 4:
        return "bulk data start"
    if uexp[-4:] != struct.pack("<I", pg2.PACKAGE_FILE_TAG):
        return "end tag"
    at = v["total_header_size"]
    for e in pkg.exports:
        if e.serial_offset != at:
            return "export offsets"
        at += e.serial_size
    if v["preload_offset"] + 4 * v["preload_count"] != len(uasset):
        return "preload table"
    used = 0
    for i in range(len(pkg.exports)):
        first, *counts = struct.unpack_from("<5i", uasset, v["export_offset"] + 104 * i + 84)
        if sum(counts) and first != used:
            return "dependency ranges"
        used += sum(counts)
    if used != v["preload_count"]:
        return "dependency count"
    p = v["name_offset"]
    for name in pkg.names:
        p += upackage.decode_fstring(uasset, p)[1]
        if struct.unpack_from("<HH", uasset, p) != upackage.name_hashes(name):
            return f"hash of {name}"
        p += 4
    return ""


def main() -> int:
    root = pg2.resolve_pg2_root()
    if root is None:
        print("NBA Playgrounds 2 not found; cannot run verification.")
        return 2
    archive = pg2.PG2Archive(root)
    r = pr.PG2Roster(archive)

    print("roster discovery")
    players = r.players()
    check("every player blueprint parses", len(players) == 526, f"{len(players)} players")
    check("521 are in the game's roster list", sum(p.in_roster for p in players) == 521)
    core = pr.read_roster_list(*r.read(pr.CORE_LIST))
    full = pr.read_roster_list(*r.read(pr.ROSTER_LIST))
    check("the 49-player core list is a subset", len(core) == 49 and set(core) <= set(full))
    check("every player has a name and a team",
          all(p.name and p.team for p in players))
    check("save ids follow the slot number",
          all(p.uid == f"01CH{p.index:04d}" and p.file_name.startswith(f"{p.index:03d}_")
              for p in players))
    teams = r.teams()
    check("32 teams, in the game's order", len(teams) == 32 and teams[0].team == "AtlantaHawks",
          f"{len(teams)}")
    check("every player's team is one of them",
          {p.team for p in players} <= {t.team for t in teams})
    by = {p.file_name: p for p in players}
    lebron = by["104_LeBron_James"]
    f = r.fields(lebron.asset)
    card = {k: f[k].value for k in pr.RATING_KEYS}
    check("LeBron James reads correctly",
          (lebron.name, lebron.team, f["HeightFeet"].value, f["HeightInches"].value,
           f["Weight"].value) == ("LeBron James", "ClevelandCavaliers", 6, 8, 250)
          and card == {"DNK": 75, "PT3": 58, "PT2": 67, "STL": 51, "BLK": 31, "SPD": 62,
                       "STM": 63, "RBD": 43}, str(card))
    check("trivia comes from the string table",
          len(r.identity(lebron.asset)["facts"]) > 40)
    check("only the trivia-less entries lack facts",
          sum(1 for p in players if not r.identity(p.asset)["facts"]) < 15,
          str(sum(1 for p in players if not r.identity(p.asset)["facts"])))

    print("\ninheritance")
    shaq, miami = by["050_Shaquille_O_Neal"], by["301_Shaquille_O_Neal_MIAMI"]
    fm = r.fields(miami.asset)
    check("alternate team entry inherits from the main one",
          miami.parent == shaq.asset and fm["Weight"].inherited
          and fm["Weight"].source == shaq.asset
          and fm["Weight"].value == r.fields(shaq.asset)["Weight"].value)
    check("and keeps its own team and ratings",
          miami.team == "MiamiHeat" and not fm["DNK"].inherited)
    check("a player with no Team is a Hawk", by["589_Trae_Young"].team == "AtlantaHawks")
    check("missing inches mean zero",
          r.fields(by["001_Allen_Iverson"].asset)["HeightInches"].value == 0)
    check("shared ranges match the built-in table",
          all(fm[s.key].value == s.shipped[0] for s in pr.FIELDS if s.group == pr.RANGES))

    print("\nfield limits against the shipped data")
    bad, seen = [], {}
    for p in players:
        bp = pr.parse_player(*r.read(p.asset))
        for s in pr.FIELDS:
            v = bp.get(s.key)
            if v is None:
                continue
            if s.kind in ("int", "float"):
                lo, hi = seen.get(s.key, (v, v))
                seen[s.key] = (min(lo, v), max(hi, v))
                if not s.minimum <= v <= s.maximum:
                    bad.append((p.file_name, s.key, v))
            elif s.kind == "enum" and v not in s.choices:
                bad.append((p.file_name, s.key, v))
    check("every shipped value is inside its limits", not bad, str(bad[:3]))
    off = [(k, v, pr.ALL_FIELDS[k].shipped) for k, v in seen.items()
           if pr.ALL_FIELDS[k].group in (pr.RATINGS, pr.SEASON, pr.BODY)
           and [round(x, 1) for x in v] != [round(x, 1) for x in pr.ALL_FIELDS[k].shipped]]
    check("documented ranges are the real ones", not off, str(off[:3]))

    print("\nrebuilding")
    assets = [p.asset for p in players] + [t.asset for t in teams] + [
        pr.DEFAULT_PLAYER, pr.ROSTER_LIST, pr.CORE_LIST]
    same = hashes = 0
    for a in assets:
        files = archive.read_file(a + ".uasset"), archive.read_file(a + ".uexp")
        same += pr.PlayerEditor(*files).to_files() == files
        hashes += structure_ok(files) == ""
    check("unedited files rebuild byte for byte", same == len(assets), f"{same}/{len(assets)}")
    check("the structure checks accept every shipped file", hashes == len(assets),
          f"{hashes}/{len(assets)}")

    print("\nedits on every player")
    edits = {"DNK": 31, "SPD": 90, "Weight": 201, "HeightInches": 3, "Blocks": 1.5,
             "BodyType": "TallSlim", "CharacterForce": "Weak", "bIsPivot": True,
             "bIsLeftHanded": False, "TotalStamina": 1500, "SprintSpeed.high": 900}
    identity = {"first_name": "Zoë", "last_name": "Test Player", "short_name": "Z. Test",
                "team": "SeattleSuperSonics", "facts": "New facts.", "did_you_know": "Dýk"}
    touched = {"DNK", "SPD", "Weight", "HeightInches", "Blocks", "BodyType", "CharacterForce",
               "bIsPivot", "bIsLeftHanded", "TotalStamina", "CharacterName",
               "ShortCharacterName", "Team", "Facts", "DidYouKnow"}
    wrong, collateral, broken = [], [], []
    for p in players:
        files = r.read(p.asset)
        out = pr.edit_player(*files, edits, identity)
        bp = pr.parse_player(*out)
        got = {k: bp.get(k) for k in edits}
        if (any(got[k] != v for k, v in edits.items()) or bp.team != "SeattleSuperSonics"
                or bp.value("CharacterName") != "Zoë Test Player"
                or bp.text("Facts") != ("text", "New facts.")
                or bp.text("DidYouKnow") != ("text", "Dýk")
                or bp.get("SprintSpeed.low") != 500):
            wrong.append(p.file_name)
        a, b = snapshot(files), snapshot(out)
        keep = {k for k in set(a) | set(b)
                if k[0] not in touched and k != (pr.RANGE_PROPERTY, 2)}
        if any(a.get(k) != b.get(k) for k in keep):
            collateral.append(p.file_name)
        problem = structure_ok(out)
        if problem:
            broken.append((p.file_name, problem))
    check("all edits read back", not wrong, str(wrong[:3]))
    check("no other property changed", not collateral, str(collateral[:3]))
    check("rebuilt files are well formed", not broken, str(broken[:3]))

    files = r.read(lebron.asset)
    ua, ue = pr.edit_player(*files, {"DNK": 40})
    diff = [i for i, (x, y) in enumerate(zip(files[1], ue)) if x != y]
    check("changing a stored number touches only its bytes",
          ua == files[0] and len(ue) == len(files[1]) and 1 <= len(diff) <= 4, str(diff))
    check("no edits, no change", pr.edit_player(*files) == files)
    trae = by["589_Trae_Young"]
    pkg = pg2.read_package_420(*pr.edit_player(*r.read(trae.asset), {}, {"team": "BostonCeltics"}))
    v = pkg.values
    check("a new team import is preloaded for a player who had none",
          v["preload_count"] == 1 + r.archive.package(trae.asset).values["preload_count"]
          and pkg.imports[-2].object_name == "BostonCeltics_C")
    check("bad input is refused",
          raises(lambda: pr.edit_player(*files, {"Nope": 1}))
          and raises(lambda: pr.edit_player(*files, {"BodyType": "Huge"}))
          and raises(lambda: pr.edit_player(*files, {"DNK": "abc"}))
          and raises(lambda: r.edit(lebron.asset, identity={"team": "Nowhere"})))

    print("\nstaged roster")
    check("a shipped value stages nothing", not r.edit(lebron.asset, {"DNK": 75}) and not r.build())
    r.edit(lebron.asset, {"DNK": 200}, {"last_name": "Jones"})
    check("values are clamped and halves of a name combine",
          r.fields(lebron.asset)["DNK"].value == 99
          and r.identity(lebron.asset)["first_name"] == "LeBron"
          and r.identity(lebron.asset)["last_name"] == "Jones")
    r.edit(shaq.asset, {"Weight": 400})
    check("an edit reaches the entries that inherit it",
          r.fields(miami.asset)["Weight"].value == 400)
    r.edit(miami.asset, {}, {"first_name": "Big"})
    check("an inherited name can be changed", r.identity(miami.asset)["first_name"] == "Big"
          and r.identity(miami.asset)["last_name"] == "O'Neal", str(r.identity(miami.asset))[:80])
    check("moving players between teams",
          r.move_players_to_team([lebron.asset, trae.asset], "Chicago Bulls") == 2
          and {r.identity(a)["team"] for a in (lebron.asset, trae.asset)} == {"ChicagoBulls"})
    r.rename_team("ChicagoBulls", "Chicago Testers")
    check("team names", r.find_team("Chicago Testers") == "ChicagoBulls")
    built = r.build()
    check("build holds a pair per change", len(built) == 10 and all(
        k in archive.files for k in built), str(len(built)))
    team = pr.parse_player(*(built["Teams/Blueprints/ChicagoBulls" + e]
                             for e in (".uasset", ".uexp")))
    check("team rename is written", team.text("Name") == ("text", "Chicago Testers")
          and team.text("ShortName") == ("text", "C. Bulls"))
    check("state survives a round trip", pr.PG2Roster(archive, r.state()).build() == built)
    r.copy_player(by["120_Stephen_Curry"].asset, trae.asset)
    a, b = r.fields(by["120_Stephen_Curry"].asset), r.fields(trae.asset)
    check("copying a player copies every field", all(a[k].value == b[k].value for k in a))

    with tempfile.TemporaryDirectory() as tmp:
        for ext in ("json", "csv"):
            path = Path(tmp) / f"r.{ext}"
            n = r.export(path)
            again = pr.PG2Roster(archive)
            done = again.import_file(path)
            ok = all(pr.same_value(f.spec, f.value, again.fields(p.asset)[k].value)
                     for p in r.players() for k, f in r.fields(p.asset).items())
            check(f"{ext} export and import", n == 526 and ok and not done["errors"]
                  and not done["unmatched"], f"{done['applied']} applied")
            clean = pr.PG2Roster(archive)
            clean.export(path)
            done = clean.import_file(path)
            check(f"unedited {ext} changes nothing",
                  not clean.edits and done["unchanged"] == 526, str(list(clean.edits)[:3]))
        sheet = Path(tmp) / "sheet.csv"
        sheet.write_text("player,current_team,team,DNK\nstephen curry,,Miami Heat,60\n"
                         "Nobody Here,,,1\n", encoding="utf-8")
        done = clean.import_file(sheet)
        check("a hand-written sheet matches by name",
              done["applied"] == 1 and len(done["unmatched"]) == 1
              and clean.identity(by["120_Stephen_Curry"].asset)["team"] == "MiamiHeat")

    x, y = pr.PG2Roster(archive), pr.PG2Roster(archive)
    some = [p.asset for p in players[:40]]
    x.randomize_ratings(some, 7)
    y.randomize_ratings(some, 7)
    check("randomising repeats for the same seed", x.edits == y.edits and len(x.edits) > 30)
    real = pr.real_stats(r.fields(by["077_Dirk_Nowitzki"].asset))
    check("real stats stay inside their ranges", 500 <= real["SprintSpeed"] <= 742,
          f"sprint {real['SprintSpeed']:.0f}")

    print("\nadding a player")
    x = pr.PG2Roster(archive)
    new = x.add_player(by["098_Klay_Thompson"].asset, "Test", "Guard 7", team="Boston Celtics")
    x.edit(new, {"PT3": 99})
    entry = next(p for p in x.players() if p.asset == new)
    check("he appears in the next free slot",
          entry.index == 611 and entry.uid == "01CH0611" and entry.team == "BostonCeltics"
          and x.fields(new)["PT3"].value == 99, new)
    built = x.build()
    listing = pr.read_roster_list(built[pr.ROSTER_LIST + ".uasset"], built[pr.ROSTER_LIST + ".uexp"])
    check("the roster list gains one entry", listing == full + [new])
    pair = built[new + ".uasset"], built[new + ".uexp"]
    pkg = pg2.read_package_420(*pair)
    stem = new.rsplit("/", 1)[-1]
    check("his package names itself",
          [e.object_name for e in pkg.exports] == [f"{stem}_C", f"Default__{stem}_C"]
          and not {"098_Klay_Thompson_C", "Default__098_Klay_Thompson_C",
                   "/Game/Characters/Blueprints/Parameters/098_Klay_Thompson"} & set(pkg.names)
          and pkg.values["package_source"] == upackage.package_source_of(stem))
    klay = archive.package(by["098_Klay_Thompson"].asset)
    check("the file checksum rule matches shipped files",
          klay.values["package_source"] == upackage.package_source_of("098_Klay_Thompson"))
    check("both files are well formed", not structure_ok(pair) and not structure_ok(
        (built[pr.ROSTER_LIST + ".uasset"], built[pr.ROSTER_LIST + ".uexp"])))
    check("he is obtained the way his donor is",
          entry.bloodlines == by["098_Klay_Thompson"].bloodlines)

    print("\nsave file (a copy in memory)")
    path = pg2save.find_save()
    if path is None:
        print("  no save on this PC; skipped")
    else:
        data = path.read_bytes()
        save = pg2save.PG2Save(data)
        check("the leading SHA-1 is a plain digest of the save", save.digest_ok)
        # The user's own added players are saved too, numbered after the shipped ones.
        last = max(p.index for p in players)
        check("every saved player is in the roster",
              all(int(c.character_id[-4:]) > last
                  for c in save.unknown_characters(p.uid for p in players)),
              f"{len(save.characters)}")
        check("untouched save is unchanged", save.to_bytes() == data)
        if save.characters:
            who = save.characters[0]
            want = who.experience + 321
            save.set_experience(who.character_id, want)
            out = save.to_bytes()
            moved = [i for i in range(24, len(data)) if data[i] != out[i]]
            again = pg2save.PG2Save(out)
            check("an XP edit keeps the size and touches only that number",
                  len(out) == len(data) and set(moved) <= set(range(who.offset, who.offset + 4))
                  and again.digest_ok and again.experience_map()[who.character_id] == want
                  and out[:20] == hashlib.sha1(out[24:]).digest())
        check("a player not owned is refused", not save.set_experience("01CH9999", 5))
        new = next((c for c in save.characters if not c.experience
                    and len(c.bloodlines) == 1 and not c.challenges), None)
        if new:
            check("a new entry is byte for byte the game's own",
                  pg2save._entry(new.character_id, new.name, new.bloodlines[0]) in data)
        save = pg2save.PG2Save(data)
        before = len(save.characters)
        extra = [("01CH9998", "Zoë Test", "CoreGame"), ("01CH9999", "B", "FreeContentUpdate002"),
                 (save.characters[0].character_id, "Owned", "CoreGame")]
        check("only players not owned are unlocked", save.unlock(extra) == 2)
        again = pg2save.PG2Save(save.to_bytes())
        check("the longer save reads back whole", again.digest_ok
              and len(again.characters) == before + 2
              and again.by_id["01CH9998"].name == "Zoë Test"
              and again.by_id["01CH9999"].bloodlines == ("FreeContentUpdate002",)
              and again.user_experience == save.user_experience)
        for who in ("DLCUnlockRoster", "DLCAllStar", ""):
            try:
                pg2save.PG2Save(data).unlock([("01CH9997", "Paid", who)])
                check(f"{who or 'no content'} is refused", False)
            except pg2save.SaveError:
                check(f"{who or 'no content'} is refused", True)
    archive.close()

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {', '.join(FAILURES)}")
        return 1
    print("all PG2 roster checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
