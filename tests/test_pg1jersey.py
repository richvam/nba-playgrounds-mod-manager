"""PG1 jerseys with any name and number: made, worn, built, shared, taken off.

    python tests/test_pg1jersey.py [folder for pictures]

Reads the installed game only. The mod store and the pak are in a temp folder.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="nbapg_pg1jersey_"))
_CACHE = Path(os.environ.get("LOCALAPPDATA", "")) / "NBAPlaygroundsModManager/cache"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from nbapg import (appearance, gamepath, jersey, lookview, material, modmanager, modpack,  # noqa: E402
                   pg1_numbers, pg1jersey, pg1look, roster, upak)

ROOT = gamepath.resolve_game_root()
FAILURES: list[str] = []
PLAYERS = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
LEBRON, CURRY = PLAYERS + "104_LeBron_James.uasset", PLAYERS + "120_Stephen_Curry.uasset"


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def refused(work, *args) -> str:
    try:
        work(*args)
    except modmanager.ModManagerError as exc:
        return str(exc)
    return ""


def opened(name: str) -> modmanager.ModManager:
    """A manager whose store and pak are both in the temp folder."""
    here = _TMP / name
    os.environ["LOCALAPPDATA"] = str(here)

    class Manager(modmanager.ModManager):
        @property
        def mod_pak_path(self) -> Path:          # never the game folder
            return here / "test_mod.pak"
    m = Manager(ROOT)
    cache = m.data_dir / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    for file in ("uniforms.json", "letters.npz"):       # slow to make, the same every time
        for source in (_TMP / file, _CACHE / file):
            if source.is_file():
                shutil.copyfile(source, cache / file)
                break
    return m


def worn(m, asset: str) -> dict:
    bp = pg1look.Blueprint(m.read_effective, asset)
    return {"outfit": pg1look.asset_of(bp.get(roster.OUTFIT_MESH)),
            **{side: pg1look.asset_of(bp.get(group)[appearance.CLOTH_MATERIAL])
               for side, group in (("home", appearance.HOME_OUTFIT),
                                   ("away", appearance.AWAY_OUTFIT))}}


def main() -> int:
    if ROOT is None:
        print("NBA Playgrounds is not installed: skipped")
        return 0
    shots = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    before = sorted(p.name for p in gamepath.paks_dir(ROOT).iterdir())
    m = opened("first")

    print("uniforms")
    kits = m.uniforms()
    by = {k.key: k for k in kits}
    check("the uniforms are found", 110 < len(kits) < 140, len(kits))
    check("each has both sides, a family and a wearer", all(
        k.family and k.worn and all(set(w.sheets) == {"home", "away"} for w in k.worn) for k in kits))
    shown = {w.player.rsplit("/", 1)[-1].removesuffix(".uasset") for k in kits for w in k.worn}
    check("those that cannot be lettered are not offered", not pg1jersey.LEFT_OUT & shown)
    check("everyone in a uniform has a number", all(w.number for k in kits for w in k.worn))
    sixers = next(k for k in kits if any("Joel_Embiid" in w.player for w in k.worn))
    check("they are read once", m.uniforms() is kits)

    print("lettering")
    pictures, base, borrowed = m._letterer.make(sixers, "away", "James", "23")
    old = np.asarray(m.load_image(base.sheets["away"]["D"]).convert("RGB"), int)
    new = np.asarray(pictures["D"].convert("RGB"), int)
    changed = np.abs(old - new).sum(-1) > 40
    check("the sheet keeps its size", old.shape == new.shape, new.shape)
    check("only the lettering changes", 0.003 < changed.mean() < 0.08, f"{changed.mean():.4f}")
    check("the shorts stay", not changed[pg1jersey.pg1letters.SHIRT:].any())
    check("all three pictures are made", set(pictures) == {"D", "N", "M"})
    shine = np.asarray(pictures["M"].convert("RGBA"))[..., 2]
    check("the new lettering shines like the old", len(np.unique(shine[changed])) > 2)
    check("no name is refused", "letters A to Z" in refused(m.wear_jersey, LEBRON, sixers, " ", "23"))
    check("three digits are refused", "one or two" in refused(m.wear_jersey, LEBRON, sixers, "James",
                                                              "123"))
    check("a refusal changes nothing", not m.modded_assets())
    art = m.show_jersey(sixers, "away", "James", "23", 250, 400, asset=LEBRON)
    check("it is drawn on him, front and back", [a.size for a in art] == [(250, 400)] * 2
          and np.asarray(art[1]).std() > 20)
    if shots:
        for i, a in enumerate(art):
            a.save(shots / f"lebron{i}.png")
        pictures["D"].save(shots / "sheet.png")
        pictures["N"].convert("RGB").save(shots / "normal.png")
        pictures["M"].getchannel("B").save(shots / "rough.png")

    print("wearing")
    parts = m.player_appearance(LEBRON)
    shipped, curry = worn(m, LEBRON), m.read_effective(CURRY)
    m.edit_player(LEBRON, {}, {"short_name": "KING"}, apply=False)
    m.wear_jersey(LEBRON, sixers, "James", "23")
    on = worn(m, LEBRON)
    check("home and away are his own", on["home"] != shipped["home"] and on["away"] != shipped["away"]
          and "LeBron" in on["home"] and on["home"] != on["away"], on)
    build = appearance.outfits_for(appearance.outfits(m.archive.names()), *appearance.build_of(
        pg1look.asset_of(m._body_of(LEBRON)), appearance.builds(m.archive.names())).build)
    check("cut for his build", on["outfit"] in [o.asset for o in build], on["outfit"])
    for side in pg1jersey.SIDES:
        data = m.read_effective(on[side])
        info = jersey.describe_material(data)
        textures = [t for _, t in material.texture_parameters(data)]
        check(f"the {side} material is a small child of the shipped one", info["tail"] == 0
              and material.parent_material(data) in {w.materials[side] for w in sixers.worn}
              and sum("_Jersey_" in t for t in textures) == 3, textures)
    check("his shoes, face and other edits stay", m.player_identity(LEBRON)["short_name"] == "KING"
          and all(m.player_appearance(LEBRON)[k] == parts[k]
                                                for k in ("head", "body", "skin", "shoes")))
    check("nobody else changes", m.read_effective(CURRY) == curry)
    check("it is listed", m.jerseys() == {LEBRON: {"kit": sixers.key, "name": "James",
                                                   "number": "23"}}, m.jerseys())
    look = pg1look.player_look(m.read_effective, LEBRON, away=True)
    if shots:
        lookview.picture(look, pg1look.Painter(m.read_effective)).save(shots / "worn.png")
    ok, text = m.verify_mod_pak()
    check("the pak is sound", ok, text)
    _, entries = upak.read_index(str(m.mod_pak_path))
    check("and holds the jersey", all(a in entries for a in m.imported_looks()[LEBRON]["files"])
          and len(m.imported_looks()[LEBRON]["files"]) == 8)
    variants = [a for a in m.archive.names() if roster.is_player_asset(a) and "LeBron" in a
                and a != LEBRON]
    with upak.PakArchive([str(m.mod_pak_path)]) as pak:
        names = set(pak.names())
        kept = {a: pg1look.Blueprint(lambda p: pak.read(p) if p in names else m.archive.read(p), a)
                .get(appearance.HOME_OUTFIT)[appearance.CLOTH_MATERIAL] for a in variants}
    was = {a: pg1look.Blueprint(m.archive.read, a).get(appearance.HOME_OUTFIT)[
        appearance.CLOTH_MATERIAL] for a in variants}
    check("his other teams' cards keep their uniforms", variants and kept == was, len(variants))

    print("another, a pack, and off again")
    m.wear_jersey(LEBRON, by[next(k for k in by if "Jordan" in k or "Pippen" in k)], "King", "6")
    check("a second jersey takes the first one's place", m.jerseys()[LEBRON]["number"] == "6"
          and len([a for a in m.modded_assets() if "_Jersey_" in a]) == 8)
    file = _TMP / "jersey.zip"
    modpack.export(m, file, "Test")
    for name in ("uniforms.json", "letters.npz"):
        shutil.copyfile(m.data_dir / "cache" / name, _TMP / name)
    two = opened("second")
    done, problems = modpack.install(two, modpack.read(file))
    check("a pack makes it again, without PG2", two.jerseys() == m.jerseys() and not problems,
          problems or done)
    check("the same, byte for byte", all(two.read_effective(a) == m.read_effective(a)
                                         for a in m.imported_looks()[LEBRON]["files"]))
    two.close()
    m.take_off_look(LEBRON)
    check("taken off, he has his own back", worn(m, LEBRON) == shipped and not m.jerseys()
          and not [a for a in m.modded_assets() if "_Jersey_" in a])
    check("and keeps his other edits", m.player_identity(LEBRON)["short_name"] == "KING")
    added = m.add_player(CURRY, "New", "Guy", team="ChicagoBulls", index=389, apply=False).asset
    first = worn(m, added)
    m.wear_jersey(added, sixers, "Guy", "5")
    check("an added player can wear one", "_Jersey_" in worn(m, added)["home"])
    m.take_off_look(added)
    check("and take it off", worn(m, added) == first)
    m.close()

    check("the game folder is untouched",
          sorted(p.name for p in gamepath.paks_dir(ROOT).iterdir()) == before)
    check("the numbers cover the roster", len(pg1_numbers.PRINTED) > 300)
    print(f"\n{len(FAILURES)} failure(s): {FAILURES}" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    raise SystemExit(code)
