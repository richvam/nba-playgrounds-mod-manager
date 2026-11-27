"""Physics page: Game.ini keys beside the rules, restore, packs - in a sandbox.

    python tests/test_physics.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_phys_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, modpack, rosteradd, tips  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZPhysTest_P.pak"
CONTENT = rosteradd.DEFAULT_CONTENT_ASSET
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("game not found; skipped.")
        return 0
    real_pak = gamepath.mod_pak_path(root)
    real_before = (real_pak.exists(), real_pak.stat().st_size if real_pak.exists() else 0)
    tmp = Path(tempfile.mkdtemp(prefix="nbapg_tips_"))
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    try:
        from nbapg import gameconfig
        shipped = mm.shipped_physics()
        check("all settings have shipped values", len(shipped) == len(gameconfig.PHYSICS))
        mm.apply_rules({"FarPointValue": "4"})
        mm.apply_physics({**shipped, "DunkMaxDistance": "1200", "OkShotHoopRestitution": "0.25"})
        check("only changed keys are written", mm.user_physics() == {
            "DunkMaxDistance": "1200", "OkShotHoopRestitution": "0.25"}, str(mm.user_physics()))
        check("the rules are untouched", mm.user_rules() == {"FarPointValue": "4"})
        mm.commit()
        ini = gameconfig.user_config_path().read_text(encoding="utf-8")
        check("Game.ini has the character and ball sections",
              "[/Script/NBAPlaygrounds.NBCharacter]" in ini and "DunkMaxDistance=1200" in ini
              and "[/Script/NBAPlaygrounds.NBBall]" in ini and "FarPointValue=4" in ini)
        try:
            mm.apply_physics({"HoopRadius": "500"})
            check("out-of-range is refused", False)
        except modmanager.ModManagerError:
            check("out-of-range is refused", True)
        path = tmp / "phys.pgmod"
        pack = modpack.export(mm, path, "Physics")
        check("physics are exported", any(e.kind == "physics" for e in pack.entries))
        mm.restore_physics()
        check("restore removes them, keeps the rules",
              mm.user_physics() == {} and mm.user_rules() == {"FarPointValue": "4"})
        done, problems = modpack.install(mm, modpack.read(path), work_dir=tmp / "x")
        check("and a pack puts them back", not problems
              and mm.user_physics().get("DunkMaxDistance") == "1200", str(problems))
        mm.restore_physics()
        mm.restore_rules()
        mm.commit()
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        test_pak = gamepath.mod_pak_path(root).with_name(TEST_PAK)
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
