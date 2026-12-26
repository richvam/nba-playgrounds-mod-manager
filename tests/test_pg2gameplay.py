"""PG2 sliders, rules, cameras, physics, season, tips and Game.ini.

Reads the installed game's paks, never writes to them.

    python tests/test_pg2gameplay.py
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_pg2game_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import pg2, pg2campaign, pg2config, pg2gameplay as gp, pg2pkg, pg2tips, sliders, upak  # noqa: E402

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def refused(name: str, call, *errors) -> None:
    try:
        call()
    except errors:
        check(name, True)
    else:
        check(name, False, "was accepted")


def leaves(pair) -> dict[tuple, object]:
    """Every property value of a package, flattened, through pg2's own reader
    rather than the writer's, so the two check each other."""
    out: dict[tuple, object] = {}

    def visit(path, value):
        if isinstance(value, dict):
            for k, v in value.items():
                visit(path + (k,), v)
        elif isinstance(value, (list, tuple)):
            for i, v in enumerate(value):
                visit(path + (i,), v)
        else:
            out[path] = value
    package = pg2.read_package_420(*pair)
    for i, export in enumerate(package.exports):
        visit((export.object_name,), pg2.read_properties(package, i) or {})
    return out


def differences(old, new) -> list[tuple]:
    a, b = leaves(old), leaves(new)
    return sorted((k for k in a.keys() | b.keys() if a.get(k) != b.get(k)), key=str)


def raw_tags(pair) -> dict[tuple, bytes]:
    """The bytes of each top-level property of each class default object.

    Walks the tags without decoding values: pg2's reader stops at the first
    struct it does not know (the ball's Box2D), which would hide later edits.
    """
    package, out = pg2.read_package_420(*pair), {}
    header = {"StructProperty": 24, "BoolProperty": 1, "MapProperty": 16, "ByteProperty": 8,
              "EnumProperty": 8, "ArrayProperty": 8, "SetProperty": 8}
    for i, export in enumerate(package.exports):
        if not export.object_name.startswith("Default__"):
            continue
        blob, at = package.export_blob(i), 0
        while True:
            name, _, kind, _, size, index = struct.unpack_from("<6i", blob, at) \
                if package.names[struct.unpack_from("<i", blob, at)[0]] != "None" else [None] * 6
            if name is None:
                break
            end = at + 24 + header.get(package.names[kind], 0)
            end += (17 if blob[end] else 1) + size
            out[package.names[name], index] = blob[at:end]
            at = end
        out["after the list", 0] = blob[at:]
    return out


def moved(spec: gp.Slider, value: float) -> float:
    """A different value the slider allows."""
    step = max(1.0, (spec.maximum - spec.minimum) / 8) if spec.kind == "int" \
        else (spec.maximum - spec.minimum) / 8
    up = gp.clamp(spec, value + step)
    return up if not gp.same_value(spec.kind, up, value) else gp.clamp(spec, value - step)


