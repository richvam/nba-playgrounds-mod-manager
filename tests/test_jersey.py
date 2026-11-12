"""Own jerseys for added players, verified against a real NBA Playgrounds install.

The mod store and the override pak are both redirected to a temporary folder,
so the game folder is never written. Run:
    python tests/test_jersey.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILURES: list[str] = []

PIPPEN = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/049_Scottie_Pippen.uasset"
PIPPEN_DIR = "NBAPlaygrounds/Content/Characters/Models/Players/049_ScottiePippen/"
PIPPEN_HOME = PIPPEN_DIR + "ScottiePippen_Cloth_mat.uasset"
PIPPEN_AWAY = PIPPEN_DIR + "ScottiePippen_Cloth_mat2.uasset"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def library_checks(archive) -> None:
    import numpy as np
    from nbapg import jersey, material, upackage

    print("\nchild material")
    data = archive.read(PIPPEN_HOME)
    check("shipped jersey material round-trips", upackage.read_package(data).to_bytes() == data)
    shipped = jersey.describe_material(data)
    check("shipped jersey carries a static permutation and a shader map",
          shipped["static_permutation"] and shipped["tail"] > 1_000_000,
          f"{shipped['tail']} bytes after the properties")
    dst = "NBAPlaygrounds/Content/Characters/Models/Players/900_Test_Guy/900_Test_Guy_Cloth_Home_Mat.uasset"
    new_d = "NBAPlaygrounds/Content/Characters/Models/Players/900_Test_Guy/900_Test_Guy_Cloth_Home_D.uasset"
    child = jersey.child_material(data, PIPPEN_HOME, dst, {PIPPEN_DIR + "ScottiePippen_Cloth_D1.uasset": new_d})
    info = jersey.describe_material(child)
    check("child round-trips", upackage.read_package(child).to_bytes() == child)
    check("child is small and has no shader map", info["size"] < 20_000 and info["tail"] == 0
          and not info["static_permutation"], f"{info['size']} bytes")
    check("child's parent is the donor's jersey instance",
          info["parent_class"] == "MaterialInstanceConstant"
          and material.parent_material(child) == PIPPEN_HOME, info["parent"])
    textures = [t for _, t in material.texture_parameters(child)]
    check("child repoints only the mapped texture",
          new_d in textures and PIPPEN_DIR + "ScottiePippen_Cloth_N.uasset" in textures,
          ", ".join(t.rsplit("/", 1)[-1] for t in textures))
    check("child names itself at the new path", "/Game/Characters/Models/Players/900_Test_Guy/"
          "900_Test_Guy_Cloth_Home_Mat" in upackage.read_package(child).name_list())
    check("properties end where the shipped small instance's do",
          info["properties"][:1] == ["Parent"] and "BasePropertyOverrides" not in info["properties"])

    print("\nlabelling")
    mask = np.zeros((40, 60), bool)
    mask[5:30, 5:15] = True
    mask[5:30, 15:25] = True             # touches the first: one region
    mask[5:30, 40:50] = True
    regions = jersey.components(mask, min_pixels=10)
    check("components finds touching and separate regions", len(regions) == 2
          and regions[0][:4] == (5, 5, 25, 30), str([r[:4] for r in regions]))
    check("dilate grows by the radius", int(jersey._dilate(mask, 2)[3, 3]) == 1
          and int(jersey._dilate(mask, 2)[2, 2]) == 0)


def main() -> int:
    sandbox = tempfile.mkdtemp(prefix="nbapg_jersey_")
    os.environ["LOCALAPPDATA"] = sandbox

    from nbapg import gamepath, jersey, material, modmanager, roster, upak, uasset

    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        shutil.rmtree(sandbox, ignore_errors=True)
        return 2
    pak_path = Path(sandbox) / "jersey_test_mod.pak"

    class SandboxManager(modmanager.ModManager):
        @property
        def mod_pak_path(self) -> Path:          # never the game folder
            return pak_path

    paks_before = sorted(p.name for p in gamepath.paks_dir(root).iterdir())
    mm = SandboxManager(root)
    print(f"PG1 root: {mm.game_root}\nsandbox:  {sandbox}")
    try:
        library_checks(mm.archive)
        pippen_before = mm.read_effective(PIPPEN)

        print("\nown jersey, child route")
        rec = mm.add_player(PIPPEN, "Test", "Jordan", team="ChicagoBulls", index=389, apply=False)
        asset = rec.asset
        art = mm.own_jersey_art(asset, number="23", name="JORDAN")
        check("art for both sides", set(art) == {"home", "away"})
        away, notes = art["away"]
        pip_away = mm.load_image(PIPPEN_DIR + "ScottiePippen_Cloth_D2.uasset")
        import numpy as np
        a = np.asarray(away.images()["D"].convert("RGB"), dtype=int)
        b = np.asarray(pip_away.convert("RGB").resize(away.images()["D"].size), dtype=int)
        changed = (np.abs(a - b).sum(-1) > 60)
        check("only the lettering changes", 0.003 < changed.mean() < 0.05,
              f"{changed.mean():.4f} of the sheet")
        check("the shorts are untouched", not changed[520:].any())
        check("2 of 23 borrowed, not drawn", not any("rendered from a font" in n for n in notes),
              "; ".join(notes))
        summary = mm.give_own_jersey(asset, number="23", name="JORDAN", art=art, apply=True)
        check("two child materials", len(summary["materials"]) == 2
              and all(m.endswith("_Mat.uasset") for m in summary["materials"].values()),
              str(summary["materials"]))
        check("six textures repainted", len(summary["textures"]) == 6)
        companions = mm.added_companions(asset)
        check("materials and textures are the player's companions",
              all(m in companions for m in summary["materials"].values())
              and all(t in companions for t in summary["textures"]))
        worn = mm._cloth_materials(asset)
        check("player wears the new materials", worn == summary["materials"], str(worn))
        for side, parent in (("home", PIPPEN_HOME), ("away", PIPPEN_AWAY)):
            data = mm.read_effective(summary["materials"][side])
            info = jersey.describe_material(data)
            check(f"{side} material is a small child of Pippen's",
                  material.parent_material(data) == parent and info["tail"] == 0
                  and not info["static_permutation"], f"{info['size']} bytes")
        check("Pippen untouched", mm.read_effective(PIPPEN) == pippen_before
              and PIPPEN_HOME not in mm.modded_assets())
        check("blueprint baseline carries the new jersey too",
              mm._cloth_materials(asset) == summary["materials"]
              and not mm.mod_record(asset).edits)
        ok, message = mm.verify_mod_pak()
        check("verify_mod_pak", ok, message)
        _, entries = upak.read_index(str(pak_path))
        check("pak holds the jersey", all(a in entries for a in companions))
        with upak.PakArchive([str(pak_path)]) as written:
            tex = summary["textures"][0]
            check("repainted texture re-reads", uasset.parse_texture(written.read(tex)) is not None)
        check("giving a second jersey is refused", _raises(
            lambda: mm.give_own_jersey(asset, number="45"), modmanager.ModManagerError))

        print("\nown jersey, commentator route")
        rec2 = mm.add_player(PIPPEN, "Test", "Other", team="ChicagoBulls", index=390, apply=False)
        s2 = mm.give_own_jersey(rec2.asset, number="23", name="JORDAN", route="commentator",
                                single_side="away", apply=True)
        check("both slots on the commentator's material",
              set(s2["materials"].values()) == {jersey.COMMENTATOR_MATERIAL})
        check("commentator textures repainted, nothing new created",
              len(s2["textures"]) == 3 and not any(
                  mm.mod_record(a).kind == modmanager.MATERIAL for a in mm.added_companions(rec2.asset)))
        ok, message = mm.verify_mod_pak()
        check("verify_mod_pak", ok, message)

        print("\nundo")
        check("commentator jersey can be taken off", mm.remove_own_jersey(rec2.asset, apply=False))
        check("commentator textures back to shipped",
              not any(t in mm.modded_assets() for t in s2["textures"]))
        check("player back in the borrowed kit",
              mm._cloth_materials(rec2.asset) == s2["worn_before"])

        print("\nown jersey over cloned art")
        rec3 = mm.add_player(PIPPEN, "Test", "Third", team="ChicagoBulls", index=391,
                             own_art=True, apply=False)
        cloned = mm._cloth_materials(rec3.asset)
        check("own_art put him in cloned jerseys", all(m not in mm.archive for m in cloned.values()))
        s3 = mm.give_own_jersey(rec3.asset, number="8", apply=False)
        parents = {side: material.parent_material(mm.read_effective(m))
                   for side, m in s3["materials"].items()}
        check("own jersey starts from the donor's shipped kit, not the clone",
              parents == {"home": PIPPEN_HOME, "away": PIPPEN_AWAY}, str(parents))
        check("a digit nobody wears is drawn, and said so",
              any("rendered from a font" in n for n in s3["notes"]), "; ".join(s3["notes"]))

        print("\nremoval")
        mm.restore(asset, apply=True)
        check("removing the player removes his jersey",
              not any(m in mm.modded_assets() for m in summary["materials"].values())
              and not any(t in mm.modded_assets() for t in summary["textures"]))
    finally:
        mm.close()

    print("\ninstall untouched")
    check("no pak added to the game", sorted(p.name for p in gamepath.paks_dir(root).iterdir())
          == paks_before)
    shutil.rmtree(sandbox, ignore_errors=True)
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


def _raises(fn, kind) -> bool:
    try:
        fn()
    except kind:
        return True
    return False


if __name__ == "__main__":
    sys.exit(main())
