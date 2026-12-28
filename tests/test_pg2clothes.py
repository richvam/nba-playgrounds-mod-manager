"""Clothes of the user's own in PG2's closet: made, packed, read back, drawn.

    python tests/test_pg2clothes.py [folder for the contact sheet]

Reads the installed game only. Nothing is written outside a temp folder and the
folder given.
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import replace
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_clothes_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from nbapg import (lookview, pg2, pg2closet, pg2clothes, pg2gameplay, pg2look,  # noqa: E402
                   pg2pkg, pg2roster, pg2save, upak)

FAILURES: list[str] = []
RED, BLACK, WHITE = (190, 14, 32, 255), (16, 16, 18, 255), (245, 245, 245, 255)
PLAYER = "Characters/Blueprints/Parameters/104_LeBron_James"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def words(text: str, colour, edge=None) -> Image.Image:
    """Lettering on nothing, cut to its own size."""
    try:
        font = ImageFont.truetype("arialbd.ttf", 200)
    except OSError:
        font = ImageFont.load_default(200)
    out = Image.new("RGBA", (260 * len(text), 340))
    ImageDraw.Draw(out).text((40, 40), text, colour, font, stroke_width=10 if edge else 0,
                             stroke_fill=edge)
    return out.crop(out.getbbox())


def jordan_set(archive, read) -> list[tuple]:
    """A red and black tee with a 23, shorts and shoes to match."""
    by_name = {b.name: b for b in pg2clothes.bases(archive)}
    out = []

    def plain(base, colour):
        return Image.new("RGBA", archive.texture(base.sheets["Diffuse"]).size, colour)

    def tee(ground, ink):
        base = by_name["Shirt C, short sleeves"]
        sheet = plain(base, ground)
        ImageDraw.Draw(sheet).rectangle((0, 0, sheet.width, sheet.height // 5), BLACK)  # sleeves
        for place in ("front", "back"):
            sheet = pg2clothes.stamp(archive, base, sheet, words("23", ink, WHITE), place,
                                     y=0.6, size=0.42)
            sheet = pg2clothes.stamp(archive, base, sheet, words("JORDAN", WHITE), place,
                                     y=0.33, size=0.4)
        return sheet

    out.append(pg2clothes.make(archive, read, by_name["Shirt C, short sleeves"], "Jordan 23 tee",
                               {"Diffuse": tee(RED, BLACK)}, {"Diffuse": tee(BLACK, RED)}, 500))
    base = by_name["Shorts A"]
    sheet = pg2clothes.stamp(archive, base, plain(base, RED), words("23", WHITE, BLACK),
                             x=0.75, y=0.7, size=0.25)
    out.append(pg2clothes.make(archive, read, base, "Jordan shorts", {"Diffuse": sheet}))
    base = by_name["Shoes C 1 3 4 5"]
    art = np.asarray(archive.texture(base.sheets["Diffuse"]).convert("RGB"), np.float32) / 255
    value, spread = art.max(-1), np.ptp(art, -1)
    shoe = np.where((spread > 0.12)[..., None], np.array(RED[:3]) * value[..., None],
                    art * 255).clip(0, 255).astype(np.uint8)     # the coloured parts go red
    sheet = pg2clothes.stamp(archive, base, Image.fromarray(shoe).convert("RGBA"),
                             words("23", WHITE), "side", x=0.66, y=0.74, size=0.18)
    out.append(pg2clothes.make(archive, read, base, "Jordan shoes", {"Diffuse": sheet}))
    return out


class PakFile:
    """What a pak holds, as files of the game."""

    def __init__(self, path: Path):
        mount, entries = upak.read_index(str(path))
        self.files = {}
        with open(path, "rb") as fh:
            for name, entry in entries.items():
                full = (mount + name).removeprefix(pg2pkg.CONTENT_PREFIX)
                self.files[full] = upak.read_entry(fh, entry)


def refused(work, *args) -> bool:
    try:
        work(*args)
    except pg2look.LookError:
        return True
    return False


def own_shape(archive, read) -> None:
    """An outfit's place in the closet, with a jacket's meshes standing in for new ones."""
    base = next(b for b in pg2clothes.bases(archive) if b.asset.endswith("062_Outfit"))
    jacket = pg2look.read_item(archive, next(
        b.asset for b in pg2clothes.bases(archive) if b.asset.endswith("005_Jacket")))
    shapes = {b: pg2look.item_pieces(archive, jacket, b)[0] for b in pg2look.BUILDS}
    images = {s: Image.new("RGBA", (64, 64), c) for s, c in
              (("Diffuse", RED), ("Normals", (128, 128, 255, 255)), ("Mars", (0, 255, 200, 90)))}

    def made(pictures, meshes):
        return pg2clothes.make(archive, read, base, "Own shape", pictures, None, 510, meshes)

    check("one build left out is refused", refused(
        made, images, {b: p for b, p in shapes.items() if b != "TallSlim"}))
    turned = replace(shapes["TallSlim"], tris=shapes["TallSlim"].tris[:, ::-1])
    check("one that is inside out is refused", refused(
        made, images, {**shapes, "TallSlim": turned}))
    check("a sheet left out is refused", refused(made, {"Diffuse": images["Diffuse"]}, shapes))
    files, record = made(images, shapes)
    packed = pg2clothes.pak_files(files)
    check("nothing shipped is replaced", not set(packed) & set(archive.files))
    check("all of it belongs to the item, so a pack may hold it",
          all(a.startswith(tuple(pg2clothes.places(record))) for a in files.files))
    both = pg2clothes.Wardrobe(archive, packed)
    item = pg2look.read_item(both, record.asset)
    check("it names a shape of its own", item.config in files.files, item.config)
    got = {b: pg2look.item_pieces(both, item, b) for b in pg2look.BUILDS}
    check("every build wears the mesh it was given", all(
        len(got[b]) == 1 and len(got[b][0].tris) == len(p.tris)
        and np.allclose(got[b][0].positions.min(0), p.positions.min(0), atol=.01)
        and np.allclose(got[b][0].positions.max(0), p.positions.max(0), atol=.01)
        for b, p in shapes.items()))
    check("in its own material", {p[0].material for p in got.values()} == set(item.home))
    mars = both.texture(pg2look.read_material(both, item.home[0]).params["Mars"])
    check("with the shine it was painted", np.abs(
        np.asarray(mars.convert("RGBA"))[9, 9].astype(int) - (0, 255, 200, 90)).max() < 8)


def main() -> int:
    root = pg2.resolve_pg2_root()
    if root is None:
        print("SKIPPED: NBA 2K Playgrounds 2 is not installed")
        return 0
    archive = pg2.PG2Archive(root)
    read = pg2gameplay.archive_reader(archive)
    shipped = read(pg2clothes.LIST)
    before = pg2clothes.listed(shipped)

    print("what can be started from")
    bases = pg2clothes.bases(archive)
    check("every kind of clothing", {b.kind for b in bases} == set(pg2look.KINDS), f"{len(bases)}")
    free = [pg2look.Blueprint(archive, b.asset).get("Bloodlines")[0] for b in bases]
    check("all of it free", all(pg2save.is_free(b.rsplit("::", 1)[-1]) for b in free))
    check("a one-player outfit is refused", refused(
        pg2clothes.as_base, archive, "VanityItems/Lebron_James/Outfit/001_Outfit_Lebron"))
    sheets = pg2clothes.template(archive, bases[0])
    check("its sheets can be saved and painted", {*sheets} == {*pg2clothes.SHEETS, "Guide"}
          and sheets["Diffuse"].size == (1024, 1024))

    print("\nthe sample")
    made = jordan_set(archive, read)
    records = [r for _, r in made]
    files = {k: v for f, _ in made for k, v in pg2clothes.pak_files(f).items()}
    check("nothing shipped is replaced", not set(files) & set(archive.files))
    check("each has an ID of its own", [r.item_id for r in records] ==
          ["01VS0500", "01VP0500", "01VB0500"] and not {
              pg2look.Blueprint(archive, a).get("ItemID") for a in pg2look.item_assets(archive)}
          & {r.item_id for r in records})
    pak = Path(_STORE) / "sample.pak"
    built = pg2clothes.build(read, records)
    pg2pkg.write_pak(pak, {**files, **pg2gameplay.pak_files(built)})
    pg2pkg.verify_pak(pak)
    packed = PakFile(pak).files
    both = pg2clothes.Wardrobe(archive, packed)

    print("\na shape of its own")
    own_shape(archive, read)

    print("\nread back from the pak")
    after = pg2clothes.listed((packed[pg2clothes.LIST + ".uasset"],
                               packed[pg2clothes.LIST + ".uexp"]))
    check("the list keeps every shipped item, in order", after[:len(before)] == before)
    check("the new ones are at its end", after[len(before):] == sorted(
        (r.asset for r in records), key=lambda a: {r.asset: r.item_id for r in records}[a]))
    check("the only shipped file it holds is the list", set(packed) & set(archive.files) ==
          {pg2clothes.LIST + ".uasset", pg2clothes.LIST + ".uexp"})
    old, new = (pg2pkg.Package.from_parts(*p) for p in (shipped, built[pg2clothes.LIST]))
    same = [(a, b) for a, b in zip(old.properties(old.default_object()).items,
                                   new.properties(new.default_object()).items, strict=True)
            if a.name != "VanityItems"]
    check("the rest of the list's file is as shipped", all(a == b for a, b in same))
    missing = []
    for asset in {f.rsplit(".", 1)[0] for f in files}:
        pkg = pg2look.package(both, asset)
        for k, row in enumerate(pkg.imports):
            path = pkg.object_path(-k - 1)
            if pkg.text(row.class_name) == "Package" and path.startswith("/Game/") \
                    and not both.has(pg2look.content(path)):
                missing.append(path)
    check("every file they point at exists", not missing, str(missing[:3]))
    items = [pg2look.read_item(both, r.asset) for r in records]
    for item, record in zip(items, records):
        bp = pg2look.Blueprint(both, item.asset)
        check(f"{record.name}: free, common, for everyone",
              bp.get("Bloodlines") == [pg2clothes.FREE] and bp.get("Rarity") is None
              and bp.get("InClosetsAvailable") == ["ENB2VanityCloset::Common"]
              and bp.get("ItemID") == record.item_id)
        check(f"{record.name}: the shipped shape",
              item.config == pg2look.read_item(archive, record.base).config)
    painter = pg2look.Painter(both, 1024)
    colour = pg2look.to_srgb(painter.surface(items[0].home[0]).rgb)[960, 60] * 255
    check("the tee is the red that was painted", np.abs(colour - RED[:3]).max() < 12,
          str(colour.round()))
    check("its away kit is another", items[0].away != items[0].home)
    clear = pg2clothes._sheet(Image.new("RGBA", (300, 200)), sheets["Diffuse"])
    check("clear parts keep the shipped picture", clear.tobytes() == sheets["Diffuse"].tobytes())

    print("\nwith other edits, and later")
    player = pg2roster.add_to_roster_list(*shipped, ["Characters/Blueprints/Parameters/800_A_B"])
    step = pg2clothes.build(lambda path: player, records)[pg2clothes.LIST]
    check("added players in the same file stay", pg2roster.read_roster_list(*step)[-1].endswith(
        "800_A_B") and len(pg2clothes.listed(step)) == len(before) + 3)
    left = pg2clothes.build(read, records[1:])[pg2clothes.LIST]
    check("taking one out leaves the others' numbers", pg2clothes.listed(left)[len(before):] ==
          [r.asset for r in sorted(records[1:], key=lambda r: r.item_id)])
    check("with none the list is not touched", pg2clothes.build(read, []) == {})
    check("numbers go up", pg2clothes.free_number(records, "Shirt") == 501
          and pg2clothes.free_number(records, "Jacket") == 500)
    save = b"..\x09\0\0\0" + b"01VS0501\0" + b"\x09\0\0\0"
    check("a number the save names is passed over",
          pg2clothes.in_save(save, "01VS0501") and not pg2clothes.in_save(save, "01VS0500")
          and pg2clothes.free_number(records, "Shirt", save) == 502)

    print("\npictures")
    look, away = (pg2look.player_look(archive, PLAYER, away=k) for k in (False, True))
    worn = pg2closet.wear(both, look, away, items)
    sheet = Image.new("RGB", (1260, 1160), (60, 60, 70))
    both_painter = pg2closet.Painter(both, None)
    for k, of in enumerate(worn):
        sheet.paste(lookview.picture(of, both_painter, 210, 390), (630 * k, 0))
    for k, item in enumerate(items):
        for j, slot in enumerate(pg2clothes.CARD_PICTURES):
            card = both.texture(pg2look.Blueprint(both, item.asset).get(slot))
            sheet.paste(card, (10 + 205 * (2 * k + j), 400), card)
        sheet.paste(both.texture(pg2look.read_material(both, item.home[0]).params["Diffuse"])
                    .convert("RGB").resize((380, 380)), (10 + 400 * k, 775))
    out = Path(sys.argv[1] if len(sys.argv) > 1 else _STORE) / "clothes_sample.png"
    sheet.save(out)
    check("a PG2 look can wear them", len(worn[0].cloth) >= 2 and len(worn[0].shoes) >= 1, str(out))

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {', '.join(FAILURES)}")
        return 1
    print("all added clothes checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