def test_sliders(read) -> None:
    print("sliders")
    shipped = gp.shipped_by_level(read)
    check("every CPU slider has a shipped value", all(shipped.values()))
    everything = gp.read_globals(read)
    check("every global slider has a shipped value",
          all(s.id in everything for s in gp.ALL_SLIDERS.values() if s.group != gp.GROUP_AI))
    rows = [(s, v) for s in gp.AI_SLIDERS for v in shipped[s.id].values()]
    rows += [(gp.ALL_SLIDERS[k], v) for k, v in everything.items()]
    outside = [s.id for s, v in rows if not s.minimum <= v <= s.maximum]
    check("shipped values fit their ranges", not outside, str(outside))
    wrong = [s.id for s, v in rows if isinstance(v, int) != (s.kind == "int")]
    check("kinds match the stored types", not wrong, str(wrong))
    check("ids are unique", len(gp.ALL_SLIDERS) == sum(len(c.sliders) for c in gp.CATEGORIES))

    check("nothing changed builds nothing",
          not gp.build_assets(read, everything, season=True)
          and not gp.changes(gp.read_current(read, "Hard"), gp.read_current(read, "Hard")))

    current = gp.read_current(read, "Medium")
    target = {k: moved(gp.ALL_SLIDERS[k], v) for k, v in current.items()}
    built = gp.build_assets(read, target)
    after = gp.overlay(read, built)
    for level in gp.AI_LEVELS:
        got = gp.read_ai_level(after, level)
        bad = [s.id for s in gp.AI_SLIDERS if s.id in target
               and not gp.same_value(s.kind, got.get(s.id), target[s.id])]
        check(f"every CPU slider reaches {level}", not bad, str(bad[:5]))
    got = gp.read_globals(after)
    bad = [k for k in everything if not gp.same_value(gp.ALL_SLIDERS[k].kind, got[k], target[k])]
    check("every global slider is written", not bad, str(bad[:5]))
    stable = [p for p, pair in built.items()
              if pg2pkg.Package.from_parts(*pair).to_parts() != pair]
    check("built packages read back byte for byte", not stable, str(stable))
    allowed = {s.id.split(".")[0].split("[")[0] for s in gp.ALL_SLIDERS.values()}
    stray = [d for p, pair in built.items() for d in differences(read(p), pair)
             if d[1].split("[")[0] not in allowed]
    check("no property outside the sliders moved", not stray, str(stray[:5]))

    one = gp.build_assets(read, {"BlockAttachBallDistance": 300})
    check("one slider changes one value", list(one) == [gp.CHARACTER_ASSET]
          and len(differences(read(gp.CHARACTER_ASSET), one[gp.CHARACTER_ASSET])) == 1)

    # A value Easy only inherits has to be added to it, not to the parent.
    path = gp.AI_ASSETS["Easy"]
    own = gp.Asset(read(path))
    key = next(s.id for s in gp.AI_SLIDERS if "Easy" in shipped[s.id]
               and own.get(own.index_of(""), s.id) is None and "." not in s.id)
    built = gp.build_assets(read, {key: moved(gp.ALL_SLIDERS[key], shipped[key]["Easy"])}, ["Easy"])
    check("an inherited value is added to the difficulty only", list(built) == [path]
          and [d[1] for d in differences(read(path), built[path])] == [key], key)

    vector = gp.build_assets(read, {"LooseWinPressureZone.X": 77}, ["Easy"])
    got = gp.read_ai_level(gp.overlay(read, vector), "Easy")
    before = gp.read_ai_level(read, "Easy")
    check("half a vector keeps its other half", got["LooseWinPressureZone.X"] == 77
          and got["LooseWinPressureZone.Y"] == before["LooseWinPressureZone.Y"])

    season = gp.build_assets(read, target, season=True)
    paths = {p for group in gp.SEASON_ASSETS.values() for p in group}
    check("season configs are only written when asked", paths & set(season)
          and not paths & set(gp.build_assets(read, target)))
    check("online and parent configs are never written",
          not any("Championship" in p or "_Default" in p for p in season))
    refused("an unknown slider is refused",
            lambda: gp.build_assets(read, {"SoftCurrency": 1}), gp.PG2GameplayError)


def test_presets(read) -> None:
    print("presets")
    presets = gp.presets(read)
    check("five tiers", tuple(presets) == gp.PRESET_NAMES)
    for name, level in zip(gp.PRESET_NAMES, gp.AI_LEVELS):
        values = gp.read_ai_level(read, level)
        check(f"{name} is the shipped {level}",
              all(gp.same_value(gp.ALL_SLIDERS[k].kind, presets[name][k], v)
                  for k, v in values.items()))
    check("presets hold CPU sliders only, all in range", all(
        gp.ALL_SLIDERS[k].group == gp.GROUP_AI
        and gp.ALL_SLIDERS[k].minimum <= v <= gp.ALL_SLIDERS[k].maximum
        for values in presets.values() for k, v in values.items()))
    path = Path(_STORE) / "set.json"
    gp.save_set(path, presets["Superstar"], "Mine", "NBA", season=True)
    values, meta = gp.load_set(path)
    check("a set file round-trips", meta["season"] and not meta["skipped"] and all(
        gp.same_value(gp.ALL_SLIDERS[k].kind, values[k], v) or abs(values[k] - v) < 1e-5
        for k, v in presets["Superstar"].items()))
    check("a set saved under an old preset name gets the new one", meta["preset"] == "Superstar")
    check("the names are 2K's", gp.PRESET_NAMES == sliders.PRESET_NAMES)
    path.write_text('{"format": "nbapg-sliders", "values": {"StealProbabilities": 5}}')
    refused("a PG1 set is refused", lambda: gp.load_set(path), gp.PG2GameplayError)


