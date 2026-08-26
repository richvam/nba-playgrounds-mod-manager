"""End-to-end mod lifecycle test against the real install.

Creates and then removes only the manager's own override pak; the shipped paks
are never written to. Run: python tests/test_modmanager.py
"""

from __future__ import annotations

import os
import sys
import tempfile

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, uasset, upak

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2

    mm = modmanager.ModManager(root)
    print(f"game root: {mm.game_root}")
    print(f"mod pak:   {mm.mod_pak_path}")

    if mm.mod_count:
        print(f"\nrefusing to run: {mm.mod_count} mod(s) already active.")
        print("Restore all mods first so the test starts from a clean state.")
        return 2
    if mm.mod_pak_path.exists():
        print(f"\nrefusing to run: {mm.mod_pak_path.name} already exists.")
        return 2

    target = next((n for n in mm.archive.names()
                   if n.endswith("Character_Cards/Cards_102_Kyrie_Irving.uasset")), None)
    if target is None:
        print("sample asset not found")
        return 2
    print(f"target:    {target}\n")

    tmp = tempfile.mkdtemp(prefix="nbapg_test_")
    ok_state = True
    try:
        print("baseline")
        check("starts with no mods", mm.mod_count == 0)
        good, msg = mm.verify_mod_pak()
        check("verify reports clean state", good, msg)

        print("\nexport")
        exported = os.path.join(tmp, "original.png")
        mm.export_png(target, exported)
        original_img = Image.open(exported).convert("RGBA")
        info = mm.texture_info(target)
        check("exported PNG exists", os.path.getsize(exported) > 0)
        check("exported size matches texture",
              original_img.size == (info.top_width, info.top_height),
              f"{original_img.size} vs {info.top_width}x{info.top_height}")

        print("\nimport")
        # A recognisable edit: strong red tint over the original.
        arr = np.asarray(original_img).copy()
        arr[:, :, 0] = np.minimum(255, arr[:, :, 0].astype(np.int32) + 120)
        arr[:, :, 1] = arr[:, :, 1] // 3
        edited_img = Image.fromarray(arr, "RGBA")
        edited = os.path.join(tmp, "edited.png")
        edited_img.save(edited)

        record = mm.import_image(target, edited)
        check("mod registered", mm.is_modded(target))
        check("mod count is 1", mm.mod_count == 1, str(mm.mod_count))
        check("record has format", record.pixel_format == info.pixel_format,
              record.pixel_format)
        check("mod pak written", mm.mod_pak_path.is_file(),
              f"{mm.mod_pak_path.stat().st_size} bytes" if mm.mod_pak_path.is_file() else "")
        good, msg = mm.verify_mod_pak()
        check("verify reports installed", good, msg)

        print("\nmod pak contents")
        mount, entries = upak.read_index(str(mm.mod_pak_path))
        check("mount point matches game paks", mount == upak.DEFAULT_MOUNT, mount)
        check("contains exactly the modded asset", list(entries) == [target],
              f"{len(entries)} entry(s)")

        print("\noverride resolution (base + patch + mod, in load order)")
        combined = upak.PakArchive(mm.pak_paths + [str(mm.mod_pak_path)])
        check("mod pak wins over shipped paks",
              combined.source_pak(target) == str(mm.mod_pak_path),
              os.path.basename(combined.source_pak(target)))

        from_pak = combined.read(target)
        tex = uasset.parse_texture(from_pak)
        check("asset in mod pak still parses", tex is not None)
        check("asset size unchanged", len(from_pak) == mm.archive.size_of(target),
              f"{len(from_pak)} vs {mm.archive.size_of(target)}")

        decoded = uasset.decode_texture(from_pak, tex)
        a = np.asarray(decoded.convert("RGB"), dtype=np.int32)
        b = np.asarray(edited_img.convert("RGB"), dtype=np.int32)
        c = np.asarray(original_img.convert("RGB"), dtype=np.int32)
        check("decoded mod matches the imported image",
              np.abs(a - b).mean() < 1.0, f"mean abs diff {np.abs(a - b).mean():.2f}")
        check("decoded mod differs from the original",
              np.abs(a - c).mean() > 10.0, f"mean abs diff {np.abs(a - c).mean():.2f}")
        combined.close()

        print("\nin-app preview reflects the mod")
        preview = mm.load_image(target)
        p = np.asarray(preview.convert("RGB"), dtype=np.int32)
        check("preview matches modded texture", np.abs(p - b).mean() < 1.0,
              f"mean abs diff {np.abs(p - b).mean():.2f}")
        check("original still readable underneath",
              np.abs(np.asarray(mm.load_image(target, modded=False).convert("RGB"),
                                dtype=np.int32) - c).mean() < 1.0)

        print("\nrestore")
        check("restore returns True", mm.restore(target))
        check("mod cleared", not mm.is_modded(target))
        check("mod count back to 0", mm.mod_count == 0, str(mm.mod_count))
        check("mod pak removed", not mm.mod_pak_path.exists())
        restored = np.asarray(mm.load_image(target).convert("RGB"), dtype=np.int32)
        check("texture reads as the original again",
              np.abs(restored - c).mean() < 1.0, f"mean abs diff {np.abs(restored - c).mean():.2f}")
        good, msg = mm.verify_mod_pak()
        check("verify reports clean again", good, msg)

        print("\nrestore_all with several mods")
        targets = [n for n in mm.archive.names()
                   if "/Character_Cards/Cards_" in n and n.endswith(".uasset")][:3]
        mm.import_many([(t, edited) for t in targets])
        check("three mods active", mm.mod_count == 3, str(mm.mod_count))
        _, entries = upak.read_index(str(mm.mod_pak_path))
        check("mod pak holds all three", len(entries) == 3, str(len(entries)))
        check("restore_all clears them", mm.restore_all() == 3)
        check("mod pak gone after restore_all", not mm.mod_pak_path.exists())
        ok_state = mm.mod_count == 0

    finally:
        # Leave the install exactly as we found it, even on failure.
        try:
            if mm.mod_count or mm.mod_pak_path.exists():
                mm.restore_all()
        except Exception as exc:
            print(f"  cleanup warning: {exc}")
        mm.close()
        for f in os.listdir(tmp):
            os.unlink(os.path.join(tmp, f))
        os.rmdir(tmp)

    print()
    check("install left clean", ok_state and not mm.mod_pak_path.exists())
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
