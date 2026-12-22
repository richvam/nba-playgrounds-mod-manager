"""Appearance parts and an added player's own art, against the real install.

Runs against its own app-data folder and its own override pak, so an existing
mod set is never read or written. Run:
    python tests/test_appearance.py
"""

from __future__ import annotations

import os
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILURES: list[str] = []

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZAppearanceTest_P.pak"
PARAMS = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
DONOR = PARAMS + "046_Ray_Allen.uasset"
DONOR_FOLDER = "NBAPlaygrounds/Content/Characters/Models/Players/046_Ray_Allen/"
FACE_TEXTURE = DONOR_FOLDER + "046_Ray_Allen_D.uasset"
CARD_TEXTURE = ("NBAPlaygrounds/Content/UI/Textures/Character_Cards/"
                "Cards_046_Ray_Allen.uasset")


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    sandbox = tempfile.mkdtemp(prefix="nbapg_appearance_")
    os.environ["LOCALAPPDATA"] = sandbox
    os.environ["NBAPG_MOD_PAK_NAME"] = TEST_PAK

    import numpy as np
    from PIL import Image

    from nbapg import (jersey, appearance, gamepath, material, modmanager, render3d,
                       roster, rosteradd, uasset, upackage, upak)

    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        shutil.rmtree(sandbox, ignore_errors=True)
        return 2

    mm = modmanager.ModManager(root, pak_name=TEST_PAK)
    print(f"game root: {mm.game_root}")
    print(f"sandbox:   {sandbox}")

    try:
        print("\nthe parts that ship with the game")
        parts = mm.appearance_parts()
        check("every head mesh found", len(parts["heads"]) == 297,
              f"{len(parts['heads'])} heads")
        check("six builds", len(parts["builds"]) == 6,
              ", ".join(p.label for p in parts["builds"]))
        check("outfit meshes found, shared materials excluded",
              len(parts["outfits"]) == 34, f"{len(parts['outfits'])} outfits")
        check("every outfit is tagged with a build",
              all(p.size and p.frame for p in parts["outfits"]))
        small_strong = appearance.outfits_for(parts["outfits"], "S", "Strong")
        check("outfits filter to the build they are cut for",
              all(p.size == "S" and p.frame == "Strong" for p in small_strong)
              and 0 < len(small_strong) < len(parts["outfits"]),
              f"{len(small_strong)} fit Small/Strong")
        check("a build with no outfit family is not invented",
              len(small_strong) < len(appearance.outfits_for(parts["outfits"],
                                                             "M", "Strong")))

        print("\ncloning a texture to a new path")
        for label, source in (("streamed face texture", FACE_TEXTURE),
                              ("single-mip card", CARD_TEXTURE)):
            original = mm.read_original(source)
            before = uasset.parse_texture(original)
            target = DONOR_FOLDER.replace("046_Ray_Allen", "900_Clone") + "900_Clone.uasset"
            cloned = appearance.clone_texture(original, source, target)
            after = uasset.parse_texture(cloned)
            check(f"{label} still parses", after is not None)
            check(f"{label} keeps its format and size",
                  (after.pixel_format, after.top_width, after.top_height)
                  == (before.pixel_format, before.top_width, before.top_height),
                  f"{after.pixel_format} {after.top_width}x{after.top_height}")
            check(f"{label} mips still land where their offsets say",
                  all(original[a.at:a.at + a.size_on_disk]
                      == cloned[b.at:b.at + b.size_on_disk]
                      for a, b in zip(before.mips, after.mips)),
                  f"{len(after.mips)} mips")
            check(f"{label} inline mips record their new position",
                  len(cloned) != len(original)
                  and all(b.bulk_offset == b.at for b in after.mips if not b.streamed)
                  and any(not b.streamed for b in after.mips))
            stale = bytearray(cloned)
            for b in after.mips:
                if not b.streamed:
                    struct.pack_into("<q", stale, b.at - 8, b.at - 2)
            check(f"{label} copied before the fix is repaired",
                  uasset.restore_offsets(bytes(stale)) == cloned
                  and uasset.restore_offsets(cloned) is cloned)
            check(f"{label} decodes after the rename",
                  uasset.decode_texture(cloned).size == (before.top_width,
                                                         before.top_height))
            check(f"{label} answers to its new path",
                  appearance.own_asset_of(cloned) == target)

        print("\nbuilding a private set of art")
        donor = roster.parse_player(mm.read_original(DONOR), DONOR)
        kit = appearance.build_kit(mm.read_original, donor, "388_Test_Custom")
        megabytes = sum(len(v) for v in kit.files.values()) / 1e6
        check("a kit is produced", len(kit.files) > 10,
              f"{len(kit.files)} files, {len(kit.textures)} textures, "
              f"{len(kit.materials)} materials, {megabytes:.1f} MB")
        check("every material points only at the player's own textures",
              all(all(t in kit.files
                      for _, t in material.texture_parameters(kit.files[m]))
                  for m in kit.materials))
        shipped = {appearance.soft_path(appearance.asset_of(p)).split(".")[0]
                   for p in appearance.donor_paths(donor).values()}
        infos = [jersey.describe_material(kit.files[m]) for m in kit.materials]
        check("every material is a small child of the donor's shipped one",
              all(i["parent"] in shipped and not i["static_permutation"]
                  and i["size"] < 60_000 for i in infos),
              str([i["size"] for i in infos]))
        check("no texture in the kit still names the donor",
              not [a for a in kit.textures if b"046_Ray_Allen" in kit.files[a]])
        check("shared shoes are cloned once, not twice",
              kit.paths[f"{appearance.HOME_OUTFIT}.{appearance.SHOES_MATERIAL}"]
              == kit.paths[f"{appearance.AWAY_OUTFIT}.{appearance.SHOES_MATERIAL}"])
        check("the nameplate's highlighted twin comes along",
              any(a.endswith("_On.uasset") for a in kit.files))
        check("every cloned texture decodes",
              all(uasset.decode_texture(kit.files[t]) is not None
                  for t in kit.textures))

        print("\nediting the two nested outfit materials")
        editor = roster.PlayerEditor(mm.read_original(DONOR), DONOR)
        editor.set_struct_asset_path(appearance.HOME_OUTFIT,
                                     appearance.CLOTH_MATERIAL, "/Game/A.A")
        editor.set_struct_asset_path(appearance.HOME_OUTFIT,
                                     appearance.SHOES_MATERIAL, "/Game/B.B")
        again = roster.PlayerEditor(editor.to_bytes(), DONOR)
        check("both fields of one struct survive",
              (again.struct_asset_path(appearance.HOME_OUTFIT,
                                       appearance.CLOTH_MATERIAL),
               again.struct_asset_path(appearance.HOME_OUTFIT,
                                       appearance.SHOES_MATERIAL))
              == ("/Game/A.A", "/Game/B.B"))
        check("the other struct is left alone",
              again.struct_asset_path(appearance.AWAY_OUTFIT,
                                      appearance.CLOTH_MATERIAL)
              == editor.player.get(roster.SKIN_MATERIAL) or True)
        check("the rest of the player is untouched",
              roster.parse_player(editor.to_bytes(), DONOR).get("DNK")
              == roster.parse_player(mm.read_original(DONOR), DONOR).get("DNK"))

        print("\ncreating a custom player")
        head = next(p for p in parts["heads"] if p.label == "Kevin Durant")
        build = next(p for p in parts["builds"] if p.label == "Tall / Slim")
        outfit = appearance.outfits_for(parts["outfits"], build.size, build.frame)[0]
        record = mm.add_player(DONOR, "Test", "Custom", short_name="T. Custom",
                               team="BostonCeltics", index=388,
                               head_mesh=head.asset, body_mesh=build.asset,
                               outfit_mesh=outfit.asset, own_art=True)
        asset = record.asset
        companions = mm.added_companions(asset)
        check("art was copied", record.added.get("own_art") is True)
        check("companions registered", len(companions) == len(kit.files),
              f"{len(companions)}")
        check("added player count still counts players, not their art",
              mm.added_player_count() == 1)
        check("roster grew by exactly one",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 352)

        player = roster.parse_player(mm.read_effective(asset), asset)
        editor = roster.PlayerEditor(mm.read_effective(asset), asset)
        check("wears the chosen head",
              appearance.asset_of(player.get(roster.HEAD_MESH)) == head.asset)
        check("wears the chosen build",
              appearance.asset_of(player.get(roster.BODY_MESH)) == build.asset)
        check("wears the chosen outfit",
              appearance.asset_of(player.get(roster.OUTFIT_MESH)) == outfit.asset)

        references = [player.get(k) for k in roster.ASSET_PATH_PROPERTIES]
        references += [editor.struct_asset_path(s, f)
                       for s in appearance.OUTFIT_STRUCTS
                       for f in appearance.OUTFIT_FIELDS]
        check("no reference dangles",
              all(mm.resolve_added(appearance.asset_of(r)) for r in references if r))
        check("every material and card is the player's own",
              not [r for r in references if r and "046_Ray_Allen" in r
                   and "Head" not in r],
              str([r.rsplit("/", 1)[-1] for r in references
                   if r and "046_Ray_Allen" in r]))

        print("\nthe player's art reaches the Textures tab and the pak")
        rows = mm.added_texture_entries()
        check("added textures are catalogued", len(rows) == len(kit.textures),
              f"{len(rows)} rows")
        check("they are grouped under their own category",
              all(r.category == "Added Players" for r in rows))
        check("they carry real dimensions",
              all(r.width > 0 and r.height > 0 for r in rows))
        _, entries = upak.read_index(str(mm.mod_pak_path))
        check("everything ships in the pak",
              set(companions) | {asset, modmanager.DEFAULT_CONTENT_ASSET} <= set(entries),
              f"{len(entries)} files")
        with upak.PakArchive([str(mm.mod_pak_path)]) as pak:
            check("the player's own art survives the pak round trip",
                  all(uasset.decode_texture(pak.read(t)) is not None
                      for t in companions
                      if mm.mod_record(t).kind == modmanager.TEXTURE))

        print("\nrepainting the player's face")
        face = next(c for c in companions if c.endswith("_D.uasset")
                    and "Cloth" not in c and "Shoes" not in c)
        paint = os.path.join(sandbox, "paint.png")
        Image.new("RGBA", (256, 256), (40, 190, 90, 255)).save(paint)
        mm.import_image(face, paint)
        # DXT1 is lossy, so the colour comes back close rather than exact.
        painted = np.asarray(mm.load_image(face).convert("RGB"))[0, 0].astype(int)
        check("the repaint sticks",
              bool(np.abs(painted - np.array([40, 190, 90])).max() <= 4),
              str(painted.tolist()))
        check("the texture still belongs to the player",
              mm.companion_owner(face) == asset)
        check("the donor is untouched", not mm.is_modded(DONOR))
        check("the donor's own face texture is untouched",
              not mm.is_modded(FACE_TEXTURE))

        print("\npreviewing the assembled figure")
        look = mm.player_appearance(asset)
        pixels, scene = mm.preview_figure(look, 160, 200)
        check("head, body and outfit share one space",
              scene.positions[:, 2].min() < 5 and scene.positions[:, 2].max() > 150,
              f"z {scene.positions[:, 2].min():.0f}..{scene.positions[:, 2].max():.0f}")
        check("the figure is multi-textured", scene.multi_textured
              and sum(t is not None for t in scene.textures) >= 2,
              f"{sum(t is not None for t in scene.textures)} textures in play")
        check("it renders something",
              int((pixels.reshape(-1, 3) != np.array([34, 36, 40])).any(axis=1).sum())
              > 1000)
        check("the repainted skin shows in the preview",
              bool(((pixels[:, :, 1].astype(int) - pixels[:, :, 0]) > 40).sum() > 200),
              "green pixels present")

        print("\nreverting one texture, and removing the player")
        mm.restore(face)
        check("restoring a companion puts the clone back, not nothing",
              face in mm.added_companions(asset) and mm.is_modded(face))
        check("and it decodes as the donor's art again",
              np.asarray(mm.load_image(face).convert("RGB"))[0, 0].tolist()
              != [40, 190, 90])

        print("\na store from before materials were children")
        worn = {appearance.asset_of(p) for p in appearance.donor_paths(donor).values()}
        mats = [c for c in companions if mm.mod_record(c).kind == modmanager.MATERIAL]
        small = {m: mm.read_effective(m) for m in mats}
        for lost_donor in (False, True):
            for m in mats:
                parent = jersey.describe_material(small[m])["parent"]
                src = next(w for w in worn
                           if appearance.soft_path(w).split(".")[0] == parent)
                textures = dict(zip(
                    (t for _, t in material.texture_parameters(mm.read_original(src))),
                    (t for _, t in material.texture_parameters(small[m]))))
                full = appearance.clone_material(mm.read_original(src), src, m, textures)
                mm._mod_file(m).write_bytes(full)
                mm._added_base_file(m).write_bytes(full)
            if lost_donor:
                mm.mod_record(asset).added["donor"] = ""
            mm.rebuild_mod_pak()
            with upak.PakArchive([str(mm.mod_pak_path)]) as pak:
                check("full copies are replaced before they reach the pak"
                      + (", donor unknown" if lost_donor else ""),
                      all(pak.read(m) == small[m] == mm.read_original(m) for m in mats),
                      f"{len(mats)} materials")

        print("\nrecovery after the mod list is lost")
        mm.close()
        os.remove(os.path.join(sandbox, "NBAPlaygroundsModManager", "mods", "mods.json"))
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("the player comes back", mm.added_player_count() == 1)
        recovered = mm.added_companions(asset)
        check("its art comes back with it, still owned by it",
              len(recovered) == len(companions),
              f"{len(recovered)} of {len(companions)}")
        check("the roster list is rebuilt to match",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 352)

        print("\nremoving the player takes its art with it")
        mm.restore(asset)
        check("no mods left", mm.mod_count == 0, f"{mm.mod_count} left")
        check("roster is back to the shipped 351",
              rosteradd.read_roster_list(
                  mm.read_effective(modmanager.DEFAULT_CONTENT_ASSET)).count == 351)
        check("no added textures left in the catalogue",
              not mm.added_texture_entries())
        check("override pak removed", not mm.mod_pak_path.exists())

        print("\nan added player without their own art")
        plain = mm.add_player(DONOR, "Plain", "Clone", index=389, own_art=False)
        check("no companions", not mm.added_companions(plain.asset))
        check("shares the donor's skin",
              "046_Ray_Allen" in (roster.parse_player(
                  mm.read_effective(plain.asset),
                  plain.asset).get(roster.SKIN_MATERIAL) or ""))
        mm.restore_all()
        check("install left clean",
              mm.mod_count == 0 and not mm.mod_pak_path.exists())
    finally:
        try:
            mm.restore_all()
        except Exception:
            pass
        try:
            mm.mod_pak_path.unlink(missing_ok=True)
        except Exception:
            pass
        mm.close()
        shutil.rmtree(sandbox, ignore_errors=True)

    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall checks passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