def test_rules_and_physics(read) -> None:
    for title, table, shipped, build in (
            ("rules", pg2config.RULE_BY_KEY, pg2config.shipped_rules, pg2config.build_rules),
            ("physics", pg2config.PHYSICS_BY_KEY, pg2config.shipped_physics,
             pg2config.build_physics)):
        print(title)
        values = shipped(read)
        check("shipped values are exactly the known ones",
              set(values) == {k for k, s in table.items() if s.known})
        check("shipped values build nothing", not build(read, values))
        target = {}
        for k, s in table.items():
            if s.kind == "enum":
                target[k] = next(c for c in s.choices if c != values[k])
            else:
                middle = (s.low + s.high) / 2
                target[k] = str(int(middle)) if s.kind == "int" else pg2config.format_number(middle)
        built = build(read, target)
        got = shipped(gp.overlay(read, built))
        bad = [k for k in table if got.get(k) != target[k]]
        check("every setting is written, unset ones added", not bad, str(bad[:5]))
        touched = set()
        for path, pair in built.items():
            old, new = raw_tags(read(path)), raw_tags(pair)
            touched |= {name for name, i in old.keys() | new.keys()
                        if old.get((name, i)) != new.get((name, i))}
        expected = {k.split(".")[0].split("[")[0] for k, v in target.items() if values.get(k) != v}
        check("and nothing else", touched == expected, str(touched ^ expected))
        key = next(k for k, s in table.items() if s.kind != "enum")
        for text in ("999999", "nan", "abc"):
            refused(f"{text!r} is refused", lambda: build(read, {key: text}),
                    pg2config.ConfigError)
    for name, values in pg2config.RULE_PRESETS.items():
        check(f"rule preset {name!r} is valid",
              bool(pg2config.build_rules(read, values)) == bool(values))


def test_camera(read) -> None:
    print("cameras")
    for cam, spec in pg2config.CAMERAS.items():
        stock = pg2config.read_camera(read, cam)
        check(f"{spec.label}: every key is shipped", set(stock) == set(spec.keys))
        for name, values in pg2config.camera_presets(read, cam).items():
            built = pg2config.build_camera(read, values, cam)
            got = pg2config.read_camera(gp.overlay(read, built), cam)
            check(f"{spec.label}: {name} applies", got == pg2config.validate_camera(
                read, values, cam) and (bool(built) == (values != stock)))
        extra = {k: "True" if kind == "bool" else "12.5" for k, kind in spec.extra.items()}
        got = pg2config.read_camera(gp.overlay(read, pg2config.build_camera(read, extra, cam)), cam)
        check(f"{spec.label}: unset keys can be added", got == {**stock, **extra})
    error = pg2config.ConfigError
    refused("a bad vector is refused",
            lambda: pg2config.build_camera(read, {"Rotation": "(X=1,Y=2)"}), error)
    refused("a zero field of view is refused",
            lambda: pg2config.build_camera(read, {"FieldOfView": "0"}), error)


