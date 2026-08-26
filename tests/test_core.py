"""Verification against the real game install.

Run: python tests/test_core.py
Requires NBA Playgrounds to be installed (auto-detected).
"""

from __future__ import annotations

import os
import sys
import tempfile

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, uasset, upak

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def psnr(a: Image.Image, b: Image.Image) -> float:
    x = np.asarray(a.convert("RGB"), dtype=np.float64)
    y = np.asarray(b.convert("RGB"), dtype=np.float64)
    mse = ((x - y) ** 2).mean()
    return float("inf") if mse == 0 else 10 * np.log10(255.0 ** 2 / mse)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2
    print(f"game root: {root}\n")

    archive = upak.PakArchive(gamepath.pak_files(root))
    print(f"indexed {len(archive)} files across {len(archive.pak_paths)} paks\n")

    samples = {
        "PF_DXT1": "Characters/Models/Players/102_Kyrie_Irving/102_Kyrie_Irving_Cloth_Purple_D",
        "PF_BC5": "Characters/Models/Players/102_Kyrie_Irving/102_Kyrie_Irving_Cloth_Purple_N",
        "PF_DXT5": "Characters/Models/Players/102_Kyrie_Irving/102_Kyrie_Irving_Cloth_Purple_MARS",
        "PF_B8G8R8A8": "UI/Textures/Character_Cards/Cards_102_Kyrie_Irving",
    }

    print("parse / decode / re-encode round trip")
    originals: dict[str, tuple[str, bytes]] = {}
    for want_fmt, suffix in samples.items():
        matches = [n for n in archive.names() if n.endswith(suffix + ".uasset")]
        if not matches:
            check(f"{want_fmt} sample present", False, suffix)
            continue
        name = matches[0]
        data = archive.read(name)
        tex = uasset.parse_texture(data)

        if tex is None:
            check(f"{want_fmt} parses", False, name)
            continue
        check(f"{want_fmt} parses", tex.pixel_format == want_fmt,
              f"{tex.pixel_format} {tex.width}x{tex.height} mips={len(tex.mips)}")

        img = uasset.decode_texture(data, tex)
        check(f"{want_fmt} decodes to expected size",
              img.size == (tex.mips[0].width, tex.mips[0].height), str(img.size))

        rebuilt = uasset.replace_texture(data, img)
        check(f"{want_fmt} rebuild keeps byte length", len(rebuilt) == len(data),
              f"{len(rebuilt)} vs {len(data)}")

        tex2 = uasset.parse_texture(rebuilt)
        check(f"{want_fmt} rebuilt asset re-parses", tex2 is not None)
        if tex2 is not None:
            quality = psnr(img, uasset.decode_texture(rebuilt, tex2))
            # Re-encoding an already block-compressed image is near lossless;
            # uncompressed BGRA must be bit exact.
            floor = 90.0 if want_fmt == "PF_B8G8R8A8" else 34.0
            check(f"{want_fmt} re-encode quality", quality >= floor, f"PSNR {quality:.1f} dB")

        originals[name] = (want_fmt, data)

    print("\nmip chain integrity")
    for name, (fmt, data) in originals.items():
        tex = uasset.parse_texture(data)
        sizes_ok = all(m.size_on_disk == uasset.expected_size(fmt, m.width, m.height)
                       for m in tex.mips)
        check(f"{fmt} all mip sizes match format", sizes_ok)
        tail_ok = tex.blob_base + sum(m.size_on_disk for m in tex.mips if m.streamed) + 4 == len(data)
        check(f"{fmt} streamed blob ends 4 bytes before EOF", tail_ok)

    print("\nsolid-colour encode accuracy")
    for fmt in ("PF_DXT1", "PF_DXT5", "PF_BC5", "PF_B8G8R8A8"):
        from nbapg import bcenc
        import texture2ddecoder

        flat = Image.new("RGBA", (64, 64), (200, 40, 90, 255))
        payload = bcenc.encode(fmt, flat)
        check(f"{fmt} solid block payload size",
              len(payload) == uasset.expected_size(fmt, 64, 64), f"{len(payload)} bytes")
        if fmt == "PF_DXT1":
            raw = texture2ddecoder.decode_bc1(payload, 64, 64)
            px = np.frombuffer(raw, dtype=np.uint8).reshape(64, 64, 4)
            # BGRA; 5:6:5 quantisation of (200,40,90) is the closest representable
            check("PF_DXT1 solid colour stays flat",
                  len(np.unique(px.reshape(-1, 4), axis=0)) == 1,
                  f"{len(np.unique(px.reshape(-1, 4), axis=0))} distinct colours")

    print("\npak writer round trip")
    payload = {name: data for name, (_, data) in list(originals.items())[:2]}
    if payload:
        with tempfile.TemporaryDirectory() as tmp:
            dst = os.path.join(tmp, "test_P.pak")
            upak.write_pak(dst, payload)
            mount, entries = upak.read_index(dst)
            check("written pak mount point", mount == upak.DEFAULT_MOUNT, mount)
            check("written pak entry count", len(entries) == len(payload), str(len(entries)))
            with upak.PakArchive([dst]) as check_archive:
                same = all(check_archive.read(n) == d for n, d in payload.items())
            check("written pak payloads match input", same)

    print("\npartial read (index scan path)")
    for name, (_, data) in originals.items():
        head = archive.read(name, max_bytes=65536)
        check("partial read is a prefix of the full read", data.startswith(head))
        peek = uasset.peek_texture(head)
        full = uasset.parse_texture(data)
        check("peek matches full parse",
              peek is not None and peek[0] == full.pixel_format
              and peek[1] == full.top_width and peek[2] == full.top_height,
              f"{peek} vs ({full.pixel_format}, {full.top_width}, {full.top_height})")
        break

    archive.close()

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed:")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
