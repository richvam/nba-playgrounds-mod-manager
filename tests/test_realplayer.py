"""Real Player % for both games: the timing window, the perfect release, the meter.

Reads the shipped paks and writes nothing; no manager is built.

    python tests/test_realplayer.py
"""

from __future__ import annotations

import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import campaign, gamepath, pg2, pg2gameplay as gp, realplayer as rp  # noqa: E402
from nbapg import roster, sliders, unlockpacks, upackage, upak  # noqa: E402

FAILURES: list[str] = []
CONTENT = sliders.DEFAULT_CONTENT_ASSET
FIELDS = ("MaxTime", "OkTime", "OkAmplitude")


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def near(a: float, b: float) -> bool:
    return abs(a - b) < 1e-6


def windows_ok(lists: dict[str, list[tuple]]) -> bool:
    """Every widened shot leaves a little of the hold at both ends."""
    return all(near(ok, rp.OK_TIME) and near(amp, rp.OK_AMPLITUDE) and near(top, rp.HOLD)
               and ok - amp > 0 and ok + amp < top
               for name, rows in lists.items() if rp._LIST.fullmatch(name)
               for top, ok, amp in rows)


def others(lists: dict) -> dict:
    return {k: v for k, v in lists.items() if not rp._LIST.fullmatch(k)}


# --------------------------------------------------------------------- PG1

def pg1_shots(data: bytes) -> dict[str, list[tuple]]:
    package = upackage.read_package(data)
    names = package.name_list()
    blob = package.export_blobs[rp._default_object(package)]
    out: dict[str, list[tuple]] = {}
    for prop in roster.walk_properties(blob, names, 0) or []:
        if prop.type == "ArrayProperty" and re.fullmatch(r"\w+Variations", prop.name) \
                and prop.extra == "StructProperty":
            for row in campaign._elements(blob, names, prop, prop.name):
                have = {p.name: p for p in row}
                if "OkAmplitude" in have:
                    out.setdefault(prop.name, []).append(tuple(
                        roster.read_value(blob, have[f], names) for f in FIELDS))
    return out


def pg1_content(data: bytes, name: str):
    package = upackage.read_package(data)
    names = package.name_list()
    blob = package.export_blobs[sliders._export_index(package, "Default__NBDefaultContent_C")]
    return next(roster.read_value(blob, p, names)
                for p in roster.walk_properties(blob, names, 0) if p.name == name)


def pg1(root) -> None:
    print("NBA Playgrounds")
    paks = [str(p) for p in sorted((root / "NBAPlaygrounds/Content/Paks").glob("*.pak"))
            if "ZZZ" not in p.name]
    with upak.PakArchive(paks) as archive:
        cache: dict[str, bytes] = {}

        def read(asset: str) -> bytes:
            if asset not in cache:
                cache[asset] = archive.read(asset)
            return cache[asset]

        names = archive.names()
        built = rp.build_pg1(read, names)
        players = [a for a in built if a.startswith(rp.PG1_PLAYERS)]
        default = rp.PG1_PLAYERS + "_Default.uasset"
        check("the default player and those with their own shots change",
              default in players and len(players) > 20, str(len(players)))
        check("besides them only the content and the match screen",
              set(built) - set(players) == {CONTENT, rp.PG1_SCREEN})
        # Bill Russell brings only alley-oops, so he is rightly left out.
        check("every player with his own shots is covered",
              {a for a in names if a.startswith(rp.PG1_PLAYERS) and a.endswith(".uasset")
               and b"OkAmplitude\0" in read(a)
               and any(map(rp._LIST.fullmatch, pg1_shots(read(a))))} == set(players))
        check("no file changes size", all(len(built[a]) == len(read(a)) for a in built))
        shots = {a: pg1_shots(built[a]) for a in players}
        check("every jump shot, layup and dunk has the wide window",
              all(windows_ok(s) for s in shots.values())
              and {"ShootVariations", "FingerRollVariations", "DunkVariations"} <= set(shots[default]))
        check("alley-oops keep theirs",
              all(others(shots[a]) == others(pg1_shots(read(a))) for a in players))
        check("a perfect release is next to impossible",
              near(pg1_content(built[CONTENT], "PerfectShotThreshold"), 0.0001))

        a, b = built[rp.PG1_SCREEN], read(rp.PG1_SCREEN)
        diff = [i for i in range(len(b)) if a[i] != b[i]]
        package = upackage.read_package(a)
        hidden = struct.pack("<ii", *package.fname(rp.HIDDEN))
        bar = [blob for e, blob in zip(package.exports, package.export_blobs)
               if package.name_text(e.object_name[0]) == "ShootBar" and hidden in blob]
        check("the meter is collapsed and nothing else on the screen moved",
              0 < len(diff) <= 8 and diff[-1] - diff[0] < 8 and len(bar) == 1)

        over = dict(built)
        check("twice is the same as once",
              not rp.build_pg1(lambda n: over.get(n) or read(n), names))
        packs = {CONTENT: unlockpacks.build(read(CONTENT))}
        mixed = rp.build_pg1(lambda n: packs.get(n) or read(n), [])[CONTENT]
        check("it keeps other edits of the content file",
              near(pg1_content(mixed, "PerfectShotThreshold"), 0.0001)
              and pg1_content(mixed, "ExperienceLoseOffline") >= unlockpacks.MATCH_XP
              and unlockpacks.build(mixed) == mixed)