def test_season(archive, read) -> None:
    print("season")
    shipped = pg2campaign.shipped_season(read)
    check("every season setting is shipped", set(shipped) == set(pg2campaign.SETTING_BY_KEY))
    check("shipped choices are all offered", pg2campaign.validate_season(shipped) == shipped)
    labels = {}
    for level in gp.AI_LEVELS:
        for path in (gp.AI_ASSETS[level], *gp.SEASON_ASSETS[level]):
            labels[gp.effective(read, path, "", ["Level"])["Level"].rpartition("::")[2]] = path
    check("the CPU level list matches the configs", set(labels) == set(pg2campaign.AI_CHOICES))
    words = {"Bottom01": "bottom", "Top01": "top", "Break": "break", "Playoffs8th": "last 8",
             "Playoffs4th": "last 4", "PlayoffsSemifinal": "semi", "Final": "final",
             "Base": "base"}
    wrong = [k for k, path in labels.items() if "/Season_" in path
             and words[path.rpartition("_")[2]] not in pg2campaign.AI_LEVEL_LABELS[k]]
    check("and its labels", not wrong, str(wrong))
    edit = {"TimeFinalMatch": "MatchTime_3", "MatchForWinPlayOffFinal": "4",
            "SeasonAIConfiguration[2].PlayOff[3]": "Level_36", "FinalSeasonCharLevel": "Silver"}
    built = pg2campaign.build_season(read, edit)
    check("season edits land", pg2campaign.shipped_season(gp.overlay(read, built))
          == {**shipped, **edit} and len(differences(
              read(gp.OFFLINE_ASSET), built[gp.OFFLINE_ASSET])) == len(edit))
    refused("an online CPU level is refused", lambda: pg2campaign.build_season(
        read, {"SeasonAIConfiguration[0].Break": "Level_40"}), pg2campaign.CampaignError)

    teams = {k: pg2campaign.read_team(read, k) for k in pg2campaign.team_keys(archive)}
    check("thirty season teams", len(teams) == 30)
    players = pg2campaign.player_keys(archive)
    check("all starters are known players",
          all(p in players for t in teams.values() for p in t.starters))
    built = pg2campaign.build_teams(read, {
        "AtlantaHawks": {"power": 10}, "BostonCeltics": {"starters": ["007_Bill_Russell"]}})
    after = gp.overlay(read, built)
    atlanta = pg2campaign.read_team(after, "AtlantaHawks")
    boston = pg2campaign.read_team(after, "BostonCeltics")
    check("a strength the team inherits can be set", atlanta.power == 10
          and atlanta.starters == teams["AtlantaHawks"].starters)
    check("one starter changes, the other stays",
          boston.starters == ("007_Bill_Russell", teams["BostonCeltics"].starters[1]))
    check("the teams' other data is untouched", all(
        len(differences(read(p), pair)) == 1 for p, pair in built.items()))
    error = pg2campaign.CampaignError
    for name, edit in (("a missing player", {"starters": ["999_Nobody"]}),
                       ("the same player twice", {"starters": [teams["UtahJazz"].starters[1]]}),
                       ("a strength of 11", {"power": 11}),
                       ("a reward edit", {"reward_id": "x"})):
        refused(f"{name} is refused",
                lambda: pg2campaign.build_teams(read, {"UtahJazz": edit}), error)


def test_tips(read) -> None:
    print("tips")
    pair = read(pg2tips.TIPS_ASSET)
    tips = pg2tips.read_tips(pair)
    check("27 tips", len(tips) == 27)
    check("no edit leaves the bytes alone", pg2tips.build_tips(pair, dict(tips)) == pair)
    first, last = list(tips)[0], list(tips)[-1]
    built = pg2tips.build_tips(pair, {first: "Short.", last: "Nenê says \u201cgo\u201d " * 5})
    got = pg2tips.read_tips(built)
    check("edits land under the same keys", list(got) == list(tips) and got[first] == "Short."
          and got[last].startswith("Nenê") and all(
              got[k] == tips[k] for k in tips if k not in (first, last)))
    package = pg2pkg.Package.from_parts(*built)
    check("the package stays consistent", package.to_parts() == built)
    # Force a rewrite, then put the shipped text back: same bytes as the game's.
    check("undoing an edit restores the shipped bytes",
          pg2tips.build_tips(pg2tips.build_tips(pair, {first: "x"}), {first: tips[first]}) == pair)
    refused("an empty tip is refused", lambda: pg2tips.build_tips(pair, {first: " "}),
            pg2tips.TipsError)
    refused("an unknown tip is refused", lambda: pg2tips.build_tips(pair, {"nope": "x"}),
            pg2tips.TipsError)


