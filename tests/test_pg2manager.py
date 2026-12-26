"""The PG2 manager: store, staging, Save, undo, restore points, profiles, packs.

Reads the installed game's paks; the pak, save and Game.ini it writes are all
in a temporary folder.

    python tests/test_pg2manager.py
"""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

_REAL_SAVE = Path(os.environ.get("LOCALAPPDATA", "")) / \
    "NBAPlaygrounds2/Saved/SaveGames/NBA2KPlaygrounds2.sav"
_TMP = Path(tempfile.mkdtemp(prefix="nbapg_pg2man_"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from nbapg import pg2, pg2clothes, pg2gameplay as gp, pg2manager, pg2pkg, pg2roster, pg2save, realplayer, upak  # noqa: E402
from pg2_save_copy import copy_save  # noqa: E402

ROOT = pg2.resolve_pg2_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")
FAILURES: list[str] = []
P = "Characters/Blueprints/Parameters/"
LEBRON, CURRY = P + "104_LeBron_James", P + "124_Stephen_Curry"
LOGO = "UI/Textures/TeamLogos/T_ChicagoBulls"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def refused(name: str, call, *errors) -> None:
    try:
        call()
    except errors or (Exception,):
        check(name, True)
    else:
        check(name, False, "was accepted")


def make(name: str) -> pg2manager.PG2Manager:
    base = _TMP / name
    base.mkdir(exist_ok=True)
    save = base / "save.sav"
    if not save.exists() and _REAL_SAVE.is_file():
        copy_save(_REAL_SAVE, save, keep=40)
    return pg2manager.PG2Manager(ROOT, base / "store", base / "mod.pak", save, base / "Game.ini")


def pak_names(path: Path) -> set[str]:
    mount, entries = upak.read_index(str(path))
    return {(mount + n).split("/Content/")[-1] for n in entries}


def main() -> int:
    if ROOT is None:
        print("PG2 is not installed: skipped")
        return 0
    pg2manager.game_running = lambda: False
    real_pak = pg2.pg2_paks_dir(ROOT) / pg2pkg.MOD_PAK_NAME
    real_before = (real_pak.exists(), real_pak.exists() and real_pak.stat().st_mtime)

    print("store")
    refused("a separate store needs its own game paths",
            lambda: pg2manager.PG2Manager(ROOT, _TMP / "x"), ValueError)
    m = make("a")
    players = {p.asset: p for p in m.roster.players()}
    lebron = next(a for a in players if a.endswith("_LeBron_James"))
    curry = next(a for a in players if a.endswith("_Stephen_Curry"))
    logo = next(t.path for t in m.texture_index() if t.category == "Team Logos")
    check("starts clean", not m.pending and not m.counts() and not m.pak_path.exists())
    check("saving nothing writes no pak", m.commit() == [] and not m.pak_path.exists())

    print("staging")
    m.roster.edit(lebron, {}, {"last_name": "TEST", "team": "ChicagoBulls"})
    m.roster_changed("Edit LeBron")
    m.set_values("rules", {"MapMatchTimeSetting[1].TimeValue": "60"})
    m.set_values("physics", dict(list(m.shipped_values("physics").items())[:3]))
    check("values equal to shipped are dropped", not m.values["physics"])
    m.set_camera("original", {"FieldOfView": "60"})
    tip = next(iter(m.shipped_values("tips")))
    m.set_values("tips", {tip: "HELLO"})
    m.replace_textures({logo: Image.new("RGBA", (64, 64), (0, 200, 60, 255))})
    check("edits wait for Save", m.pending == {"pak"} and not m.pak_path.exists())
    check("undo names the edit", m.history.undo_label() == "Texture")
    m.undo()
    check("undo takes the texture back", logo not in m.files)
    m.redo()
    check("redo brings it back", logo in m.files
          and m.texture_image(logo).getpixel((5, 5))[1] > 150)
    check("the original is still readable",
          m.texture_image(logo, True).tobytes() != m.texture_image(logo).tobytes())
    refused("a bad rule is refused",
            lambda: m.set_values("rules", {"MapMatchTimeSetting[1].TimeValue": "x"}))
    m.close()
    m = make("a")
    check("unsaved edits survive a restart", m.pending == {"pak"}
          and m.roster.identity(lebron)["last_name"] == "TEST" and m.history.can_undo())

    print("save")
    done = m.commit()
    names = pak_names(m.pak_path)
    check("Save writes the pak", "mods" in done and not m.pending, str(done))
    for want in (lebron, logo, gp.GAMEPLAY_ASSET, "Actors/Camera/OriginalMatchCamera",
                 "Localization/StringTables/Game/Loc_Tips"):
        check(f"pak has {want.rsplit('/', 1)[-1]}", want + ".uasset" in names)
    check("overview is healthy", m.overview()["pak_ok"], m.overview()["pak_note"])
    check("a restore point was taken", len(m.points.list()) == 2)
    first = m.points.list()[0].id
    m.roster.edit(curry, {}, {"last_name": "GONE"})
    m.roster_changed("Edit Curry")
    m.discard()
    check("discard goes back to the last Save", not m.pending
          and m.roster.identity(curry)["last_name"] == "Curry"
          and m.roster.identity(lebron)["last_name"] == "TEST")

    print("shared assets")
    rule_only = gp.pak_files(gp.build_targets(m.reader, {}))
    check("empty build is empty", rule_only == {})
    speed = next(s for s in gp.ALL_SLIDERS.values() if s.group == gp.GROUP_CONTENT)
    shipped = m.shipped_values("sliders")[speed.id]
    m.set_sliders({speed.id: speed.maximum if shipped != speed.maximum else speed.minimum})
    built = m.build()
    pair = (built[gp.GAMEPLAY_ASSET + ".uasset"], built[gp.GAMEPLAY_ASSET + ".uexp"])
    both = gp.effective(lambda p: pair if p == gp.GAMEPLAY_ASSET else m.reader(p),
                        gp.GAMEPLAY_ASSET, "", ["MapMatchTimeSetting[1].TimeValue", speed.id])
    check("a slider and a rule in one asset both hold",
          both["MapMatchTimeSetting[1].TimeValue"] == 60 and both[speed.id] != shipped)
    nba = gp.preset_values(m.reader, "Superstar")
    m.set_sliders(nba)
    m.undo()
    check("undo of a preset", set(m.values["sliders"]) == {speed.id})
    m.commit()

    print("restore points")
    m.go_back_to(first)
    check("going back drops the slider", not m.values["sliders"] and not m.pending)
    check("and rebuilds the pak", m.overview()["pak_ok"])

    print("foreign and damaged paks")
    m.pak_path.write_bytes(b"someone else's")
    check("a changed pak is reported", not m.overview()["pak_ok"])
    m.set_values("tips", {tip: "AGAIN"})
    m.commit()
    kept = list((m.data / "replaced_paks").glob("*.pak"))
    check("it is kept, not lost", len(kept) == 1 and kept[0].read_bytes() == b"someone else's")

    print("save file")
    path = m.save_path()
    if path.is_file():
        before = path.read_bytes()
        uid, xp = next(iter(m.experience().items()))
        m.set_experience(uid, xp + 111)
        check("XP waits for Save", "save" in m.pending and path.read_bytes() == before)
        m.undo()
        check("XP can be undone", not m.pending)
        m.redo()
        m.commit()
        after = pg2save.load(path)
        check("XP reaches the save", after.by_id[uid].experience == xp + 111 and after.digest_ok
              and len(after.data) == len(before))
        check("the old save is backed up", any((m.data / "save_backups").iterdir()))
        counts = m.unlock_counts()
        earnable = {u: free for u, _, free in m._earnable()}
        never = {p.uid for p in m.roster.players() if p.in_roster and not p.in_packs}
        check("most players are locked in the test save", counts["locked"] > 400, str(counts))
        check("players that packs never hold are not offered",
              never and not never & set(earnable), f"{len(earnable)} earnable, {len(never)} not")
        check("nobody is offered under a paid DLC",
              all(pg2save.is_free(free) for free in earnable.values()))
        gold = {p.uid: m.rank_xp(p.rarity)[1] for p in m.roster.players()}
        rich = next(iter(m.experience()))
        m.set_experience(rich, 9000)
        m.set_unlock(True)
        raised = m.max_experience()
        check("maxing out waits for Save and can be undone",
              raised >= counts["locked"] and "save" in m.pending
              and m.max_experience() == 0, str(raised))
        m.undo()
        check("undo takes back only the maxing", m.xp == {rich: 9000} and m.unlock)
        m.redo()
        kept = path.read_bytes()
        m.commit()
        full = pg2save.load(path)
        check("Save makes everyone gold, the newly unlocked too, and lowers nobody",
              full.digest_ok and set(earnable) <= set(full.by_id)
              and all(c.experience >= gold[u] for u, c in full.by_id.items() if u in gold)
              and full.by_id[rich].experience == 9000)
        check("each rarity gets its own total",
              {full.by_id[u].experience for u in earnable if u != rich} == {900, 1300, 1800})
        m.values["sliders"]["ExperienceToLevelUpCharacter[0].Gold"] = 2000
        check("a changed gold rank is followed", m.rank_xp("Common") == (600, 2000))
        del m.values["sliders"]["ExperienceToLevelUpCharacter[0].Gold"]
        path.write_bytes(kept)
        before = path.read_bytes()
        m.set_unlock(True)
        check("the unlock waits for Save", m.pending == {"save"} | (m.pending & {"pak"})
              and "save" in m.pending and path.read_bytes() == before)
        m.undo()
        check("it can be undone", not m.unlock and not m.pending)
        m.redo()
        m.commit()
        after = pg2save.load(path)
        old = pg2save.PG2Save(before)
        check("Save unlocks them all, once", after.digest_ok and not m.unlock and not m.pending
              and len(after.characters) == len(old.characters) + counts["locked"]
              and m.unlock_counts()["locked"] == 0)
        check("each under his own free content, the others as they were",
              all((after.by_id[u].experience, after.by_id[u].bloodlines)
                  == (c.experience, c.bloodlines) for u, c in old.by_id.items())
              and all(after.by_id[u].bloodlines == (free,) for u, free in earnable.items()
                      if u not in old.by_id))
        before, mine = path.read_bytes(), set(after.clothes)
        counts = m.clothes_counts()
        check("clothes are counted", counts["all"] > 400 and counts["given"] == 0
              and counts["locked"] == counts["all"] - len(mine & set(m._closet())), str(counts))
        m.set_clothes(True)
        check("clothes wait for Save", "save" in m.pending and path.read_bytes() == before)
        m.commit()
        given = pg2save.load(path)
        check("Save unlocks all clothes", given.digest_ok and not m.pending
              and len(given.clothes) == len(set(given.clothes)) == len(mine | set(m._closet()))
              and given.experience_map() == after.experience_map(), str(m.clothes_counts()))
        m.set_clothes(False)
        m.commit()
        check("and takes back only those", path.read_bytes() == before
              and m.clothes_counts() == counts)
        closet, given = m.closet(), m.clothes_counts()["given"]
        plain = {k: next(i for i, g in closet.items() if g.item.kind == k and g.level == 1
                         and not g.only and i not in mine) for k in ("Shirt", "Jacket", "Shoes",
                                                                     "Outfit")}
        two = list(m.outfits_worn())[:2]
        check("dressing changes both", m.dress(two, [plain["Shirt"], plain["Shoes"]]) == 2)
        check("it waits for Save", "save" in m.pending and path.read_bytes() == before)
        m.dress(two[:1], [plain["Jacket"]])
        check("a jacket replaces the shirt, not the shoes",
              m.outfits_worn()[two[0]] == [plain["Shoes"], plain["Jacket"]])
        m.commit()
        worn = pg2save.load(path)
        check("the save has what they wear, and the pieces are unlocked",
              worn.digest_ok and not m.outfits
              and worn.by_id[two[0]].worn == (plain["Shoes"], plain["Jacket"])
              and worn.by_id[two[1]].worn == (plain["Shirt"], plain["Shoes"])
              and {plain["Shirt"], plain["Shoes"], plain["Jacket"]} <= set(worn.clothes)
              and m.clothes_counts()["given"] == given + 3)
        check("nobody else is touched", all(not c.worn for u, c in worn.by_id.items()
                                            if u not in two)
              and worn.experience_map() == after.experience_map())
        star = next(i for i, g in closet.items() if g.only and not set(g.only) & set(two))
        poor = next(u for u, xp in m.experience().items() if xp < 600)
        gold = next(i for i, g in closet.items() if g.level == 3)
        for label, who, items in (("another star's outfit", two[0], [star]),
                                  ("a gold piece on a bronze player", poor, [gold]),
                                  ("two pieces in one place", two[0],
                                   [plain["Shirt"], plain["Outfit"]]),
                                  ("a player not owned", "01CH0999", [plain["Shirt"]])):
            refused(label, lambda: m.dress([who], items), pg2manager.PG2ManagerError)
        m.dress(two, [])
        m.set_clothes(False)
        m.commit()
        check("back to the uniform gives the old save back", path.read_bytes() == before)
        shirt = next(b for b in pg2clothes.bases(m.archive) if b.kind == "Shorts")
        picture = {"Diffuse": Image.new("RGBA", (256, 256), (200, 20, 30, 255))}
        made = m.add_clothes(shirt.asset, "Red shorts", picture)
        second = m.add_clothes(shirt.asset, "More shorts", picture)
        check("own clothes are numbered apart", made.item_id != second.item_id
              and m.counts()["added clothing"] == 2, made.item_id)
        m.export_pack(m.data / "own.pg2pack", "Own")
        m.commit()
        check("own clothes reach the pak and the save", made.item_id in pg2save.load(path).clothes
              and any(made.asset in n for n in pak_names(m.pak_path)))
        m.remove_clothes(second.item_id)
        m.remove_clothes(made.item_id)
        check("removing them deletes their files",
              not [r for r in m.files.values() if r["kind"] == "clothes"])
        m.commit()
        check("and gives the old save back", path.read_bytes() == before)
        m.install_pack(m.data / "own.pg2pack")
        check("a pack brings own clothes", [r.item_id for r in m.made_clothes]
              == [made.item_id, second.item_id])
        m.discard()
        check("and they can be discarded", not m.made_clothes)
        refused("no XP for a player not owned", lambda: m.set_experience("01CH0999", 5),
                pg2manager.PG2ManagerError)
    ini_key = "IntroRoundSeconds"
    m.set_values("ini", {ini_key: "7"})
    m.commit()
    check("Game.ini gets the setting", ini_key in m.ini_path.read_text())
    kept = [line for line in m.ini_path.read_text().splitlines() if not line.startswith(";")]
    m.ini_path.write_text("\n".join(kept) + "\n")       # PG2 drops comments when it runs
    m.set_values("ini", {})
    m.commit()
    check("and loses it again", not m.ini_path.exists())

    print("Real Player %")
    m.commit()
    plain = m.build()
    m.set_real_player(True)
    built = m.build()
    check("it adds the screen, and Save would write it", "pak" in m.pending
          and realplayer.PG2_SCREEN + ".uasset" in built and plain != built)
    m.commit()
    check("it is kept when the store is read again", make(m.data.parent.name).real_player)
    m.set_real_player(False)
    check("off is what was there before", m.build() == plain)
    m.commit()

    print("added players")
    added = m.roster.add_player(curry, "Test", "Player", team="ChicagoBulls")
    m.roster_changed("Add player")
    m.commit()
    check("an added player is packed", added + ".uasset" in pak_names(m.pak_path)
          and pg2roster.ROSTER_LIST + ".uasset" in pak_names(m.pak_path))
    m.restore_everything()
    check("Restore everything keeps them", added in m.roster.added
          and set(m.counts()) == {"added player"}, str(m.counts()))
    m.commit()
    if path.is_file():
        uid = next(p.uid for p in m.roster.players() if p.asset == added)
        without = path.read_bytes()
        save = pg2save.load(path)
        save.unlock([(uid, "Test Player", "CoreGame")])
        save.write(path, m.data / "save_backups")
        played = path.read_bytes()
        m.set_values("tips", {tip: "THIRD"})
        m.remove_added(added)
        check("removing a player the save has waits for Save", path.read_bytes() == played)
        m.commit()
        check("then he leaves the pak and the save",
              added + ".uasset" not in pak_names(m.pak_path) and path.read_bytes() == without)
        path.write_bytes(played)                    # an older save comes back
        m.commit()
        check("an older save is cleaned at the next Save", path.read_bytes() == without)
        added = m.roster.add_player(curry, "Test", "Player", team="ChicagoBulls")
        m.roster_changed("Add player")          # the pack below carries him
        m.commit()

    print("profiles")
    m.save_profile("One")
    m.set_values("tips", {tip: "PROFILE TWO"})
    refused("no switch with unsaved edits", lambda: m.switch_profile("One"),
            pg2manager.PG2ManagerError)
    m.commit()
    m.save_profile("Two")
    m.switch_profile("One")
    check("switching loads the other setup", m.values["tips"][tip] == "THIRD"
          and m.profiles.active() == "One" and m.overview()["pak_ok"])
    m.switch_profile("Two")
    check("and back", m.values["tips"][tip] == "PROFILE TWO")

    print("packs")
    pack = _TMP / "p.pg2mod"
    m.replace_textures({logo: Image.new("RGBA", (64, 64), (0, 200, 60, 255))})
    m.set_season_teams({"BostonCeltics": {"power": 1}})
    m.export_pack(pack, "Mine")
    b = make("b")
    b.set_values("rules", {"MapMatchTimeSetting[1].TimeValue": "90"})
    taken = b.roster.add_player(lebron, "Slot", "Taken")
    b.roster_changed("Add player")
    steps = len(b.history.entries)
    b.install_pack(pack)
    check("a pack is one undo step", len(b.history.entries) == steps + 1)
    check("a pack merges", logo in b.files and b.values["rules"] and b.values["season_teams"]
          and b.values["tips"][tip] == "PROFILE TWO")
    check("a taken slot is moved", len(b.roster.added) == 2 and taken in b.roster.added
          and len({p.index for p in b.roster.players() if p.asset in b.roster.added}) == 2)
    b.commit()
    state = b._state()
    for name, change in (("path", {"../../evil": {"kind": "texture", "exts": [".uasset"]}}),
                         ("extension", {logo: {"kind": "texture", "exts": ["/../x"]}})):
        bad = _TMP / f"{name}.pg2mod"
        blob = m.read_pack(pack)
        blob["files"] = change
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("pack.json", __import__("json").dumps(blob))
        refused(f"a pack with a bad {name} is refused", lambda p=bad: b.install_pack(p),
                pg2manager.PG2ManagerError)
        check("and changes nothing", b._state() == state and not b.pending)
    m.close()
    b.close()

    check("the real mod pak was never touched",
          (real_pak.exists(), real_pak.exists() and real_pak.stat().st_mtime) == real_before)
    print(f"\n{len(FAILURES)} failure(s): {FAILURES}" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    raise SystemExit(code)
