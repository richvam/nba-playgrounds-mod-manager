"""Players, clothes and moves from the other game, installed by each mod manager.

Builds real mod paks from both installed games, in a temporary folder: your own
mods, saves and paks are not touched.

    python tests/test_crossmanagers.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="nbapg_crossmanagers_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, pg2  # noqa: E402

ROOT1, ROOT2 = gamepath.resolve_game_root(), pg2.resolve_pg2_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")

from nbapg import (crossmoves, modmanager, modpack, pg1look, pg2look, pg2manager,  # noqa: E402
                   roster, upak)

ONE = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
TWO = "Characters/Blueprints/Parameters/"
LEBRON, CURRY = "104_LeBron_James", "120_Stephen_Curry"
FAILURES: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def a1(name: str) -> str:
    return f"{ONE}{name}.uasset"


class Sandboxed(modmanager.ModManager):
    """A redirected LOCALAPPDATA is not enough: this path is in the game folder."""
    folder = _TMP / "one"

    @property
    def mod_pak_path(self) -> Path:
        self.folder.mkdir(exist_ok=True)
        return self.folder / "mod.pak"


class Second(Sandboxed):
    folder = _TMP / "other"


def built(manager) -> dict[str, bytes]:
    pak = upak.PakArchive([str(manager.mod_pak_path)])
    try:
        return {n: pak.read(n) for n in pak.names()}
    finally:
        pak.close()


def by_name(game) -> dict:
    return {m.name: m for m in game.moves()}


SEEN_1 = ("HeadMeshAP", "BodyMeshAP", "OutfitMeshAP", "SkinMaterialInstanceAP",
          "HomeOutfitMaterials", "AwayOutfitMaterials", "LobbyIcon", "RoundIcon", "LevelupIcon")
SEEN_2 = ("HeadMeshAP", "SkinMaterialInstanceAP", "BodyType", "DefaultOutfitChestMesh",
          "DefaultOutfitChestMaterial", "DefaultOutfitThighsMesh", "DefaultOutfitThighsMaterial",
          "DefaultOutfitShoesMesh", "DefaultOutfitShoesMaterial", "DefaultOutfitSocksMaterial")


def to_pg1(two) -> None:
    print("PG2 into PG1")
    m = Sandboxed(ROOT1)
    source = crossmoves.Game(two)
    theirs, mine = by_name(source), by_name(m.game_moves())
    items = pg2look.item_assets(two)
    m.wear_pg2_player(a1(LEBRON), two, TWO + LEBRON, apply=False)
    m.wear_pg2_player(a1("050_Shaquille_O_Neal"), two,
                      items=[next(i for i in items if i.endswith("Outfits/012_Outfit"))],
                      apply=False)
    garnett = m.add_pg2_player(two, TWO + "035_Kevin_Garnett", apply=False)
    m.import_move(source, theirs["BT01_Dunk_MidRange_Carter"], [a1(LEBRON), garnett.asset], 0.9,
                  apply=False)
    m.import_move(source, theirs["BT01_Barry_Shoot"],
                  instead_of=next(v for v in mine.values() if v.kind == "Shoot" and v.common),
                  apply=False)
    m.rebuild_mod_pak()
    ok, text = m.verify_mod_pak()
    check("two looks, a new player and two moves build", ok, text)
    check("three players wear an imported look", len(m.imported_looks()) == 3)
    first = built(m)

    def read(path: str) -> bytes:
        return first[path] if path in first else m.archive.read(path)

    total, changed = 0, []
    for asset in m.archive.names():
        if not roster.is_player_asset(asset):
            continue
        entry = roster.describe_player(m.archive.read(asset), asset)
        if entry is None or not entry.is_variant:
            continue
        total += 1
        now, was = pg1look.Blueprint(read, asset), pg1look.Blueprint(m.archive.read, asset)
        if any(now.get(s) != was.get(s) for s in SEEN_1):
            changed.append(asset)
    check("alternate-team entries keep their own look", total > 40 and not changed,
          (total, changed[:3]))
    lebron = crossmoves.Sheet(1, read(a1(LEBRON)))
    listed = [str(lebron.path(crossmoves.crossanim.prop(r, "Montage").value))
              for r in lebron.rows("DunkVariations")]
    check("the dunk is in LeBron's own list", any("PG2_BT01_Dunk_MidRange_Carter" in p
                                                  for p in listed), len(listed))

    pack = _TMP / "one.pgmod"
    modpack.export(m, pack, "test")
    os.environ["LOCALAPPDATA"] = str(_TMP / "local2")
    other = Second(ROOT1)
    modpack.install(other, modpack.read(pack))
    other.rebuild_mod_pak()
    check("a mod pack rebuilds the same files elsewhere", built(other) == first)
    os.environ["LOCALAPPDATA"] = str(_TMP / "local")

    for row in m.imported_moves():
        m.remove_move(row["id"], apply=False)
    for asset in list(m.imported_looks()):
        if asset != garnett.asset:
            m.take_off_look(asset, apply=False)
    m.rebuild_mod_pak()
    left = [n for n in built(m) if "Kevin_Garnett" not in n
            and ("PG2_" in n or LEBRON in n or "Shaquille" in n)]
    check("taking it all off leaves only the added player's files", not left, left[:3])


def to_pg2(one, two) -> None:
    print("PG1 into PG2")
    m = pg2manager.PG2Manager(ROOT2, data_dir=_TMP / "two", pak_path=_TMP / "two.pak",
                              save_path=_TMP / "none.sav", ini_path=_TMP / "Game.ini")
    source = crossmoves.Game(one)
    theirs, mine = by_name(source), by_name(m.game_moves())
    m.wear_pg1_player(TWO + LEBRON, one.read, a1(LEBRON))
    added = m.add_pg1_player(one.read, a1(CURRY), index=950)
    check("a player is added", added in m.roster.added, added)
    m.import_move(source, theirs["BT01_Barry_Shoot"], [TWO + LEBRON, added], 0.9)
    m.import_move(source, theirs["BT01_Shoot_Left_01"],
                  instead_of=next(v for v in mine.values() if v.kind == "Shoot" and v.common))
    first = m.build()
    check("two looks and two moves build", len(m.looks) == 2 and len(first) > 40, len(first))

    class Built:
        files = two.files

        def has(self, asset):
            return asset + ".uasset" in first or two.has(asset)

        def read_file(self, name):
            return first[name] if name in first else two.read_file(name)

    variants = [p for p in m.roster.players() if p.is_variant]
    changed = []
    for p in variants:
        now, was = pg2look.Blueprint(Built(), p.asset), pg2look.Blueprint(two, p.asset)
        if any(now.get(s) != was.get(s) for s in SEEN_2):
            changed.append(p.asset)
    check("alternate-team entries keep their own look", len(variants) > 80 and not changed,
          (len(variants), changed[:3]))

    pack = _TMP / "two.pg2mod"
    m.export_pack(pack, "test")
    for row in m.imported_moves():
        m.remove_move(row["id"])
    m.take_off_look(TWO + LEBRON)
    left = [n for n in m.build() if "950_" not in n and ("PG1_" in n or LEBRON in n)]
    check("taking it off leaves only the added player's files", not left, left[:3])
    while m.undo():
        if m.build() == first:
            break
    check("undo brings it back", m.build() == first)
    fresh = pg2manager.PG2Manager(ROOT2, data_dir=_TMP / "three", pak_path=_TMP / "three.pak",
                                  save_path=_TMP / "none.sav", ini_path=_TMP / "Game3.ini")
    fresh.install_pack(pack)
    check("a mod pack gives the same files elsewhere", fresh.build() == first)


def main() -> int:
    if ROOT1 is None or ROOT2 is None:
        print("SKIPPED: this suite needs both games installed.")
        return 0
    one = upak.PakArchive([p for p in gamepath.pak_files(ROOT1) if "ModManager" not in p])
    two = pg2.PG2Archive(ROOT2)
    to_pg1(two)
    to_pg2(one, two)
    print("All passed" if not FAILURES else f"{len(FAILURES)} FAILED: {FAILURES}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
