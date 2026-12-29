"""Added courts: the store, the editor's paint, and what is written for each game.

The first half needs no game. The rest reads the installed paks and writes only
to a temporary folder.

    python tests/test_courtmaker.py
"""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

from nbapg import (courtbuild, courtedit, courtkit, courtlist, courtscene,  # noqa: E402
                   courtstore, gamepath, pg2, pg2pkg, upackage)

FAILURES: list[str] = []
TMP = Path(tempfile.mkdtemp(prefix="nbapg_courtmaker_"))
EDIT = {"floor": {"colour": "#1b3d6d"}, "key": {"colour": "#b01020"}, "walls": {"colour": "#ff8800"}}


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}", flush=True)
    if not ok:
        FAILURES.append(name)


def refuses(name: str, kind, call) -> None:
    try:
        call()
    except kind as exc:
        check(name, True, str(exc)[:80])
    else:
        check(name, False, "accepted")


def the_store() -> None:
    print("the store")
    store = courtstore.CourtStore(1, TMP / "one", TMP / "cache")
    first = store.new("  Winter   Court ", "0:x", {"floor": {"colour": "#102030"}})
    check("spaces in a name are tidied", first.name == "Winter Court")
    check("a file name ends in letters", first.stem[-1].isalpha() and first.stem.startswith("Arena_"), first.stem)
    store.put(first)
    second = store.new("Winter Court", "0:x")
    store.put(second)
    check("the same name twice gives two courts", first.stem != second.stem and first.number != second.number)
    check("each game numbers its own", store.new("A", "x").number >= courtstore.FIRST[1]
          and courtstore.CourtStore(2, TMP / "two", TMP / "cache").new("A", "x").number == courtstore.FIRST[2])
    refuses("an empty name is refused", courtstore.CourtError, lambda: store.new("  ", "0:x"))
    refuses("so is a very long one", courtstore.CourtError, lambda: store.new("x" * 41, "0:x"))

    digest = store.add_picture(Image.new("RGB", (5000, 100), (9, 9, 9)))
    check("a huge picture is made smaller", max(store.picture(digest).size) <= courtstore.MAX_PICTURE)
    first.edit["logo"] = {"picture": digest}
    store.put(first)
    again = courtstore.CourtStore(1, TMP / "one", TMP / "cache")
    check("courts come back after a restart", [c.edit for c in again] == [c.edit for c in store])
    shared = TMP / "a.pgcourt"
    store.share(first, shared)
    with zipfile.ZipFile(shared) as z:
        check("a shared file holds the recipe and the picture only",
              sorted(z.namelist()) == sorted(["court.json", f"{digest}.png"]), z.namelist())
    other = courtstore.CourtStore(2, TMP / "two", TMP / "cache")
    got = other.shared(shared)
    check("it opens in the other game", got.edit["floor"] == first.edit["floor"]
          and other.picture(got.edit["logo"]["picture"]).size == store.picture(digest).size)
    check("the store knows its own files", store.owns(f"X/Maps/{first.stem.removeprefix('Arena_')}/A.umap")
          and not store.owns("X/Maps/NewYork/NewYork_Main.umap"))
    store.remove(first.stem)
    check("a picture nobody uses goes away", not list((TMP / "one").glob("*.png")))
    refuses("a picture name cannot be a path", courtstore.CourtError, lambda: store.picture("../courts"))

    def file(row, extra=()):
        path = TMP / "bad.pgcourt"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("court.json", row if isinstance(row, str) else json.dumps(row))
            for name, data in extra:
                z.writestr(name, data)
        return path
    good = {"name": "A", "base": "0:x", "edit": {}}
    for what, row in (("nonsense", "{"), ("a list", []), ("no name", {"base": "0:x"}),
                      ("an unknown choice", {**good, "edit": {"roof": {"colour": "#000000"}}}),
                      ("a path as a picture", {**good, "edit": {"floor": {"picture": "../../x"}}}),
                      ("a bad colour", {**good, "edit": {"floor": {"colour": "red"}}}),
                      ("a missing picture", {**good, "edit": {"floor": {"picture": "0" * 40}}})):
        refuses(f"a file with {what} is refused", courtstore.CourtError, lambda r=row: other.shared(file(r)))
    (TMP / "no.pgcourt").write_bytes(b"not a zip")
    refuses("so is a file that is no zip", courtstore.CourtError, lambda: other.shared(TMP / "no.pgcourt"))
    (TMP / "one" / "courts.json").write_text("{", encoding="utf-8")
    refuses("a damaged list is reported", courtstore.CourtError,
            lambda: courtstore.CourtStore(1, TMP / "one", TMP / "cache"))


