"""PG2 import, verified against real NBA Playgrounds and NBA Playgrounds 2 installs.

The PG2 install is only ever read. The PG1 override pak is redirected to a
temporary folder, so neither game folder is written. Run:
    python tests/test_pg2.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

FAILURES: list[str] = []

BILL_RUSSELL = "Characters/Models/Players/007_Bill_Russell/"
NEW_PLAYER = "521_Michael_Jordan"


def upackage_names(data: bytes) -> list[str]:
    from nbapg import upackage
    return [n.text for n in upackage.read_package(data).names]


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    sandbox = tempfile.mkdtemp(prefix="nbapg_pg2_")
    os.environ["LOCALAPPDATA"] = sandbox

    from nbapg import gamepath, modmanager, pg2, pg2port, roster, upackage, upak

    pg2_root = pg2.resolve_pg2_root()
    pg1_root = gamepath.resolve_game_root()
    if pg2_root is None or pg1_root is None:
        print("NBA Playgrounds and/or NBA Playgrounds 2 not found; cannot run verification.")
        shutil.rmtree(sandbox, ignore_errors=True)
        return 2

    pak_path = Path(sandbox) / "pg2_test_mod.pak"

    class SandboxManager(modmanager.ModManager):
        @property
        def mod_pak_path(self) -> Path:          # never the game folder
            return pak_path

    pg2_files_before = {p: (p.stat().st_size, p.stat().st_mtime)
                        for p in pg2.pg2_paks_dir(pg2_root).iterdir()}
    pg1_paks_before = sorted(p.name for p in gamepath.paks_dir(pg1_root).iterdir())

    archive = pg2.PG2Archive(pg2_root)
    mm = SandboxManager(pg1_root)
    print(f"PG2 root: {pg2_root}\nPG1 root: {mm.game_root}\nsandbox:  {sandbox}")
    try:
        print("\npaks")
        check("PG2 paks are v4 and v5", {e.version for p in archive.pak_paths
                                         for e in list(upak.read_index(p)[1].values())[:1]}
              >= {4, 5})
        check("PG2 index lists content", len(archive.files) > 50000, f"{len(archive.files)} files")
        check("patch pak wins over base pak",
              archive.files[BILL_RUSSELL + "007_Bill_Russell_NEW_N.uexp"][0].endswith("_P.pak"))

        print("\n4.20 package")
        pkg = archive.package(BILL_RUSSELL + "007_Bill_Russell_NEW_N")
        check("summary and tables parse", pkg.exports and pkg.class_of(pkg.exports[0]) == "Texture2D",
              f"{len(pkg.names)} names, {len(pkg.imports)} imports")
        check("export lies in the joined .uexp", pkg.exports[0].serial_offset >= pkg.header_size)
        check(".ubulk joined", len(pkg.bulk) > 1_000_000, f"{len(pkg.bulk)} bytes")

        print("\ntexture")
        tex = pg2.parse_texture_420(pkg)
        check("full mip chain incl. .ubulk mips", tex.mips[0].width == 1024 and len(tex.mips) == 11,
              f"{tex.pixel_format} {[m.width for m in tex.mips]}")
        img = pg2.decode_texture_420(pkg)
        check("decodes to a 1024 image", img.size == (1024, 1024))
        import numpy as np
        red = float(np.asarray(img.convert("RGB"))[..., 0].mean())
        check("normal map decodes around mid-grey", 100 < red < 155, f"{red:.1f}")

        print("\nproperties")
        russell = next(p for p in archive.players() if p.folder == "007_Bill_Russell")
        details = pg2.player_details(archive, russell)
        check("name read from Parameters", details.get("CharacterName") == "Bill Russell")
        check("card ratings read", details.get("BLK") == 75, str(details.get("BLK")))
        edits = pg2.pg1_stat_edits(details)
        check("ratings mapped to PG1 scale", edits.get("BLK") == 8 and edits.get("BlockStat") == 75)
        params = pg2.resolved_material_parameters(archive, russell.head_material)
        check("skin colour parameter found", isinstance(params.get("0-Color1"), tuple))

        print("\nplayers")
        players = mm.pg2_players(archive)
        new = [p for p in players if not p.in_pg1]
        check("players listed", len(players) > 350, str(len(players)))
        check("Bill Russell is marked as already in PG1", russell.in_pg1 or
              next(p for p in players if p.folder == "007_Bill_Russell").in_pg1)
        jordan = next((p for p in players if p.folder == NEW_PLAYER), None)
        check("Michael Jordan is new to PG1, head found",
              jordan is not None and not jordan.in_pg1 and bool(jordan.head_mesh),
              f"{len(new)} new")

        print("\nhead mesh")
        target = next(p for p in new if p.head_mesh and "albedo" in p.textures)
        head = pg2.read_skeletal_lod0(archive.package(target.head_mesh))
        check("LOD0 decodes", head.indices.max() < len(head.positions)
              and 0 <= head.uvs.min() and head.uvs.max() <= 1.01,
              f"{target.name}: {len(head.positions)} verts, {len(head.indices)} tris")

        print("\nPG2 skin weights and sections")
        jordan_pg2 = next(p for p in archive.players() if p.folder == NEW_PLAYER)
        jm = pg2.read_skeletal_lod0(archive.package(jordan_pg2.head_mesh))
        check("full LOD parse (skinning decoded)", jm.weights is not None and jm.sections,
              f"{len(jm.sections)} sections, {len(jm.bone_names)} bones")
        check("weights sum to 255", bool((jm.weights.astype(int).sum(1) == 255).all()))
        check("bone indices inside the skeleton", int(jm.bones.max()) < len(jm.bone_names))
        check("sections cover every triangle",
              sum(s.num_triangles for s in jm.sections) == len(jm.indices))
        tri_area = np.linalg.norm(np.cross(
            jm.positions[jm.indices[:, 1]] - jm.positions[jm.indices[:, 0]],
            jm.positions[jm.indices[:, 2]] - jm.positions[jm.indices[:, 0]]), axis=1)
        uv = jm.uvs[jm.indices]
        e1, e2 = uv[:, 1] - uv[:, 0], uv[:, 2] - uv[:, 0]
        uv_area = np.abs(e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0])
        check("triangles are sane (no degenerate 3D or UV triangles)",
              (tri_area > 1e-6).mean() > 0.999 and (uv_area > 0).mean() > 0.99,
              f"{(tri_area <= 1e-6).sum()} flat, {(uv_area == 0).sum()} UV-flat")
        dot = float(np.median((pg2port.vertex_normals(jm.positions, jm.indices)
                               * jm.normals).sum(1)))
        check("decoded normals agree with the geometry", dot > 0.95, f"median dot {dot:.3f}")

        print("\nPG1 skeletal mesh round trip")
        from nbapg import appearance, mesh as meshmod, skelmesh
        heads = [h.asset for h in appearance.heads(mm.archive.names())]
        same = 0
        for h in heads:
            pkg1, i1, sk = skelmesh.read_package_mesh(mm.read_original(h))
            same += sk.to_bytes() == pkg1.export_blobs[i1]
        check("every shipped head re-serialises byte for byte", same == len(heads),
              f"{same}/{len(heads)}")

        biyombo = next(h for h in heads if "160_Bismack_Biyomb" in h)
        own = "NBAPlaygrounds/Content/Characters/Models/Players/900_Test/900_Test_Head.uasset"
        transplant_checks(mm, archive, jordan_pg2, jm, biyombo, own)

        print("\nhead mesh port, morph fallback")
        data, morph = mm.port_pg2_head_mesh(archive, jordan_pg2, biyombo, dst_asset=own,
                                            method="morph")
        before = meshmod.parse_mesh(mm.read_original(biyombo), biyombo)
        after = meshmod.parse_mesh(data, own)
        check("ported head parses back", after.kind == meshmod.SKELETAL_MESH)
        check("same vertex and triangle counts as the donor",
              after.vertex_count == before.vertex_count
              and after.triangle_count == before.triangle_count,
              f"{after.vertex_count} verts, {after.triangle_count} tris")
        _, i2, sk2 = skelmesh.read_package_mesh(data)
        lod2 = sk2.lods[0]
        local = skelmesh.decode_lod(lod2)["local"]
        inside = all(int(local[s.base_vertex:s.base_vertex + s.num_vertices].max())
                     < len(s.bone_map) for s in lod2.sections)
        check("bone indices inside each section's bone map", inside)
        check("skin weights, UVs and indices untouched",
              np.array_equal(after.lod.indices, before.lod.indices)
              and np.array_equal(after.lod.bone_indices, before.lod.bone_indices)
              and np.allclose(after.lod.uvs[0], before.lod.uvs[0]))
        check("neck seam kept exactly", morph.neck_moved == 0.0)
        check("head now follows the PG2 surface", morph.residual < 0.05 and morph.moved > 0.2,
              f"moved {morph.moved:.2f} cm, residual {morph.residual:.4f} cm")
        check("eyes and teeth moved onto PG2's", morph.matched_shells >= 2,
              str(morph.matched_shells))
        lo = np.array(sk2.bounds[:3]) - np.array(sk2.bounds[3:6])
        hi = np.array(sk2.bounds[:3]) + np.array(sk2.bounds[3:6])
        check("bounds cover the new shape", bool((after.lod.positions >= lo - 1e-3).all()
                                                 and (after.lod.positions <= hi + 1e-3).all()))
        renamed = upackage_names(data)
        check("package renamed, donor material still imported",
              any(n.endswith("900_Test_Head") for n in renamed)
              and not any(n.endswith("160_Bismack_Biyomb_Head") for n in renamed)
              and any(n.endswith("160_Bismack_Biyombo_Mat") for n in renamed))

        print("\nfull PG2 topology into a PG1 package (experimental API)")
        skin = [s for s in jm.sections if s.num_triangles == max(x.num_triangles for x in jm.sections)][0]
        eyes = [s for s in jm.sections if s is not skin][0]
        _, _, donor_sk = skelmesh.read_package_mesh(mm.read_original(biyombo))

        def new_section(sec, material):
            lo_v, hi_v = sec.base_vertex, sec.base_vertex + sec.num_vertices
            t = jm.indices[sec.first_triangle:sec.first_triangle + sec.num_triangles].astype(np.int64) - lo_v
            return skelmesh.NewSection(material, t, jm.positions[lo_v:hi_v], jm.normals[lo_v:hi_v],
                                       jm.tangents[lo_v:hi_v], jm.tangent_sign[lo_v:hi_v],
                                       jm.uvs[lo_v:hi_v], jm.bones[lo_v:hi_v], jm.weights[lo_v:hi_v])

        order = [eyes if s.material_index == 0 else skin for s in donor_sk.lods[0].sections]
        full = skelmesh.replace_lod0(donor_sk, [new_section(s, d.material_index) for s, d in
                                                zip(order, donor_sk.lods[0].sections)])
        pkg_full = upackage.read_package(mm.read_original(biyombo))
        pkg_full.set_export_blob(i2, full.to_bytes())
        full_data = pkg_full.to_bytes()
        reparsed = meshmod.parse_mesh(full_data, biyombo)
        want_tris = sum(s.num_triangles for s in order)
        check("PG2 topology writes and parses back",
              reparsed.triangle_count == want_tris
              and reparsed.vertex_count == sum(s.num_vertices for s in order),
              f"{reparsed.vertex_count} verts, {reparsed.triangle_count} tris")
        names_pg1 = [b.name for b in reparsed.bones]
        used = {jm.bone_names[b] for b in np.unique(jm.bones[jm.weights > 0])}
        check("PG2 bones exist in PG1's skeleton by name", used <= set(names_pg1), str(sorted(used)))
        check("PG2 topology re-serialises", skelmesh.read_package_mesh(full_data)[2].to_bytes()
              == upackage.read_package(full_data).export_blobs[i2])

        print("\nface map")
        ported, _ = mm.port_pg2_face(archive, jordan_pg2, biyombo, positions=morph.positions)
        corr_cov = ported.coverage
        check("face map covers the head's skin islands", corr_cov > 0.10, f"{corr_cov:.3f} of sheet")
        targets = mm.head_skin_textures(biyombo)
        lod_b = before.lod
        skin_b = pg2port.main_surface(morph.positions, lod_b.indices)
        corr = pg2port.correspond(morph.positions, lod_b.uvs[0], skin_b, jm, 512, align=False)
        _, inside_px = pg2port._raster(lod_b.uvs[0][skin_b] * 512,
                                       np.zeros((len(skin_b), 3, 1), np.float32), 512, 512)
        frac = corr.covered[inside_px].mean()
        check("every skin texel finds the PG2 surface (reshaped head)", frac > 0.99, f"{frac:.4f}")

        print("\nimport into a temp pak")
        record = mm.import_pg2_player(archive, target, index=388)
        asset = record.asset
        info = record.added.get("pg2", {})
        check("player added", record.is_added_player and asset.endswith(".uasset"), asset)
        entry = next((p for p in mm.players() if p.asset == asset), None)
        expected = pg2.player_details(archive, target).get("CharacterName") or target.name
        check("name comes from PG2's Parameters", entry is not None and entry.name == expected,
              entry.name if entry else "")
        face = info.get("face_textures", [])
        check("three face textures ported", len(face) == 3, ", ".join(f.rsplit("/", 1)[-1] for f in face))
        from nbapg import jersey
        donor_head = info.get("head", "")
        donor_tex = mm.head_skin_textures(donor_head)
        donor_mat = donor_tex.get("material", "")
        check("no donor texture overridden (own face is the default)",
              info.get("face_route") == "own"
              and not any(donor_tex.get(r) in mm.modded_assets() for r in ("D", "N", "Mars"))
              and not any(f in mm.archive for f in face), str(info.get("face_route")))
        own_mat = info.get("own_face", "")
        materials = [a for a in mm.modded_assets()
                     if mm.mod_record(a).kind == modmanager.MATERIAL]
        check("the only material is his own head material", materials == [own_mat]
              and own_mat in mm.added_companions(asset), str(materials))
        desc = jersey.describe_material(mm.read_effective(own_mat)) if own_mat else {}
        check("head material parses back as a child of the donor's shipped material",
              desc.get("parent") == appearance.soft_path(donor_mat).split(".", 1)[0]
              and desc.get("parent_class") == "MaterialInstanceConstant"
              and donor_mat in mm.archive, str(desc.get("parent")))
        check("head material has no shader map or static permutation",
              desc.get("tail") == 0 and not desc.get("static_permutation")
              and desc.get("size", 1 << 30) < 64 * 1024, f"{desc.get('size')} bytes")
        check("head material names exactly his own textures",
              sorted(desc.get("textures", [])) == sorted(
                  appearance.soft_path(f).split(".", 1)[0] for f in face))
        stored = roster.parse_player(mm.read_effective(asset), asset)
        check("body skin wears his own head material",
              stored.get(roster.SKIN_MATERIAL) == appearance.soft_path(own_mat))
        own_head = info.get("own_head", "")
        head_mats = [s.asset for s in meshmod.parse_mesh(mm.read_effective(own_head),
                                                         own_head).materials]
        check("his head's skin slot is his own material, eyes still the donor's",
              appearance.soft_path(own_mat).split(".", 1)[0] in head_mats
              and appearance.soft_path(donor_mat).split(".", 1)[0] not in head_mats
              and any("eye" in m.lower() for m in head_mats), str(head_mats))
        check("default head port is the transplant", info.get("head_method") == "transplant",
              str(info.get("head_method")))
        check("player wears his own reshaped head", bool(own_head) and stored.get(
            roster.HEAD_MESH).endswith(own_head.rsplit("/", 1)[-1].removesuffix(".uasset")),
            own_head.rsplit("/", 1)[-1])
        check("own head is a mesh companion of the player",
              own_head in mm.added_companions(asset)
              and mm.mod_record(own_head).kind == modmanager.MESH)
        team = pg2.player_details(archive, target).get("Team", "").removesuffix("_C")
        check("team set from PG2", team not in mm.teams() or entry.team == team, entry.team)
        if info.get("kit_from"):
            look = mm.player_appearance(asset)
            src = next(p for p in mm.players() if p.name == info["kit_from"])
            src_look = mm.player_appearance(src.asset)
            check("kit borrowed from a team-mate", look["cloth"] == src_look["cloth"]
                  and src.team == entry.team, info["kit_from"])
        check("stats ported without errors", not info.get("notes"), str(info.get("notes")))
        check("card rating copied", stored.get("BLK") == pg2.pg1_stat_edits(
            pg2.player_details(archive, target)).get("BLK", stored.get("BLK")))
        ok, message = mm.verify_mod_pak()
        check("verify_mod_pak", ok, message)
        check("pak written only to the temp path", pak_path.is_file())
        _, entries = upak.read_index(str(pak_path))
        check("pak holds blueprint, roster list and textures",
              asset in entries and all(f in entries for f in face), f"{len(entries)} entries")
        check("pak holds the own head mesh", own_head in entries)
        check("pak holds his own head material", own_mat in entries)
        with upak.PakArchive([str(pak_path)]) as written:
            for f in face:
                img = written.read(f)
                from nbapg import uasset
                ok_tex = uasset.parse_texture(img) is not None
                check(f"re-reads {f.rsplit('/', 1)[-1]}", ok_tex)
        print("\nown jersey for the import")
        before_kit = mm._cloth_materials(asset)
        summary = mm.give_own_jersey(asset, number="23")
        check("jersey lettered with his surname",
              summary["name"] == record.added.get("last_name", "").upper(), summary["name"])
        check("jersey worn over the borrowed kit's materials",
              summary["worn_before"] == before_kit
              and all(m in mm.added_companions(asset) for m in summary["materials"].values()))
        from nbapg import jersey
        check("own jersey materials carry no shader map", all(
            jersey.describe_material(mm.read_effective(m))["tail"] == 0
            for m in summary["materials"].values()))
        ok, message = mm.verify_mod_pak()
        check("verify_mod_pak with the jersey", ok, message)
        print("\nrepaint fallback, then moved onto his own material")
        legacy = mm.import_pg2_player(archive, jordan_pg2, head_asset=biyombo, index=389,
                                      face_route="repaint")
        linfo = legacy.added["pg2"]
        check("repaint fallback paints the donor's shipped textures",
              linfo.get("face_route") == "repaint" and all(
                  f in mm.archive and f in mm.modded_assets() for f in linfo["face_textures"]))
        painted = {f: mm.load_image(f).tobytes() for f in linfo["face_textures"]}
        moved = mm.move_face_to_own_material(legacy.asset)
        check("donor's textures restored to the shipped ones",
              not any(f in mm.modded_assets() for f in moved["restored"])
              and len(moved["restored"]) == 3)
        role_of = {v: k for k, v in mm.head_skin_textures(biyombo).items()}
        same = all(mm.load_image(moved["textures"][role_of[f]]).tobytes() == pixels
                   for f, pixels in painted.items())
        check("the repainted art moved over byte for byte", same)
        lstored = roster.parse_player(mm.read_effective(legacy.asset), legacy.asset)
        check("moved player's body and head wear his own material",
              lstored.get(roster.SKIN_MATERIAL) == appearance.soft_path(moved["material"])
              and jersey.describe_material(mm.read_effective(moved["material"]))["tail"] == 0)
        ok, message = mm.verify_mod_pak()
        check("verify_mod_pak after the move", ok, message)
        mm.restore(legacy.asset)
        print("\nPG2 Import tab")
        ui_check(mm, pg2_root, check)
    finally:
        mm.close()
        archive.close()

    print("\ninstalls untouched")
    after = {p: (p.stat().st_size, p.stat().st_mtime) for p in pg2.pg2_paks_dir(pg2_root).iterdir()}
    check("PG2 paks unchanged", after == pg2_files_before)
    check("no pak added to PG1", sorted(p.name for p in gamepath.paks_dir(pg1_root).iterdir())
          == pg1_paks_before)

    shutil.rmtree(sandbox, ignore_errors=True)
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


def transplant_checks(mm, archive, jordan_pg2, jm, biyombo, own) -> None:
    """The default head port: PG2's geometry in the donor's UV islands and neck ring."""
    import numpy as np
    from nbapg import mesh as meshmod, pg2port, skelmesh

    print("\nhead mesh port, transplant (PG2 geometry)")
    data, port = mm.port_pg2_head_mesh(archive, jordan_pg2, biyombo, dst_asset=own)
    check("returns a transplant", isinstance(port, pg2port.TransplantResult))
    after = meshmod.parse_mesh(data, own)
    want_v = sum(len(s.positions) for s in port.sections)
    want_t = sum(len(s.indices) for s in port.sections)
    check("transplanted head parses back", after.kind == meshmod.SKELETAL_MESH
          and after.vertex_count == want_v and after.triangle_count == want_t,
          f"{after.vertex_count} verts, {after.triangle_count} tris")
    donor_pkg, _, donor_sk = skelmesh.read_package_mesh(mm.read_original(biyombo))
    pkg2, i2, sk2 = skelmesh.read_package_mesh(data)
    check("re-serialises byte for byte", sk2.to_bytes() == pkg2.export_blobs[i2])
    check("material slots are the donor's", sk2.materials_raw == donor_sk.materials_raw)
    lod2 = sk2.lods[0]
    new = skelmesh.decode_lod(lod2)
    inside = all(int(new["local"][s.base_vertex:s.base_vertex + s.num_vertices].max())
                 < len(s.bone_map) for s in lod2.sections)
    check("bone indices inside each section's bone map", inside)
    check("bones are skeleton bones, weights sum to 255",
          int(new["bones"].max()) < len(sk2.bone_names)
          and bool((new["weights"].sum(1) == 255).all()))

    # geometry against PG2
    t2 = jm.indices.astype(np.int64)
    pg2_skin = pg2port.Surface(jm.positions, pg2port.main_surface(jm.positions, t2))
    _, _, d_new = pg2_skin.closest(port.skin_positions)
    check("new skin lies on the PG2 head", d_new.mean() < 0.05 and np.percentile(d_new, 95) < 0.05,
          f"mean {d_new.mean():.3f} cm, p95 {np.percentile(d_new, 95):.3f} cm")
    pts = jm.positions[np.unique(pg2port.main_surface(jm.positions, t2))]
    pts = pts[pts[:, 2] > 160]                 # above the neck blend
    _, _, d_back = pg2port.Surface(port.skin_positions, port.skin_tris).closest(pts)
    check("PG2 head (above the neck) covered by the new skin",
          d_back.mean() < 0.1 and np.percentile(d_back, 95) < 0.1,
          f"mean {d_back.mean():.3f} cm, p95 {np.percentile(d_back, 95):.3f} cm")
    # landmarks: eyeballs and teeth/tongue sit where PG2's do
    pg2_centres = []
    for sh in pg2port.shells(jm.positions, t2):
        if len(sh) < 1000:
            p = jm.positions[np.unique(t2[sh])]
            pg2_centres.append((p.min(0) + p.max(0)) / 2)
    worst = 0.0
    for s in port.sections:
        tris = np.asarray(s.indices)
        shell_tris = [sh for sh in pg2port.shells(s.positions, tris) if len(sh) < 1000]
        for sh in shell_tris:
            p = s.positions[np.unique(tris[sh])]
            c = (p.min(0) + p.max(0)) / 2
            worst = max(worst, min(float(np.linalg.norm(c - q)) for q in pg2_centres))
    check("eyes, teeth and tongue placed in PG2's sockets and mouth",
          port.matched_shells == 5 and worst < 0.05,
          f"{port.matched_shells} shells, worst centre {worst:.3f} cm")

    # UVs inside the donor's head islands, few folds
    donor = skelmesh.decode_lod(donor_sk.lods[0])
    flat = np.concatenate([donor["uvs"], np.zeros((len(donor["uvs"]), 1), np.float32)], 1)
    _, _, uv_d = pg2port.Surface(flat, port.donor_skin_tris).closest(
        np.concatenate([port.skin_uvs, np.zeros((len(port.skin_uvs), 1), np.float32)], 1))
    check("every skin UV lies inside the donor's head UV islands", float(uv_d.max()) < 2e-4,
          f"max {uv_d.max():.2e}")
    check("UV folds rare", port.uv_flipped < 0.05, f"{port.uv_flipped:.3f} of triangles")

    # neck ring: every donor ring vertex reproduced exactly
    wid, wpos = pg2port.weld(donor["positions"])
    ring = pg2port.neck_loop(wid[port.donor_skin_tris], wpos)
    skin_sec = lod2.sections[port.skin_section]
    lo, hi = skin_sec.base_vertex, skin_sec.base_vertex + skin_sec.num_vertices
    new_pos = new["positions"][lo:hi]
    exact = 0
    for w in ring:
        dv = np.where(wid == w)[0]
        hits = np.where((new_pos == wpos[w]).all(1))[0] + lo
        def influences(lod, i):
            return sorted((int(b), int(x)) for b, x in zip(lod["bones"][i], lod["weights"][i]) if x)
        ok = any(influences(new, h) == influences(donor, d)
                 and np.abs(new["normals"][h] - donor["normals"][d]).max() < 1e-6
                 for h in hits for d in dv)
        exact += ok
    check("neck ring matches the donor exactly (position, normal, weights)",
          port.ring_exact and exact == len(ring), f"{exact}/{len(ring)} ring vertices")
    lo_r = np.array(sk2.bounds[:3]) - np.array(sk2.bounds[3:6])
    hi_r = np.array(sk2.bounds[:3]) + np.array(sk2.bounds[3:6])
    check("bounds cover the new shape", bool((new["positions"] >= lo_r - 1e-3).all()
                                             and (new["positions"] <= hi_r + 1e-3).all()))
    renamed = upackage_names(data)
    check("package renamed, donor material still imported",
          any(n.endswith("900_Test_Head") for n in renamed)
          and any(n.endswith("160_Bismack_Biyombo_Mat") for n in renamed))

    # the face bake
    ported, targets = mm.port_pg2_face(archive, jordan_pg2, biyombo, transplant=port)
    check("transplant bake writes three maps",
          all(x is not None for x in (ported.diffuse, ported.normal, ported.mars)))
    check("bake covers the head islands", ported.coverage > 0.10, f"{ported.coverage:.3f} of sheet")
    d_old = np.asarray(mm.load_image(targets["D"], modded=False).convert("RGB"), np.float32)
    d_new = np.asarray(ported.diffuse.convert("RGB").resize(
        (d_old.shape[1], d_old.shape[0])), np.float32)
    size = d_old.shape[0]
    _, head_px = pg2port._raster(donor["uvs"][port.donor_skin_tris] * size,
                                 np.zeros((len(port.donor_skin_tris), 3, 1), np.float32),
                                 size, size)
    grown = head_px.copy()
    for _ in range(10):
        grown = grown | np.roll(grown, 1, 0) | np.roll(grown, -1, 0) | np.roll(grown, 1, 1) \
            | np.roll(grown, -1, 1)
    body = ~grown & (d_old.sum(-1) > 30)
    ratio = (d_new[body] + 1) / (d_old[body] + 1)
    spread = float(np.std(np.log(ratio[(d_old[body] > 40).all(1)]), axis=0).max())
    check("outside the head islands the sheet is only re-toned", spread < 0.12,
          f"log-ratio spread {spread:.3f}")


class _Worker:
    """Runs jobs inline so the tab can be driven without a message loop."""

    def submit(self, fn, on_done=None, on_error=None):
        try:
            result = fn()
        except Exception as exc:                    # noqa: BLE001 - reported by the tab
            if on_error:
                on_error(exc, "")
        else:
            if on_done:
                on_done(result)


class _App:
    def __init__(self, manager):
        self.manager = manager
        self.worker = _Worker()
        self.status = ""
        self.errors: list = []

    def set_status(self, text):
        self.status = text

    def report_error(self, exc, detail=""):
        self.errors.append(exc)

    def refresh_mod_state(self):
        pass


def ui_check(mm, pg2_root, check) -> None:
    import tkinter as tk
    try:
        window = tk.Tk()
    except tk.TclError as exc:
        print(f"  (skipped: no desktop session: {exc})")
        return
    window.withdraw()
    from nbapg import pg2
    from ui import pg2 as ui_pg2
    app = _App(mm)
    try:
        pg2.remember_pg2_root(pg2_root)            # sandboxed config
        tab = ui_pg2.PG2Tab(window, app)
        tab.load()
        check("tab loads PG2 players", tab.loaded and len(tab.players) > 350, app.status)
        check("new-to-PG1 filter on by default", all(not p.in_pg1 for p in tab.shown))
        tab.search_var.set("Michael Jordan")
        check("search finds Michael Jordan", len(tab.shown) == 1, str(len(tab.shown)))
        tab.listbox.selection_set(0)
        tab._on_select()
        check("a head is suggested", bool(tab._head_asset()), tab.head_var.get())
        check("head users are named", "worn by" in tab.users_label.cget("text"))
        tab._preview_port()
        check("preview renders", "covers" in app.status, app.status)
        tab.accept_shared.set(True)
        tab.jersey_var.set("23")
        tab._import()
        check("import from the tab succeeds", not app.errors and "Added" in app.status,
              app.status or str(app.errors))
        check("Jordan gets a Bulls kit (Pippen, same era)", "Scottie Pippen" in app.status,
              app.status)
        check("Jordan gets his own head mesh", "own head mesh" in app.status, app.status)
        check("Jordan gets his own face material", "own face material" in app.status, app.status)
        check("Jordan gets his own #23 jersey", "own #23 jersey" in app.status, app.status)
    finally:
        window.destroy()

if __name__ == "__main__":
    sys.exit(main())