# --------------------------------------------------------------------- PG2

def pg2_shots(pair: gp.Pair) -> dict[str, list[tuple]]:
    asset = gp.Asset(pair)
    out: dict[str, list[tuple]] = {}
    for prop in asset.props(asset.index_of("")).items:
        if prop.type == "ArrayProperty" and prop.inner == "StructProperty":
            for row in prop.value.items:
                have = {p.name: p.value for p in row} if isinstance(row, list) else {}
                if "OkAmplitude" in have:
                    out.setdefault(prop.name, []).append(tuple(have[f] for f in FIELDS))
    return out


def everything(pair: gp.Pair) -> list[bytes]:
    package = gp.Asset(pair).package
    return [package.payload(i) for i in range(len(package.exports))]


def pg2_game(root) -> None:
    print("\nNBA 2K Playgrounds 2")
    archive = pg2.PG2Archive(root)
    read = gp.archive_reader(archive)
    names = [f for f in archive.files if f.startswith(rp.PG2_PLAYERS)]
    built = rp.build_pg2(read, names)
    players = [a for a in built if a.startswith(rp.PG2_PLAYERS)]
    default = rp.PG2_PLAYERS + "_DefaultPlayerParameters"
    check("the default player and those with their own shots change",
          default in players and len(players) > 50, str(len(players)))
    check("besides them only the content and the match screen",
          set(built) - set(players) == {gp.GAMEPLAY_ASSET, rp.PG2_SCREEN})
    shots = {a: pg2_shots(built[a]) for a in players}
    check("every jump shot, layup and dunk has the wide window",
          all(windows_ok(s) for s in shots.values())
          and {"ShootVariations", "FingerRollVariations", "DunkVariations"} <= set(shots[default])
          and any("LegendaryShootVariations" in s for s in shots.values()))
    check("alley-oops keep theirs",
          all(others(shots[a]) == others(pg2_shots(read(a))) for a in players))
    check("player files change no size and no names",
          all([len(x) for x in built[a]] == [len(x) for x in read(a)]
              and built[a][0] == read(a)[0] for a in players))
    asset = gp.Asset(built[gp.GAMEPLAY_ASSET])
    check("a perfect release is next to impossible",
          near(asset.get(asset.index_of(""), "PerfectShotThreshold"), 0.0001))

    old, new = everything(read(rp.PG2_SCREEN)), everything(built[rp.PG2_SCREEN])
    changed = [i for i, (x, y) in enumerate(zip(old, new)) if x != y]
    asset = gp.Asset(built[rp.PG2_SCREEN])
    check("one panel of the match screen is hidden and the rest is as it was",
          len(old) == len(new) and len(changed) == 1
          and asset.props(changed[0]).get("Visibility") == rp.HIDDEN, str(changed))
    check("twice is the same as once", not rp.build_pg2(gp.overlay(read, built), names))
    both = gp.stack(read, lambda r: gp.build_assets(r, {"PerfectPointBonus": 3}),
                    lambda r: rp.build_pg2(r, names))
    asset = gp.Asset(both[gp.GAMEPLAY_ASSET])
    index = asset.index_of("")
    check("it stacks with a slider in the same file", asset.get(index, "PerfectPointBonus") == 3
          and near(asset.get(index, "PerfectShotThreshold"), 0.0001))


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; skipped")
    else:
        pg1(root)
    root = pg2.resolve_pg2_root()
    if root is None:
        print("NBA 2K Playgrounds 2 not found; skipped")
    else:
        pg2_game(root)
    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {', '.join(FAILURES)}")
        return 1
    print("all Real Player % checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