def the_paint() -> None:
    print("the paint")
    x, y = courtedit._grid(256)
    zones = courtedit.areas(x, y)
    whole = sum(zones[k].astype(int) for k in ("floor", "key", "three"))
    check("floor, key and three-point area cover the court once", (whole == 1).all())
    lines = courtedit.line_mask(x, y)
    check("the lines are the same on both sides", (lines == lines[:, ::-1]).all() and (lines == lines[::-1]).all())
    check("new paint needs new lines", courtedit.hides_lines({"floor": {"colour": "#000000"}}))
    check("an own floor picture keeps its own", not courtedit.hides_lines({"floor": {"picture": "0" * 40}}))
    check("walls alone leave the lines", not courtedit.hides_lines({"walls": {"colour": "#000000"}}))
    painter = courtedit.Painter()
    check("no edit paints nothing", painter.floor({}, 64) is None)
    made = np.asarray(painter.floor(EDIT, 512).colour.convert("RGB")).reshape(-1, 3)
    for name, want in (("floor", (27, 61, 109)), ("key", (176, 16, 32)), ("lines", (255, 255, 255))):
        near = (np.abs(made.astype(int) - want).max(axis=1) < 12).mean()
        check(f"the {name} has its colour", near > 0.005, round(float(near), 3))
    design = courtkit.Design()
    courtedit.apply(design, EDIT, painter, 64)
    courtedit.add_stands(design)
    used = {p.material for parts in design.shapes.values() for p in parts}
    check("every shape has its material", used <= set(design.materials), used - set(design.materials))
    check("walls stand round the court", sum(t.shape == "EditWall" for t in design.things) == len(courtedit.WALL_SPOTS))
    lo = min(p.positions[:, 1].max() for p in design.shapes["EditStands"][:2])
    check("the stands stay off the court", lo < -courtedit.SIDE_Y - 300, round(float(lo)))


def the_games() -> None:
    if gamepath.resolve_game_root() is None or pg2.resolve_pg2_root() is None:
        print("Both games are needed for the rest: skipped")
        return
    print("both games")
    games = courtstore.Games.open()
    check("PG2 lacks seven courts of PG1", len(games.missing(2)) == 7, [b.name for b in games.missing(2)])
    check("PG1 lacks seventeen of PG2", len(games.missing(1)) == 17)

    s1, s2 = games.sources[1], games.sources[2]
    palm = s1.material("/Game/Enviroment/Playgrounds/LasVegas/Assets/palm_Leafs", 256)
    check("a leaf material PG1 ships without has a stand-in", "cutout" in palm.kind, palm.kind)
    fan = s2.material("/Game/_DLC_PG1/Characters/Models/Crowd_optimized/VeniceBeach/"
                      "Crowd_VeniceBeach_Male_Black_03/M_Crowd_M_B_P036_A01", 256)
    check("a material based on the engine's own keeps its picture", fan.colour.size == (256, 256), fan.colour.size)

    data = s1.bytes_of_file(courtlist.PG1_LIST)
    listed = courtlist.pg1_courts(data)
    longer = courtlist.pg1_add(data, [courtlist.PG1_DIR + "Arena_Test_AAA", listed[0]])
    check("PG1's list grows by the new one only",
          courtlist.pg1_courts(longer) == listed + [courtlist.PG1_DIR + "Arena_Test_AAA"])
    check("and reads back the same", upackage.read_package(longer).to_bytes() == longer)
    pair = tuple(s2.archive.read_file(courtlist.PG2_LIST + e) for e in (".uasset", ".uexp"))
    listed = courtlist.pg2_courts(pair)
    longer = courtlist.pg2_add(pair, [courtlist.PG2_DIR + "Arena_Test_AAA"])
    check("PG2's list grows by one", len(courtlist.pg2_courts(longer)) == len(listed) + 1)
    refuses("a file name with a number at its end is refused", courtlist.CourtListError,
            courtlist.NewCourt("Arena_Test_7", "T", 100).check)

    street = f"2:{courtstore.STREET}"
    jobs = [(1, "1:" + next(b.main for b in games.bases(1) if "Paris" in b.name), EDIT),
            (2, street, {**EDIT, "hoop": {"piece": "Baskets/005"}, "crowd": {"piece": "Audiences/003"}}),
            (2, next(b.key for b in games.missing(2) if "Tokyo" in b.name), {})]
    for game, base, edit in jobs:
        store = courtstore.CourtStore(game, TMP / f"g{game}", TMP / "cache")
        court = store.new("Test " + games.base(base).name, base, edit)
        store.keep(court, games)
        files = store.files(court)
        check(f"PG{game}: {court.name} builds", store.ready(court) and len(files) > 5, len(files))
        if game == 1:
            same = all(upackage.read_package(d).to_bytes() == d for d in files.values())
            maps = [courtscene.Scene(d) for n, d in files.items() if n.endswith("_Main.umap")]
        else:
            same = all(pg2pkg.Package.from_parts(d, files[n.rsplit(".", 1)[0] + ".uexp"]) for n, d in files.items()
                       if n.endswith((".uasset", ".umap")))
            maps = [courtscene.Scene((d, files[n[:-5] + ".uexp"])) for n, d in files.items()
                    if n.endswith("_Main.umap")]
        check("   every file reads back", same)
        check("   it has one main map of its own", len(maps) == 1, len(maps))
        check("   all of it is the court's own", all(store.owns(n) for n in files),
              [n for n in files if not store.owns(n)][:3])
        pak: dict[str, bytes] = {}
        store.add_to(pak, s1.bytes_of_file if game == 1 else s2.archive.read_file, games)
        names = courtlist.pg1_courts(pak[courtlist.PG1_LIST]) if game == 1 else \
            courtlist.pg2_courts(tuple(pak[courtlist.PG2_LIST + e] for e in (".uasset", ".uexp")))
        check("   the game lists it", sum(court.stem in n for n in names) == 1, len(names))


def main() -> int:
    the_store()
    the_paint()
    the_games()
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nAll passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
    sys.exit(code)
