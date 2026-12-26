"""Models and animations carried between the two games, without a mod manager.

Reads both installed games' paks and writes nothing.

    python tests/test_crossgame.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from nbapg import (crossanim, crosslook, crossmoves, gamepath, lookview, mesh, pg1look,  # noqa: E402
                   pg2, pg2closet, pg2dress, pg2look, pg2pkg, pg2skel, upak)
from nbapg.crossanim import PG1View  # noqa: E402

CONTENT = "NBAPlaygrounds/Content/"
PARAMS = "Characters/Blueprints/Parameters/"
FAILURES: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def p1(name: str) -> str:
    return f"{CONTENT}{PARAMS}{name}.uasset"


def skeletal_meshes(a2) -> None:
    print("PG2 skeletal meshes")
    names = [f[:-7] for f in a2.files if f.endswith(".uasset")
             and f.startswith("Characters/Models/")]
    tried = same = 0
    for name in names[::25]:
        package = pg2look.package(a2, name)
        try:
            export, skel = pg2skel.find(package)
        except pg2skel.SkelError:
            continue                    # not a skeletal mesh
        tried += 1
        same += skel.to_bytes() in package.payload(export)
    check("a sample is written back byte for byte", tried > 10 and same == tried,
          f"{same}/{tried}")


def looks(a1, a2) -> None:
    print("Looks, PG2 to PG1")
    look = pg2look.player_look(a2, PARAMS + "104_LeBron_James")
    check("LeBron has a head, a body, clothes and shoes",
          all((look.head, look.body, look.cloth, look.shoes)))
    picture = lookview.picture(look, pg2look.Painter(a2), 160, 160)
    check("and can be drawn", np.asarray(picture).std() > 5)

    print("Glasses, PG2 to PG1")
    painter = pg2look.Painter(a2)
    look = pg2look.player_look(a2, PARAMS + "522_Kareem_Abdul_Jabbar")
    lens = next(p for p in look.head if crosslook.is_lens(painter, p))
    alpha = painter.surface(lens.material).alpha
    check("Kareem's goggles are clear with a solid nose pad",
          np.median(alpha) < 0.4 and alpha.max() == 1, (float(np.median(alpha)), float(alpha.max())))
    writer = crosslook.PG1Writer(a1.read, crosslook.PLAYERS + "901_Test/", "901_Test", a2, look.build)
    crosslook.write_head(writer, painter, look)
    made = writer.finish()

    def read(name):
        return made.files.get(name) or a1.read(name)

    back = pg1look.read_pieces(read, made.head)
    one = pg1look.Painter(read)
    clear = [p for p in back if one.surface(p.material).alpha is not None]
    check("they reach PG1 on a see-through material of their own",
          len(back) == 3 and [len(p.tris) for p in clear] == [len(lens.tris)]
          and one.material(clear[0].material).blend == "BLEND_Translucent",
          [p.material.rsplit("/", 1)[-1] for p in back])
    for who in ("589_Trae_Young", "037_Larry_Bird"):
        head = pg2look.player_look(a2, PARAMS + who).head
        check(f"{who}'s eyes and teeth are painted as such",
              sum(len(p.tris) for p in head if crosslook.is_eyes(painter, p)) == 1496)

    print("Looks, PG1 to PG2")
    stem = "120_Stephen_Curry_PG1"
    made = pg2dress.convert(a2, pg1look.Painter(a1.read), p1("120_Stephen_Curry"),
                            f"{pg2dress.PLAYERS}{stem}/", stem)
    check("Curry becomes PG2 packages", len(made.files) > 5, len(made.files))
    check("all under his own folder", all(stem in f for f in made.files))
    check("with a head and clothes named for him",
          "HeadMeshAP" in made.slots and "DefaultOutfitChestMesh" in made.slots,
          sorted(made.slots))

    stem = "032_John_Stockton_PG1"
    made = pg2dress.convert(a2, pg1look.Painter(a1.read), p1("032_John_Stockton"),
                            f"{pg2dress.PLAYERS}{stem}/", stem)
    cut = [a for a in made.files if made.kinds[a] == "material" and a.split("/")[-1].startswith(stem)
           and pg2dress.PARENTS["cut"].rsplit("/", 1)[-1].encode() in made.files[a][".uasset"]]
    check("Stockton's fringe keeps its cut-out strands", len(cut) == 1, cut)

    print("PG2 clothes on a PG1 player")
    who = p1("104_LeBron_James")
    items = pg2look.item_assets(a2)
    check("every garment is found", len(items) > 450, len(items))
    pick = [next(i for i in items if "_Jacket" in i), next(i for i in items if "_Trousers" in i)]
    got = pg2closet.convert(a1.read, a2, pg1look.player_look(a1.read, who),
                            pg1look.player_look(a1.read, who, True),
                            crosslook.PLAYERS + "901_Test/", "901_Test",
                            [pg2look.read_item(a2, i) for i in pick], True)
    parts = [mesh.parse_mesh(got.files[p], p) for p in (got.head, got.body, got.outfit)
             if p in got.files]
    points = np.concatenate([m.lods[0].positions for m in parts])
    check("they make meshes PG1 can load", parts and all(m.lods[0].drawn_sections for m in parts))
    check("the size of a person", points[:, 2].min() > -4 and 150 < points[:, 2].max() < 290,
          (float(points[:, 2].min()), float(points[:, 2].max())))


def moves(a1, a2) -> None:
    print("Moves")
    one, two = crossmoves.Game(a1), crossmoves.Game(a2)
    m1, m2 = one.moves(), two.moves()
    check("both games' moves are listed", len(m1) > 200 and len(m2) > 200, (len(m1), len(m2)))
    names = {1: {m.name for m in m1}, 2: {m.name for m in m2}}
    for source, target, listed in ((two, one, m2), (one, two, m1)):
        way = f"PG{source.game} to PG{target.game}"
        move = next(m for m in listed if m.name == "BT01_Barry_Shoot")
        made, montages, _ = crossmoves.convert(source, target, move)
        check(f"{way}: Barry's underhand shot converts", set(montages.values()) <= set(made),
              sorted(p.rsplit("/", 1)[-1] for p in made))
        # its own release clip is the same in both games, so it is used from there
        same = crossmoves._same_motion
        for path, data in made.items():
            view = PG1View(data) if target.game == 1 else pg2pkg.Package.from_parts(*data)
            back = crossanim.read_draft(view, target.game, "/Game/" + path)
            check(f"{way}: {path.rsplit('/', 1)[-1]} reads back", back.main.props)
            if back.main.clip is not None:
                was = path.replace(crossmoves.PREFIX[source.game], "")
                check(f"{way}: and moves the same", same(back.main, source.draft(was).main))
        fresh = next(m for m in listed if m.name not in names[target.game]
                     and m.kind == "Dribble" or m.name == "BT01_Dunk_MidRange_Carter")
        made, _, _ = crossmoves.convert(source, target, fresh)
        moved = [p for p in made if (view := PG1View(made[p]) if target.game == 1
                                     else pg2pkg.Package.from_parts(*made[p]))
                 and crossanim.read_draft(view, target.game, "/Game/" + p).main.clip]
        check(f"{way}: a move of its own brings its motion", moved, (fresh.name, len(moved)))
        frames, length = lookview.figure(source, move)
        check(f"{way}: it can be shown as a stick figure", len(frames) > 20 and length > 1,
              (len(frames), round(length, 2)))
    # a shot is a start, a hold and a release: the figure must reach the release
    move = next(m for m in m2 if m.name == "BT01_Barry_Shoot")
    y = lookview.figure(two, move)[0][..., 1].reshape(-1, 5 * len(lookview.LIMBS))
    rise = y.max(1) - y.min(1)
    check("the figure stands up out of its crouch", rise.max() > 1.25 * rise.min(),
          (rise.min(), rise.max()))


def main() -> int:
    root1, root2 = gamepath.resolve_game_root(), pg2.resolve_pg2_root()
    if root1 is None or root2 is None:
        print("SKIPPED: this suite needs both games installed.")
        return 0
    a1 = upak.PakArchive([p for p in gamepath.pak_files(root1) if "ModManager" not in p])
    a2 = pg2.PG2Archive(root2)
    skeletal_meshes(a2)
    looks(a1, a2)
    moves(a1, a2)
    print("All passed" if not FAILURES else f"{len(FAILURES)} FAILED: {FAILURES}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
