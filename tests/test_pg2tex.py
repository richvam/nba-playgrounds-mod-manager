"""PG2 (UE 4.20) texture decoding and replacement, against a real install.

The install is only read and nothing is written. Run:
    python tests/test_pg2tex.py
"""

from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import pg2, pg2tex  # noqa: E402
from nbapg.pg2pkg import Package, PackageError  # noqa: E402

FAILURES: list[str] = []

# Lowest acceptable PSNR (dB) of the largest mip, over the channels the format
# stores: for a texture's own picture put back in it, and for a foreign picture.
# Smaller mips squeeze the same detail into fewer 4x4 blocks, and noisy ones drop
# below 30 dB in any DXT encoder (etcpak does worse than ours), so they only have
# a floor.
SMALL_MIP_FLOOR = 25
CHANNELS = {"PF_B8G8R8A8": 4, "PF_DXT1": 3, "PF_DXT5": 4, "PF_BC4": 1, "PF_BC5": 2,
            "PF_G8": 1, "PF_FloatRGBA": 4}
MINIMUM = {"PF_B8G8R8A8": (99, 99), "PF_G8": (99, 99), "PF_FloatRGBA": (45, 45),
           "PF_DXT1": (34, 28), "PF_DXT5": (34, 28), "PF_BC4": (36, 30), "PF_BC5": (36, 30)}


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def refuses(call) -> bool:
    try:
        call()
    except PackageError:
        return True
    return False


def files_of(archive, path: str) -> tuple[bytes, bytes, bytes]:
    return tuple(archive.read_file(path + ext) if path + ext in archive.files else b""
                 for ext in (".uasset", ".uexp", ".ubulk"))


def psnr(a: Image.Image, b: Image.Image, channels: int) -> float:
    x = np.asarray(a.convert("RGBA")).astype(np.float64)[:, :, :channels]
    y = np.asarray(b.convert("RGBA")).astype(np.float64)[:, :, :channels]
    error = ((x - y) ** 2).mean()
    return 99.0 if error == 0 else 10 * np.log10(255.0 ** 2 / error)


def test_index(archive) -> list:
    print("\nindex")
    started = time.time()
    index = pg2tex.build_index(archive)
    took = time.time() - started
    formats = Counter(e.pixel_format for e in index)
    check("textures are listed", len(index) > 16000 and took < 60,
          f"{len(index)} in {took:.0f}s: {dict(formats)}")
    check("only formats this module writes occur", set(formats) <= set(pg2tex.FORMATS))
    blob = json.loads(json.dumps(pg2tex.index_to_json(index)))
    check("the index survives JSON", pg2tex.index_from_json(blob) == index)
    check("a damaged cache is not used", pg2tex.index_from_json({"version": 1}) is None)
    try:
        pg2tex.build_index(archive, lambda *a: False)
        check("the scan can be cancelled", False)
    except KeyboardInterrupt:
        check("the scan can be cancelled", True)
    wrong = []
    for e in index[::160]:
        tex = pg2tex.parse(Package.from_parts(*files_of(archive, e.path)[:2]))
        if (tex.pixel_format, tex.width, tex.height, tex.slices, tex.old_format) \
                != (e.pixel_format, e.width, e.height, e.slices, e.old_format):
            wrong.append(e.path)
    check("the index agrees with a full parse", not wrong,
          f"{len(index[::160])} textures; {wrong[:3]}")
    return index


def test_decode(archive, index) -> None:
    print("\ndecoding")
    same = total = 0
    for e in [e for e in index if e.slices == 1 and not e.old_format
              and e.pixel_format in ("PF_B8G8R8A8", "PF_DXT1", "PF_DXT5", "PF_G8")][::300]:
        a, x, b = files_of(archive, e.path)
        total += 1
        ours = pg2tex.decode(Package.from_parts(a, x), b)
        same += ours.tobytes() == pg2.decode_texture_420(pg2.read_package_420(a, x, b)).tobytes()
    check("pictures equal those of pg2's reader", same == total > 20, f"{same}/{total}")


