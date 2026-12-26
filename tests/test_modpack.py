"""Mod packs: export, wipe, install, compare - in a private sandbox.

LOCALAPPDATA is redirected before import and the pak gets a test-only name,
so a real install's mods are never touched:

    python tests/test_modpack.py [extra.pgmod]

With a pack path, it is also previewed and installed into the sandbox.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_pack_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from nbapg import gamepath, modmanager, modpack, roster  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZPackTest_P.pak"
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; skipped.")
        return 0
    real_pak = gamepath.mod_pak_path(root)
    real_before = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_pack_"))
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    test_pak = mm.mod_pak_path
    try:
        if mm.mod_count:
            print("sandbox store is not empty; refusing")
            return 1

        print("making mods")
        texture = next(t.asset for t in mm.textures()
                       if t.name == "Basketball_Ball_02_D")
        png = tmp / "ball.png"
        Image.new("RGBA", (64, 64), (200, 30, 30, 255)).save(png)
        mm.import_image(texture, png, apply=False)
        player = next(p for p in mm.players() if p.name.startswith("Aaron"))
        field = roster.CARD_STATS[0]
        current = roster.parse_player(mm.read_original(player.asset), player.asset)
        value = 1 if current is None or current.get(field.key) != 1 else 2
        record = mm.edit_player(player.asset, {field.key: value}, apply=False)
        check("the player edit is recorded", record is not None and record.edits,
              str(record and record.edits))
        default_bp = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/_Default.uasset"
        mm.set_animation_moves(player.asset, "Rebound",
                               [{"from": default_bp, "index": 0},
                                {"from": default_bp, "index": 1, "disabled": True}], apply=False)
        mm.apply_rules({"FarPointValue": "4"})
        mm.apply_sliders(mm.slider_presets()["Rookie"], preset="Rookie", apply=False)
        before = {a: (r.kind, dict(r.edits)) for a, r in mm._mods.items()}

        print("\nexport")
        path = tmp / f"test{modpack.FILE_SUFFIX}"
        pack = modpack.export(mm, path, "Test pack", "tester", "round trip")
        kinds = sorted(e.kind for e in pack.entries)
        check("every kind is exported", kinds == ["player", "rules", "sliders", "texture"],
              str(kinds))
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
        check("the pack carries the source PNG, not a cooked asset",
              any(n.endswith(".png") for n in names)
              and not any(n.endswith(".uasset") for n in names), str(names))

        print("\nwipe and install")
        mm.restore_all()
        mm.restore_rules()
        check("the sandbox is empty again", mm.mod_count == 0 and not mm.user_rules())
        read = modpack.read(path)
        check("the pack reads back", read.name == "Test pack" and len(read.entries) == 4)
        rows = modpack.preview(mm, read)
        check("preview marks everything new",
              all(what == "new" and ok for _, what, ok in rows), str(rows))
        done, problems = modpack.install(mm, read, work_dir=tmp / "x")
        check("install reports no problems", not problems, str(problems))
        after = {a: (r.kind, dict(r.edits)) for a, r in mm._mods.items()}
        check("the same mods come back", after == before,
              f"{sorted(before)} vs {sorted(after)}")
        check("the rules come back", mm.user_rules() == {"FarPointValue": "4"})
        check("a picked move set comes back",
              mm.mod_record(player.asset).animations.get("Rebound")
              == [{"from": default_bp, "index": 0},
                  {"from": default_bp, "index": 1, "disabled": True}])
        check("installing is staged, not written", not test_pak.exists() and mm.unsaved)
        check("the install is one undo step",
              mm.history.undo_label() == "Installed pack Test pack", mm.history.undo_label())
        rows = modpack.preview(mm, read)
        check("a second preview says it replaces", any("replaces" in w for _, w, _ in rows))

        print("\nconflicts")
        clashes = {c.entry.kind: c for c in modpack.conflicts(mm, read)}
        check("every entry now overlaps your mods",
              set(clashes) == {"player", "rules", "sliders", "texture"}, str(sorted(clashes)))
        check("identical ones are marked the same",
              clashes["player"].same and clashes["rules"].same and clashes["sliders"].same)
        other = roster.CARD_STATS[1]
        mm.edit_player(player.asset, {field.key: value, other.key: 3}, apply=False)
        mm.apply_rules({"FarPointValue": "5", "NearPointValue": "1"})
        clashes = {c.entry.kind: c for c in modpack.conflicts(mm, read)}
        lines = clashes["player"].lines
        check("a player conflict names the field only you set",
              any(other.label in ln and "does not set" in ln for ln in lines), str(lines))
        check("a rules conflict names both values",
              any("yours 5, pack 4" in ln for ln in clashes["rules"].lines),
              str(clashes["rules"].lines))
        ids = {c.entry.kind: c.entry.id for c in clashes.values()}
        modpack.install(mm, read, [ids["player"], ids["rules"]], work_dir=tmp / "z",
                        choices={ids["player"]: modpack.KEEP,
                                 ids["rules"]: modpack.MERGE})
        record = mm._mods[player.asset]
        check("Keep mine leaves your player edit alone",
              record.edits.get(other.key) == 3, str(record.edits))
        check("Merge takes the pack's value and keeps your other one",
              mm.user_rules() == {"FarPointValue": "4", "NearPointValue": "1"},
              str(mm.user_rules()))
        modpack.install(mm, read, [ids["player"]], work_dir=tmp / "w",
                        choices={ids["player"]: modpack.MERGE})
        record = mm._mods[player.asset]
        check("Merge on a player keeps your extra field",
              record.edits.get(other.key) == 3 and record.edits.get(field.key) == value,
              str(record.edits))

        print("\nbad packs")
        bad = tmp / "bad.pgmod"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("manifest.json", '{"format": 1, "entries": [{"kind": "texture", '
                                        '"asset": "x", "file": "../../evil.png"}]}')
        try:
            modpack.read(bad)
            check("a path escaping the pack is refused", False)
        except modpack.PackError:
            check("a path escaping the pack is refused", True)

        if len(sys.argv) > 1:
            print(f"\nextra pack {sys.argv[1]}")
            extra = modpack.read(sys.argv[1])
            for e, what, ok in modpack.preview(mm, extra):
                print(f"    {e.kind:8} {e.title:30} {what}")
            done, problems = modpack.install(mm, extra, work_dir=tmp / "y")
            print("    done:", done)
            check("the extra pack installs", not problems, str(problems))
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.restore_rules()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        if test_pak.exists():
            test_pak.unlink()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(_STORE, ignore_errors=True)

    real_after = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    check("the real override pak was never touched", real_after == real_before)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
