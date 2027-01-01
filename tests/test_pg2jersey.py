"""Jerseys with any name and number: made, worn, put in the closet, built, shared.

    python tests/test_pg2jersey.py [folder for pictures]

Reads the installed game only. Nothing is written outside a temp folder and the
folder given.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="nbapg_jersey_"))
_CACHE = Path(os.environ.get("LOCALAPPDATA", "")) / "NBAPlaygroundsModManager/pg2/cache"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402

from nbapg import lookview, pg2, pg2jersey, pg2letters, pg2look, pg2manager  # noqa: E402

ROOT = pg2.resolve_pg2_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")
FAILURES: list[str] = []
LEBRON = "Characters/Blueprints/Parameters/104_LeBron_James"
CURRY = "Characters/Blueprints/Parameters/120_Stephen_Curry"


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def refused(work, *args) -> str:
    try:
        work(*args)
    except pg2manager.PG2ManagerError as exc:
        return str(exc)
    return ""


def opened(name: str) -> pg2manager.PG2Manager:
    """A manager whose store, pak, save and ini are all in the temp folder."""
    here = _TMP / name
    cache = here / "cache"
    cache.mkdir(parents=True)
    for file in ("uniforms.json", "letters.npz"):       # slow to make, the same every time
        for source in (_TMP / "first/cache" / file, _CACHE / file):
            if source.is_file():
                (cache / file).write_bytes(source.read_bytes())
                break
    return pg2manager.PG2Manager(ROOT, here, here / "mod_P.pak", here / "none.sav",
                                 here / "Game.ini")


def main() -> int:
    print("names")
    for full, last in (("LeBron James", "JAMES"), ("Otto Porter Jr.", "PORTER"),
                       ("Shaquille O'Neal", "ONEAL"), ("Nenê", "NENE"),
                       ("Luka Dončić", "DONCIC")):
        made = pg2letters.plain(pg2letters.last_name(full))
        check(f"{full} is printed {last}", made == last, made)

    m = opened("first")
    start = time.time()
    kits = m.kits()
    print(f"  {len(kits)} uniforms in {time.time() - start:.0f} s")
    check("every team's uniforms are found", len(kits) > 140
          and len({k.team for k in kits}) >= 30, len(kits))
    kit = next(k for k in kits if k.label == "Philadelphia 76ers 2017-18")
    check("with who wears them", any(w.name == "Joel Embiid" and w.number == "21"
                                     for w in kit.worn))
    for name, number in (("", "23"), ("James", "123"), ("James", "x"), ("A" * 19, "1")):
        check(f"{name[:6]!r} #{number} is refused",
              refused(m.letter_jersey, kit, "home", name, number))

    print("lettering")
    check("a hyphen is kept", pg2jersey.checked("Gilgeous-Alexander", "2")
          == ("GILGEOUS-ALEXANDER", "2"))
    home, _ = m.letter_jersey(kit, "home", "James", "23")
    with_other, _ = m.letter_jersey(kit, "home", "James", "32")
    sheet = pg2letters.read(home, *m._letterer.sides(kit, home.size), "LeBron James", "23")
    check("it reads back as JAMES 23 on the back",
          sheet.name and sheet.name.text == "JAMES" and sheet.number.text == "23")
    check("and 23 on the chest", sheet.front and sheet.front.text == "23")
    known = m._letterer.usual("number")
    check("the digits are in order", all(
        pg2letters.looks_like(g.cut, g.char, known) > 0.5 for g in sheet.number.glyphs))
    check("another number is another picture",
          np.abs(np.asarray(home, int) - np.asarray(with_other, int)).max() > 100)

    print("worn by a player and in the closet")
    before = dict(m.build())
    row = m.add_jersey(kit, "James", "23", LEBRON)
    check("a shirt and shorts are added", [r.kind for r in m.made_clothes] == ["Shirt", "Shorts"],
          [r.name for r in m.made_clothes])
    closet = m.closet()
    check("both are in the closet, for anyone", all(
        row[k] in closet and not closet[row[k]].only for k in ("shirt", "shorts")))
    built = m.build()
    check("LeBron's blueprint is in the pak", LEBRON + ".uexp" in built)
    look, painter = m.dressed(LEBRON, [])
    names = {p.material for p in look.cloth}
    mine = row["slots"]["DefaultOutfitChestMaterial.HomeMaterialInstanceAP"]
    check("his uniform is the new jersey", mine in names, sorted(names)[:4])
    if len(sys.argv) > 1:
        out = Path(sys.argv[1])
        lookview.picture(look, painter, 420, 660).save(out / "lebron_uniform.png")
        other, painter = m.dressed(CURRY, [row["shirt"], row["shorts"]])
        lookview.picture(other, painter, 420, 660).save(out / "curry_closet.png")
    away, _ = m.dressed(CURRY, [row["shirt"]])
    check("Curry can wear it from the closet", mine in {p.material for p in away.cloth})
    check("no shipped file but his blueprint and the closet's lists is changed", not [
        p for p in set(built) - set(before) if m.archive.has(p)
        and not p.startswith(LEBRON) and "/Items/" not in p and "Closet" not in p
        and "UnlockManager" not in p and "VanityItem" not in p],
        [p for p in set(built) - set(before) if m.archive.has(p)])

    print("a second one, and sharing")
    second = m.add_jersey(kit, "King James", "6", LEBRON)
    check("the new one is his uniform now", [r["player"] for r in m.jerseys] == ["", LEBRON])
    check("one pair of shorts serves both", second["shorts"] == row["shorts"]
          and len(m.made_clothes) == 3)
    pack = _TMP / "jerseys.zip"
    m.export_pack(pack)
    other = opened("second")
    other.install_pack(pack)
    check("a pack carries them", [(r["name"], r["number"], r["player"]) for r in other.jerseys]
          == [("James", "23", ""), ("King James", "6", LEBRON)], other.jerseys)
    check("and builds the same", other.build() == m.build())
    other.close()

    print("taking them off")
    m.remove_jersey(second["shirt"])
    check("his own uniform is back", LEBRON + ".uexp" not in m.build()
          and len(m.made_clothes) == 2)
    m.undo()
    check("Undo puts it on again", LEBRON + ".uexp" in m.build() and len(m.jerseys) == 2)
    m.remove_jersey(second["shirt"])
    m.remove_jersey(row["shirt"])
    check("the shorts go with the last one", not m.made_clothes and not m.jerseys)
    check("and nothing is left", m.build() == before)
    m.close()
    print(f"\n{len(FAILURES)} failed" if FAILURES else "\nall passed")
    return len(FAILURES)


if __name__ == "__main__":
    sys.exit(main())
