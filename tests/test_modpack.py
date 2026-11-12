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
        check("installing is staged, not written", not test_pak.exists() and mm.unsaved)
        check("the install is one undo step",
              mm.history.undo_label() == "Installed pack Test pack", mm.history.undo_label())
        rows = modpack.preview(mm, read)
        check("a second preview says it replaces", any("replaces" in w for _, w, _ in rows))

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