def pick(index, fmt: str, count: int, **wanted) -> list:
    rows = [e for e in index if e.pixel_format == fmt and 64 <= max(e.width, e.height) <= 1024
            and all(getattr(e, k) == v for k, v in wanted.items())]
    return rows[::max(len(rows) // count, 1)][:count]


def test_replace(archive, index) -> None:
    print("\nreplacing")
    foreign = pg2tex.decode(*_first(archive, "UI/Textures/Character_Cards/", index))
    where: Counter = Counter()
    for fmt in ("PF_B8G8R8A8", "PF_DXT1", "PF_DXT5", "PF_BC5", "PF_G8", "PF_FloatRGBA"):
        own, other, small, broken = [], [], [], []
        for e in pick(index, fmt, 8, slices=1):
            a, x, b = files_of(archive, e.path)
            pkg = Package.from_parts(a, x)
            tex = pg2tex.parse(pkg)
            for source, scores in ((pg2tex.decode(pkg, b, tex), own), (foreign, other)):
                a2, x2, b2 = pg2tex.replace(a, x, b, source)
                new = Package.from_parts(a2, x2)
                tex2 = pg2tex.parse(new)
                if a2 != a or len(x2) != len(x) or len(b2) != len(b) or tex2 != tex:
                    broken.append(e.path)
                    continue
                if not _only_mips_changed(pkg, new, tex):
                    broken.append(e.path + " (outside the mips)")
                for m in tex.mips[:3]:
                    want = pg2tex.resize(source, m.width, m.height, not tex.srgb)
                    if fmt == "PF_G8":
                        want = want.convert("L")
                    score = psnr(want, pg2tex.decode(new, b2, tex2, m.index), CHANNELS[fmt])
                    (small if m.index else scores).append(score)
                independent = pg2.parse_texture_420(pg2.read_package_420(a2, x2, b2)).mips[0] \
                    if fmt != "PF_FloatRGBA" and not tex.old_format else None
                if independent is not None and independent.payload != pg2tex._payload(
                        new, b2, tex2, tex2.mips[0]):
                    broken.append(e.path + " (pg2 disagrees)")
            for m in tex.mips:
                where["ubulk" if m.separate else "inline"] += 1
        low = MINIMUM[fmt]
        check(f"{fmt[3:]}: layout kept, all else untouched", not broken and bool(own),
              f"{len(own)} textures; {broken[:2]}")
        check(f"{fmt[3:]}: picture quality", min(own) >= low[0] and min(other) >= low[1]
              and min(small, default=99) >= SMALL_MIP_FLOOR,
              f"own picture min {min(own):.1f} / mean {np.mean(own):.1f} dB, "
              f"foreign min {min(other):.1f} / mean {np.mean(other):.1f} dB, "
              f"smaller mips min {min(small, default=99):.1f} dB")
    check("both mip locations were exercised", min(where["ubulk"], where["inline"]) > 20,
          str(dict(where)))


def _first(archive, prefix: str, index):
    e = next(e for e in index if e.path.startswith(prefix) and e.width >= 256)
    a, x, b = files_of(archive, e.path)
    return Package.from_parts(a, x), b


def _only_mips_changed(old: Package, new: Package, tex) -> bool:
    for i in range(len(old.exports)):
        x, y = bytearray(old.payload(i)), bytearray(new.payload(i))
        if i == tex.export:
            for m in tex.mips:
                if not m.separate:
                    x[m.at:m.at + m.size] = y[m.at:m.at + m.size] = bytes(m.size)
        if x != y:
            return False
    return True


def test_special(archive, index) -> None:
    print("\nspecial cases")
    rng = np.random.default_rng(1)

    e = pick(index, "PF_FloatRGBA", 1, slices=1)[0]
    a, x, b = files_of(archive, e.path)
    data = pg2tex.decode_floats(Package.from_parts(a, x), b)
    check("float data written back is bit-exact",
          pg2tex.replace(a, x, b, data.astype(np.float32)) == (a, x, b)
          if len(pg2tex.parse(Package.from_parts(a, x)).mips) == 1 else False,
          f"{e.name} {data.shape}")

    e = next(e for e in index if e.slices == 6 and not e.old_format)
    a, x, b = files_of(archive, e.path)
    faces = [Image.fromarray(rng.integers(0, 255, (8, 8, 3), np.uint8)).resize(
        (e.width, e.height), Image.BICUBIC).convert("RGBA") for _ in range(6)]
    a2, x2, b2 = pg2tex.replace(a, x, b, faces)
    pkg = Package.from_parts(a2, x2)
    scores = [psnr(f, pg2tex.decode(pkg, b2, slice_index=k), 3) for k, f in enumerate(faces)]
    check("a cube map takes six faces", min(scores) > 28, f"{e.name}: min {min(scores):.1f} dB")
    check("a cube map refuses one picture", refuses(lambda: pg2tex.replace(a, x, b, faces[0])))

    # An edit that also moves the package: every mip must still be found.
    path = "Characters/Models/Players/007_Bill_Russell/007_Bill_Russell_NEW_N"
    a, x, b = files_of(archive, path)
    pkg = Package.from_parts(a, x)
    before = pg2tex.decode(pkg, b).tobytes()
    pkg.rename_package("/Game/" + path, "/Game/Characters/Models/Players/Somebody_Else_N")
    a2, x2 = pkg.to_parts()
    moved = Package.from_parts(a2, x2)
    check("a renamed texture still finds its .ubulk mips", len(a2) != len(a)
          and pg2tex.parse(moved).uses_bulk and pg2tex.decode(moved, b).tobytes() == before
          and pg2.decode_texture_420(pg2.read_package_420(a2, x2, b)) is not None
          and pg2tex.parse(moved).name == "Somebody_Else_N")
    check("a missing .ubulk is reported", refuses(
        lambda: pg2tex.replace(a, x, b"", Image.new("RGBA", (4, 4)))))

    # BC4 only occurs in light map packages.
    path = "Maps/GrandCanyon/Maps/GrandCanyon_Environment_BuiltData"
    a, x, b = files_of(archive, path)
    pkg = Package.from_parts(a, x)
    export = next(i for i in pg2tex.texture_exports(pkg)
                  if pg2tex.parse(pkg, i).pixel_format == "PF_BC4"
                  and np.asarray(pg2tex.decode(pkg, b, pg2tex.parse(pkg, i)))[:, :, 0].std() > 10)
    tex = pg2tex.parse(pkg, export)
    source = pg2tex.decode(pkg, b, tex)
    a2, x2, b2 = pg2tex.replace(a, x, b, source, export)
    new = Package.from_parts(a2, x2)
    score = psnr(source, pg2tex.decode(new, b2, pg2tex.parse(new, export)), 1)
    check("BC4: picture quality", score >= MINIMUM["PF_BC4"][0], f"{score:.1f} dB")
    check("other textures of the package are untouched", all(
        new.payload(i) == pkg.payload(i) for i in range(len(pkg.exports)) if i != export))

    big = next(e for e in index if e.width == e.height == 4096 and e.pixel_format == "PF_DXT5")
    a, x, b = files_of(archive, big.path)
    started = time.time()
    pg2tex.replace(a, x, b, faces[0])
    took = time.time() - started
    check("a 4096x4096 DXT5 texture is replaced in reasonable time", took < 30, f"{took:.1f}s")

    img = np.zeros((64, 64, 4), np.uint8)
    img[:, :32] = (200, 100, 50, 255)
    img[:, 32:] = (10, 20, 30, 0)
    small = np.asarray(pg2tex.resize(Image.fromarray(img, "RGBA"), 16, 16)).astype(int)
    edge = small[:, 7]
    check("resizing keeps edges clean and colour under zero alpha",
          abs(edge[:, :3] - (200, 100, 50)).max() <= 3
          and abs(small[:, 14, :3] - (10, 20, 30)).max() <= 3)


def main() -> int:
    root = pg2.resolve_pg2_root()
    if root is None:
        print("NBA Playgrounds 2 not found; cannot run verification.")
        return 2
    started = time.time()
    with pg2.PG2Archive(root) as archive:
        index = test_index(archive)
        test_decode(archive, index)
        test_replace(archive, index)
        test_special(archive, index)
    print(f"\n{time.time() - started:.0f}s; "
          + (f"{len(FAILURES)} FAILED: {FAILURES}" if FAILURES else "all checks passed"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