def test_ini(archive) -> None:
    print("Game.ini")
    shipped = pg2config.shipped_ini(archive)
    check("every ini setting is shipped", set(shipped) == set(pg2config.INI_BY_KEY), str(shipped))
    check("shipped ini values are valid", pg2config.validate_ini(shipped) == shipped)
    edit, other = {"IntroRoundSeconds": "1", "bMoviesAreSkippable": "True"}, \
        {"TimeFromEndRoundToNext": "2"}
    path = pg2config.user_config_path()
    check("the test is sandboxed", str(path).startswith(_STORE))
    theirs = ("; mine\r\n[/Script/NBAPlaygrounds2.NB2GameModeThreePoint]\r\nIntroRoundSeconds=9\r\n"
              "+List=a\r\n+List=b\r\n")
    for name, old in (("no file", None), ("the game's blank file", b"\r\n"),
                      ("someone's file", theirs.encode()),
                      ("no final line break", theirs.rstrip().encode()),
                      ("8-bit text", b"; caf\xe9 \x81\n[A]\nb=1\n"),
                      ("UTF-8 with BOM", b"\xef\xbb\xbf[A]\r\nb=\xc3\xa9"),
                      ("UTF-16", b"\xff\xfe" + theirs.encode("utf-16-le")),
                      ("UTF-16, only a BOM", b"\xff\xfe")):
        path.unlink(missing_ok=True)
        if old is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(old)
        pg2config.write_user_ini(edit)
        first = pg2config.user_ini() == edit and (old is None or path.read_bytes().startswith(old))
        pg2config.write_user_ini(other)
        second = pg2config.user_ini() == other
        cleared = pg2config.clear_user_ini()
        now = path.read_bytes() if path.exists() else None
        check(f"{name}: written, replaced, restored exactly",
              first and second and cleared and now == old)
    check("clearing twice is harmless", not pg2config.clear_user_ini())
    pg2config.write_user_ini(edit)
    path.write_bytes(path.read_bytes() + b"[Later]\r\nx=1\r\n")
    pg2config.write_user_ini(other)
    pg2config.clear_user_ini()
    check("lines added after the block survive", path.read_bytes().endswith(b"[Later]\r\nx=1\r\n"))
    # As PG2 leaves the file after a run: saved again, every comment gone.
    stripped = b"[/Script/NBAPlaygrounds2.NB2GameModeThreePoint]\r\nIntroRoundSeconds=12\r\n"
    ours = {"IntroRoundSeconds": "12"}
    merge = pg2config.merge_ini
    check("our settings go even without their markers",
          merge(b"[A]\r\nb=1\r\n\r\n" + stripped, {}, ours) == b"[A]\r\nb=1\r\n\r\n")
    check("and are not doubled by the next Save",
          merge(stripped, {"IntroRoundSeconds": "9"}, ours).count(b"IntroRoundSeconds") == 1)
    theirs = stripped.replace(b"=12", b"=20")
    check("a value we did not write stays", merge(theirs, {}, ours) == theirs)
    more = stripped + b"Other=1\r\n"
    check("so does the rest of the section",
          merge(more, {}, ours) == more.replace(b"IntroRoundSeconds=12\r\n", b""))
    refused("a foreign key is refused",
            lambda: pg2config.write_user_ini({"BalanceVersion": "1"}), pg2config.ConfigError)


def test_together(read) -> None:
    print("together")
    steps = (lambda r: gp.build_assets(r, {"BlockAttachBallDistance": 200, "FirstPointBonus": 5}),
             lambda r: pg2config.build_rules(r, {"MapMatchTimeSetting[0].TimeValue": "60"}),
             lambda r: pg2config.build_physics(r, {"DunkMaxDistance": "1500"}),
             lambda r: pg2campaign.build_season(r, {"MatchForWinPlayOff": "1"}))
    built = gp.stack(read, *steps)
    after = gp.overlay(read, built)
    now = gp.read_globals(after)
    check("builders stack on shared assets", now["BlockAttachBallDistance"] == 200
          and now["FirstPointBonus"] == 5
          and pg2config.shipped_rules(after)["MapMatchTimeSetting[0].TimeValue"] == "60"
          and pg2config.shipped_physics(after)["DunkMaxDistance"] == "1500"
          and pg2campaign.shipped_season(after)["MatchForWinPlayOff"] == "1")
    pak = Path(_STORE) / "test.pak"
    pg2pkg.write_pak(pak, gp.pak_files(built))
    mount, entries = upak.read_index(pak)
    with open(pak, "rb") as fh:
        stored = {(mount + n)[len(pg2.PG2_MOUNT_PREFIX):]: upak.read_entry(fh, e)
                  for n, e in entries.items()}
    check("the edits survive a pak", stored == gp.pak_files(built))
    keys = [*gp.ALL_SLIDERS, *pg2config.RULE_BY_KEY, *pg2config.PHYSICS_BY_KEY,
            *pg2config.INI_BY_KEY, *pg2campaign.SETTING_BY_KEY]
    banned = ("currency", "coin", "price", "championship", "online", "balance", "pack", "diamond")
    bad = [k for k in keys if any(w in k.lower() for w in banned)]
    check("no currency, store or online keys are offered", not bad, str(bad))


def main() -> int:
    root = pg2.resolve_pg2_root()
    if root is None:
        print("NBA Playgrounds 2 not found; skipped.")
        return 0
    try:
        with pg2.PG2Archive(root) as archive:
            read = gp.archive_reader(archive)
            test_sliders(read)
            test_presets(read)
            test_rules_and_physics(read)
            test_camera(read)
            test_season(archive, read)
            test_tips(read)
            test_ini(archive)
            test_together(read)
    finally:
        shutil.rmtree(_STORE, ignore_errors=True)
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
