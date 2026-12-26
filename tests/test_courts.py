"""Court membership read from the game's maps - against a real install.

    python tests/test_courts.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time

_STORE = tempfile.mkdtemp(prefix="nbapg_courts_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import catalog, courts, gamepath, meshindex, modmanager  # noqa: E402

FAILURES: list[str] = []
TEX = "NBAPlaygrounds/Content/Enviroment/Playgrounds/"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("game not found; skipped.")
        return 0
    mm = modmanager.ModManager(root, pak_name="NBAPlaygrounds-WindowsNoEditor_ZZZCourtsTest_P.pak")
    try:
        start = time.time()
        index = mm.court_assets()
        took = time.time() - start
        print(f"\nindex ({took:.1f} s)")
        check("all 13 courts", list(index) == list(courts.COURT_NAMES), str(list(index)))
        textures = {e.asset for e in catalog.get_index(mm.pak_paths, mm.archive)}
        meshes = {e.asset for e in meshindex.get_index(mm.pak_paths, mm.archive)}
        counts = {c: (len(a & textures), len(a & meshes)) for c, a in index.items()}
        check("every court has textures and meshes of its own",
              all(t >= 40 and m >= 15 for t, m in counts.values()), str(counts))

        def has(court: str, stem: str) -> bool:
            return any(a.rsplit("/", 1)[-1].startswith(stem) for a in index[court])
        check("New York's floor is Rucker Park's, from a folder not named after it",
              has("New York", "RuckerParkConcreteFloor_D")
              and any("/Playgrounds_01/" in a for a in index["New York"]))
        check("each court carries its own arena card",
              has("Paris", "Card_Arena_Paris") and has("Tokyo", "Arena_Tokio")
              and has("Madrid", "Card_Arena_Madrid") and not has("Paris", "Card_Arena_Tokyo"))
        check("courts keep their own floors",
              has("Rio de Janeiro", "Rio_Floor_D") and not has("Paris", "Rio_Floor_D"))
        shared = frozenset.intersection(*index.values())
        check("nothing every court uses is listed (hoop, ball)", not shared
              and not any("/Baskets/" in a or "/Balls/" in a for a in index["Paris"]))
        check("no player assets", not any(
            a.startswith("NBAPlaygrounds/Content/Characters/") for v in index.values() for a in v))
        check("every listed asset is in the paks",
              all(a in mm.archive for v in index.values() for a in v))

        print("\ncache")
        fresh = modmanager.ModManager(root, pak_name="NBAPlaygrounds-WindowsNoEditor_ZZZCourtsTest_P.pak")
        start = time.time()
        again = fresh.court_assets()
        check("a second manager reads it from the cache", again == index
              and time.time() - start < 2, f"{time.time() - start:.2f} s")
        fresh.close()
        lookup = courts.courts_of({k: sorted(v) for k, v in index.items()})
        floor = next(a for a in index["Paris"] if "Floor_Cobblestone_D" in a)
        check("courts_of names the courts an asset belongs to", "Paris" in lookup[floor])

        print("\ngame art for the app")
        bird = mm.player_card("NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
                              "037_Larry_Bird.uasset")
        check("a player's card is read from the paks and fits the box",
              bird is not None and bird.width <= 150 and bird.height <= 210, str(bird and bird.size))
        arenas = [t.arena for t in mm.shipped_campaign().tournaments]
        missing = [a for a in arenas if mm.arena_card(a) is None]
        check("every tournament arena has a card", not missing, str(missing))
        no_logo = [t for t in mm.teams() if t not in ("TeamDefault",) and mm.team_icon(t) is None]
        check("every team has a small logo", not no_logo, str(no_logo))
    finally:
        mm.close()
        shutil.rmtree(_STORE, ignore_errors=True)

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
