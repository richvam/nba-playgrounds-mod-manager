"""Gameplay sliders, verified against the real install.

Covers the slider catalogue, the difficulty presets derived from the game's own
Easy/Normal/Hard configs, the package rewrite (including appending a property a
cooked asset left at its class default), set files, and the full apply/restore
lifecycle through the mod manager.

Creates and then removes only the manager's own override pak. Run:
    python tests/test_sliders.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, roster, sliders, upackage, upak

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def ai_property_union(read_asset, assets) -> set[str]:
    names: set[str] = set()
    for asset in assets:
        package = upackage.read_package(read_asset(asset))
        props = roster.walk_properties(package.export_blobs[0], package.name_list(), 0)
        names |= {p.name for p in props or []}
    return names


def main() -> int:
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

    read = mm.read_original
    tmp = tempfile.mkdtemp(prefix="nbapg-sliders-")
    ok_state = True

    try:
        # ------------------------------------------------------- catalogue
        print("\ncatalogue")
        ids = [s.id for cat in sliders.CATEGORIES for s in cat.sliders]
        check("no duplicate slider ids", len(ids) == len(set(ids)),
              f"{len(ids)} sliders")
        check("every slider has a range",
              all(s.minimum < s.maximum for s in sliders.ALL_SLIDERS.values()))
        check("every slider is int or float",
              all(s.kind in ("int", "float") for s in sliders.ALL_SLIDERS.values()))

        ai_assets = sliders.ai_config_assets(mm.archive.names())
        check("all 56 AI configs found", len(ai_assets) == 56, str(len(ai_assets)))
        check("tournament set excludes the difficulties and the tutorial",
              len(sliders.tournament_assets(mm.archive.names())) == 52)

        shipped = ai_property_union(read, ai_assets)
        exposed = {s.key for s in sliders.AI_SLIDERS}
        check("no slider names a property the game does not have",
              not (exposed - shipped), str(sorted(exposed - shipped)))
        check("every CPU property is exposed except the reserved one",
              shipped - exposed == set(sliders.RESERVED_AI_KEYS),
              str(sorted(shipped - exposed)))

        # Appending a property the cooked asset omitted means choosing its
        # type ourselves. Getting that wrong would write a package the engine
        # mis-parses, so it is checked against every type the game itself uses.
        shipped_types: dict[str, set[str]] = {}
        for asset in ai_assets:
            package = upackage.read_package(read(asset))
            for prop in roster.walk_properties(package.export_blobs[0],
                                               package.name_list(), 0) or []:
                shipped_types.setdefault(prop.name, set()).add(prop.type)
        for target in sliders.GROUP_TARGETS.values():
            package = upackage.read_package(read(target.asset))
            index = sliders._export_index(package, target.export)
            for prop in roster.walk_properties(package.export_blobs[index],
                                               package.name_list(), 0) or []:
                shipped_types.setdefault(prop.name, set()).add(prop.type)

        mistyped = []
        for spec in sliders.ALL_SLIDERS.values():
            if spec.part or spec.array:         # array fields are never appended
                continue
            adds = sliders._ADD_AS.get(
                spec.key, "IntProperty" if spec.kind == "int" else "FloatProperty")
            if shipped_types.get(spec.key) != {adds}:
                mistyped.append((spec.key, sorted(shipped_types.get(spec.key, ())), adds))
        check("an appended property gets the type the game uses for it",
              not mistyped, str(mistyped[:3]))

        wanted_globals = {s.id for s in sliders.ALL_SLIDERS.values()
                          if s.group != sliders.GROUP_AI}
        found_globals = sliders.read_globals(read)
        check("every global slider resolves in its asset",
              set(found_globals) == wanted_globals,
              str(sorted(wanted_globals - set(found_globals))))

        # --------------------------------------------------------- presets
        print("\ndifficulty presets")
        presets = sliders.presets(read)
        check("five 2K-named tiers",
              tuple(presets) == sliders.PRESET_NAMES, str(tuple(presets)))
        check("every tier covers every slider",
              all(set(v) == set(sliders.ALL_SLIDERS) for v in presets.values()))

        easy = sliders.read_ai_level(read, "Easy")
        normal = sliders.read_ai_level(read, "Normal")
        hard = sliders.read_ai_level(read, "Hard")
        check("Rookie is the shipped Easy CPU",
              all(sliders.same_value(sliders.ALL_SLIDERS[k], presets["Rookie"][k], v)
                  for k, v in easy.items()))
        check("All-Star is the shipped Normal CPU",
              all(sliders.same_value(sliders.ALL_SLIDERS[k], presets["All-Star"][k], v)
                  for k, v in normal.items()))
        check("Superstar is the shipped Hard CPU",
              all(sliders.same_value(sliders.ALL_SLIDERS[k], presets["Superstar"][k], v)
                  for k, v in hard.items()))
        check("every preset value is inside its slider's range",
              all(s.minimum <= presets[name][key] <= s.maximum
                  for name in sliders.PRESET_NAMES
                  for key, s in sliders.ALL_SLIDERS.items()))
        check("Hall of Fame is at least as aggressive as Superstar",
              presets["Hall of Fame"]["BlockProbabilities"]
              >= presets["Superstar"]["BlockProbabilities"]
              and presets["Hall of Fame"]["MinStealWaitTime"]
              <= presets["Superstar"]["MinStealWaitTime"])
        check("the tiers ramp monotonically on a representative slider",
              [presets[n]["StealProbabilities"] for n in sliders.PRESET_NAMES]
              == sorted(presets[n]["StealProbabilities"] for n in sliders.PRESET_NAMES))

        # ------------------------------------------------------- packaging
        print("\npackage rewriting")
        check("every AI config round-trips unchanged when nothing is edited",
              all(upackage.read_package(read(a)).to_bytes() == read(a)
                  for a in ai_assets))

        # Written back into the config it came from, a stock set is a no-op.
        # Written into the other two it is not, which is the whole point: one
        # slider set overrides all three difficulty buttons.
        stock = sliders.read_current(read, "Normal")
        normal_asset = f"{sliders.AI_DIR}AIConfig_Normal.uasset"
        check("a stock set rebuilds nothing it came from",
              not sliders.build_assets(read, stock, [normal_asset]))
        check("a stock set does retune the other difficulties",
              set(sliders.build_assets(read, stock, sliders.DIFFICULTY_ASSETS))
              == set(sliders.DIFFICULTY_ASSETS) - {normal_asset})

        hof = presets["Hall of Fame"]
        built = sliders.build_assets(read, hof, sliders.DIFFICULTY_ASSETS)
        check("a Hall of Fame set rewrites the three difficulty configs",
              set(sliders.DIFFICULTY_ASSETS) <= set(built), str(sorted(built)))
        check("every rebuilt package re-serialises identically",
              all(upackage.read_package(d).to_bytes() == d for d in built.values()))

        easy_asset = f"{sliders.AI_DIR}AIConfig_Easy.uasset"
        before = ai_property_union(read, [easy_asset])
        after = ai_property_union(lambda a: built[a], [easy_asset])
        check("a property the cooked asset omitted is appended",
              "PushProbabilities" not in before and "PushProbabilities" in after)
        check("appending keeps every property the asset already had",
              before <= after, str(sorted(before - after)))

        readback = sliders.read_current(lambda a: built.get(a) or read(a), "Hard")
        wrong = [k for k, v in hof.items()
                 if not sliders.same_value(sliders.ALL_SLIDERS[k], v, readback.get(k))]
        check("every applied value reads back", not wrong, str(wrong[:5]))

        # ------------------------------------------------------- set files
        print("\nslider set files")
        path = os.path.join(tmp, "test set.json")
        tuned = dict(hof)
        tuned["PerfectShotThreshold"] = 0.06
        sliders.save_set(path, tuned, name="Test Set", preset="Hall of Fame",
                         tournaments=True)
        values, meta = sliders.load_set(path)
        check("a saved set reloads intact",
              len(values) == len(tuned)
              and all(sliders.same_value(sliders.ALL_SLIDERS[k], v, tuned[k])
                      for k, v in values.items()))
        check("set metadata survives the round trip",
              meta["name"] == "Test Set" and meta["preset"] == "Hall of Fame"
              and meta["tournaments"] is True, str(meta))

        forward = os.path.join(tmp, "forward.json")
        with open(path, encoding="utf-8") as fh:
            blob = fh.read().replace('"values": {',
                                     '"values": {\n    "NotARealSlider": 1,', 1)
        with open(forward, "w", encoding="utf-8") as fh:
            fh.write(blob)
        values, meta = sliders.load_set(forward)
        check("an unknown setting is reported, not fatal",
              meta["skipped"] == ["NotARealSlider"] and len(values) == len(tuned),
              str(meta["skipped"]))

        junk = os.path.join(tmp, "junk.json")
        with open(junk, "w", encoding="utf-8") as fh:
            fh.write('{"format": "something-else"}')
        try:
            sliders.load_set(junk)
            check("a foreign file is refused", False)
        except sliders.SliderError:
            check("a foreign file is refused", True)

        # ------------------------------------------------------- lifecycle
        print("\napply and restore")
        check("nothing applied to begin with", not mm.sliders_active)
        check("the working set starts at stock",
              all(sliders.same_value(sliders.ALL_SLIDERS[k], v, stock[k])
                  for k, v in mm.slider_values().items()))

        # `tuned` moves a global as well as the CPU sliders, so it reaches one
        # asset more than the pure Hall of Fame set does.
        expected = sliders.build_assets(read, tuned, sliders.DIFFICULTY_ASSETS)
        check("a set that moves a global reaches beyond the AI configs",
              sliders.DEFAULT_CONTENT_ASSET in expected, str(sorted(expected)))
        count = mm.apply_sliders(tuned, preset="Hall of Fame", tournaments=False)
        check("applying writes the expected assets", count == len(expected),
              f"{count} vs {len(expected)}")
        check("the mods are tagged as slider mods",
              mm.slider_mod_count == count and mm.mod_count == count)
        check("the override pak is written", mm.mod_pak_path.is_file())
        check("the pak matches the mod list", mm.verify_mod_pak()[0])

        live = sliders.read_current(mm.read_effective, "Hard")
        check("the game now reads the tuned values",
              sliders.same_value(sliders.ALL_SLIDERS["PerfectShotThreshold"],
                                 live["PerfectShotThreshold"], 0.06))
        check("the working set reports what was applied",
              sliders.same_value(sliders.ALL_SLIDERS["PerfectShotThreshold"],
                                 mm.slider_values()["PerfectShotThreshold"], 0.06)
              and mm.slider_preset == "Hall of Fame")

        wide = mm.apply_sliders(tuned, preset="Hall of Fame", tournaments=True)
        check("widening to the tournaments writes more assets", wide > count,
              f"{wide} vs {count}")
        narrow = mm.apply_sliders(tuned, preset="Hall of Fame", tournaments=False)
        check("narrowing again drops the tournament assets", narrow == count,
              str(narrow))
        check("no stale slider mods are left behind", mm.slider_mod_count == count)
        check("the pak still matches the mod list", mm.verify_mod_pak()[0])

        _, entries = upak.read_index(str(mm.mod_pak_path))
        check("the pak holds exactly the slider assets",
              set(entries) == set(mm.modded_assets()), str(len(entries)))

        dropped = mm.restore_sliders()
        check("restoring stock drops every slider mod", dropped == count)
        check("no mods remain", mm.mod_count == 0 and not mm.sliders_active)
        check("the override pak is removed", not mm.mod_pak_path.exists())
        back = sliders.read_current(mm.read_effective, "Normal")
        check("the shipped values are back",
              all(sliders.same_value(sliders.ALL_SLIDERS[k], v, back[k])
                  for k, v in stock.items()))

        # Applying twice must not compound: assets are always rebuilt from the
        # shipped originals rather than from the previous mod.
        mm.apply_sliders(tuned, preset="Hall of Fame")
        first = {a: mm._mod_file(a).read_bytes() for a in mm.modded_assets()}
        mm.apply_sliders(tuned, preset="Hall of Fame")
        second = {a: mm._mod_file(a).read_bytes() for a in mm.modded_assets()}
        check("re-applying the same set is byte-identical", first == second)
        check("restore_all clears slider state too",
              mm.restore_all() == len(first) and not mm.sliders_active
              and not mm._slider_state_path.exists())
        ok_state = mm.mod_count == 0

    finally:
        # Leave the install exactly as we found it, even on failure.
        try:
            if mm.mod_count or mm.mod_pak_path.exists():
                mm.restore_all()
        except Exception as exc:
            print(f"  cleanup warning: {exc}")
        mm.close()
        for name in os.listdir(tmp):
            os.unlink(os.path.join(tmp, name))
        os.rmdir(tmp)

    print()
    check("install left clean", ok_state and not mm.mod_pak_path.exists())
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed:")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
