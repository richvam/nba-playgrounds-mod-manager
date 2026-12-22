"""PG2 (UE 4.20) package rewriting and the override pak, against a real install.

The install is only read; the pak goes to a temporary folder. Run:
    python tests/test_pg2pkg.py
"""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import pg2, pg2pkg, upackage, upak  # noqa: E402
from nbapg.pg2pkg import ObjectRef, Package, PackageError, Raw, SoftPath, Text  # noqa: E402

FAILURES: list[str] = []
PARAMS = "Characters/Blueprints/Parameters/"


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


def parts(archive, path: str) -> tuple[bytes, bytes]:
    ext = ".uasset" if path + ".uasset" in archive.files else ".umap"
    return archive.read_file(path + ext), archive.read_file(path + ".uexp")


def load(archive, path: str) -> Package:
    return Package.from_parts(*parts(archive, path))


def offsets_of(pkg: Package) -> list[list[tuple[int, str, int, int]]]:
    return [[(f.at, f.kind, f.target, f.width) for f in pkg.fixups(i)]
            for i in range(len(pkg.exports))]


# --------------------------------------------------------------------------

def test_round_trip(archive) -> None:
    print("\nround trip")
    files = sorted((f for f in archive.files if f.endswith((".uasset", ".umap"))),
                   key=lambda f: (archive.files[f][0], archive.files[f][1].offset))
    sample = files[7::15]
    same = props = props_same = raw = hashes = 0
    wrong_hash: list[str] = []
    classes: Counter = Counter()
    seen: set[str] = set()
    for f in sample:
        uasset, uexp = parts(archive, f.rsplit(".", 1)[0])
        pkg = Package.from_parts(uasset, uexp)
        same += pkg.to_parts() == (uasset, uexp)
        for entry in pkg.names:
            if entry.text not in seen:
                seen.add(entry.text)
                hashes += 1
                if struct.unpack("<HH", entry.raw[-4:]) != pg2pkg.name_hashes(entry.text):
                    wrong_hash.append(entry.text)
        for i in range(len(pkg.exports)):
            classes[pkg.class_of(i)] += 1
            tree = pkg.properties(i)
            props += 1
            props_same += tree.to_bytes() == pkg.payload(i)[:tree._end]
            raw += sum(isinstance(p.value, Raw) for p in tree.items)
    check("packages rebuild byte for byte", same == len(sample) > 900,
          f"{same}/{len(sample)} packages")
    check("property lists rebuild byte for byte", props == props_same > 5000,
          f"{props_same}/{props} exports, {len(classes)} classes, {raw} values kept raw")
    check("name hashes match the shipped ones", not wrong_hash,
          f"{hashes} names; wrong: {wrong_hash[:3]}")
    check("a non-ASCII name hashes as shipped",
          pg2pkg.name_hashes("Comment_Name_Nenê_Cue") == (56475, 52781))
    check("a truncated package is refused", refuses(
        lambda: Package.from_parts(uasset[:len(uasset) // 2], uexp)))


def test_internal_offsets(archive) -> None:
    """Shipped twins: equal payload sizes at different addresses.

    Moving one to the other's address must reproduce the other's stored offsets.
    This checks the fix-ups against the game's own cooker, not against itself.
    """
    print("\noffsets inside payloads")
    groups: dict[tuple, list[str]] = defaultdict(list)
    for f, (pak, entry) in archive.files.items():
        if f.endswith(".uexp") and 20_000 < entry.uncompressed_size < 1_000_000 \
                and f[:-5] + ".uasset" in archive.files:
            groups[entry.uncompressed_size, pak].append(f[:-5])
    wanted = {"MaterialInstanceConstant": 25, "Material": 3, "Texture2D": 25, "SoundWave": 0}
    compared: Counter = Counter()
    offsets: Counter = Counter()
    bad: list[str] = []
    started = time.time()
    for paths in groups.values():
        if len(paths) < 2 or time.time() - started > 25:
            continue
        head = archive.read_file(paths[0] + ".uasset")
        if b"Material" not in head and b"Texture2D\x00" not in head:
            continue
        a, b = load(archive, paths[0]), load(archive, paths[1])
        kind = a.class_of(0)
        if compared[kind] >= wanted.get(kind, 0) or b.class_of(0) != kind \
                or len(a.payload(0)) != len(b.payload(0)) or a._base[0] == b._base[0]:
            continue
        fixups = a.fixups(0)
        if [(f.at, f.target) for f in fixups] != [(f.at, f.target) for f in b.fixups(0)]:
            continue                       # same size by chance, other contents
        moved = a._relocated(0, b._base[0], b._bulk_base)
        ok = bool(fixups) and all(moved[f.at:f.at + f.width]
                                  == b.payload(0)[f.at:f.at + f.width] for f in fixups)
        compared[kind] += 1
        offsets[kind] += len(fixups)
        if not ok:
            bad.append(paths[0])
    check("a payload moved to its twin's address gets the twin's offsets",
          not bad and compared["MaterialInstanceConstant"] >= 10 and compared["Texture2D"] >= 10,
          f"pairs {dict(compared)}, offsets {dict(offsets)}, bad {bad[:2]}")

    moved = 0
    kinds: Counter = Counter()
    for path in ("Materials/Standard/Standard_Masked",            # shader map, int64
                 "Materials/Basket/BasketMetalOrange",            # shader map, int32
                 "Characters/Models/Players/007_Bill_Russell/007_Bill_Russell_NEW_N",
                 "Maps/Seasons_Courts/Maps/Seasons_Env_BuiltData"):
        before = load(archive, path)
        reference = offsets_of(before)
        pkg = load(archive, path)
        for k in range(20):
            pkg.add_name(f"SomeAddedName{k:02d}x")
        after = Package.from_parts(*pkg.to_parts())
        ok = offsets_of(after) == reference and after._bulk_base != before._bulk_base
        # Nothing but the recognised offsets may have changed.
        for i in range(len(after.exports)):
            x, y = bytearray(before.payload(i)), bytearray(after.payload(i))
            for f in before.fixups(i):
                kinds[f.kind, f.width] += 1
                x[f.at:f.at + f.width] = y[f.at:f.at + f.width] = bytes(f.width)
            ok = ok and x == y
        moved += ok
    check("a longer header keeps every internal offset on target", moved == 4,
          f"{moved}/4 packages, {dict(kinds)}")


def test_properties(archive) -> None:
    print("\nproperty edits")
    path = PARAMS + "007_Bill_Russell"
    pkg = load(archive, path)
    cdo = pkg.default_object()
    props = pkg.properties(cdo)
    names_before = len(pkg.names)
    size_before = len(pkg.payload(cdo))
    old_reader = pg2.read_properties(archive.package(path), cdo)
    ints = [p.name for p in props.items if p.type == "IntProperty"]
    floats = [p.name for p in props.items if p.type == "FloatProperty"]
    texts = [p.name for p in props.items if p.type == "TextProperty"]
    strings = [p.name for p in props.items if p.type == "StrProperty"]
    print(f"    {len(props.items)} properties: {ints[:4]} {floats[:3]} {strings[:3]} {texts[:2]}")
    check("the tree agrees with pg2's reader",
          all(props.get(n) == old_reader[n] for n in ints + strings + texts))

    props.set(ints[0], 77)
    props.set(floats[0], 12.5)
    props.set("CharacterName", "Zoë Longer-Name Than Before")
    if texts:
        props.set(texts[0], "A new sentence, a good deal longer than the shipped one was.")
    props.set("AddedBool", True, type="BoolProperty")
    props.set("AddedInt", -5, type="IntProperty")
    props.set("AddedName", "Bone_12", type="NameProperty")
    props.set("AddedText", Text("Hi", "ns", "key", 0, 0), type="TextProperty")
    props.set("AddedEnum", "Two", type="EnumProperty", inner="EAddedEnum")
    props.set("AddedByteEnum", "EAddedEnum::Three", type="ByteProperty", inner="EAddedEnum")
    props.set("AddedByte", 200, type="ByteProperty")
    props.set("AddedSoft", "/Game/Added/Thing.Thing", type="SoftObjectProperty")
    props.set("AddedColor", (1.0, 0.5, 0.25, 1.0), type="StructProperty", struct="LinearColor")
    props.set("AddedInts", [1, 2, 3], type="ArrayProperty", inner="IntProperty")
    props.set("AddedMap", {"a": 1, "b": 2}, type="MapProperty", inner="NameProperty",
              value_type="IntProperty")
    props.set("AddedStruct", [], type="StructProperty", struct="AddedStructType")
    props.set("AddedStruct.Inner", 9, type="IntProperty")
    team = pkg.import_object("/Game/Teams/Blueprints/BostonCeltics.BostonCeltics_C",
                             "BlueprintGeneratedClass")
    props.set("AddedObject", team, type="ObjectProperty")
    props.append("AddedInts", 4)
    props.set("AddedInts[0]", 11)
    props.commit()

    out = pkg.to_parts()
    again = Package.from_parts(*out)
    new = again.properties(cdo)
    expected = {
        ints[0]: 77, floats[0]: 12.5, "CharacterName": "Zoë Longer-Name Than Before",
        "AddedBool": True, "AddedInt": -5, "AddedName": "Bone_12", "AddedText": "Hi",
        "AddedEnum": "EAddedEnum::Two", "AddedByteEnum": "EAddedEnum::Three", "AddedByte": 200,
        "AddedSoft": "/Game/Added/Thing.Thing", "AddedColor": (1.0, 0.5, 0.25, 1.0),
        "AddedInts": [11, 2, 3, 4], "AddedMap": [("a", 1), ("b", 2)], "AddedStruct.Inner": 9,
        "AddedObject": "/Game/Teams/Blueprints/BostonCeltics.BostonCeltics_C",
    }
    wrong = {k: new.get(k) for k, v in expected.items() if new.get(k) != v}
    check("every edit and insertion reads back", not wrong, f"{len(expected)} checked, {wrong}")
    second = pg2.read_properties(pg2.read_package_420(*out), cdo)
    check("pg2's own reader sees them too",
          second[ints[0]] == 77 and second["CharacterName"].startswith("Zoë")
          and second["AddedSoft"] == "/Game/Added/Thing.Thing" and second["AddedInt"] == -5
          and second["AddedName"] == "Bone_12")
    touched = {k.split(".")[0] for k in expected} | set(texts[:1])
    untouched = [p for p in new.items if p.name not in touched]
    original = {(p.name, p.index): p for p in load(archive, path).properties(cdo).items}
    check("the other properties are unchanged",
          all(original[p.name, p.index].value == p.value for p in untouched),
          f"{len(untouched)} left alone; {size_before} -> {len(again.payload(cdo))} bytes")
    check("Bone_12 is stored as (Bone, 13)", again.find_name("Bone") >= 0
          and again.find_name("Bone_12") < 0)
    check("the new object is a preload dependency",
          team in again.exports[cdo].dependencies[1])
    others = [i for i in range(len(again.exports)) if i != cdo]
    fresh = load(archive, path)
    check("the other exports keep payload and dependencies",
          all(again.payload(i) == fresh.payload(i)
              and again.exports[i].dependencies == fresh.exports[i].dependencies
              for i in others))
    check("header counts follow", again.values["name_count"] == len(pkg.names) > names_before
          and again.values["bulk_data_start_offset"] == len(out[0]) + len(out[1]) - 4)

    back = again.properties(cdo)
    for name in [p.name for p in back.items if p.name.startswith("Added")]:
        back.remove(name)
    for name in {ints[0], floats[0], "CharacterName", *texts[:1]}:
        back.find(name).value = original[name, 0].value
    back.commit()
    check("undoing the edits restores the payload", again.payload(cdo) == fresh.payload(cdo))
    check("a missing property needs a type",
          refuses(lambda: back.set("Nonexistent", 1)))
    check("an unknown package index is refused",
          refuses(lambda: back.set("X", -9999, type="ObjectProperty")))
    check("a wrong type is refused",
          refuses(lambda: back.set(ints[0], 1, type="FloatProperty")))


def test_nested(archive) -> None:
    pkg = load(archive, PARAMS + "_DefaultPlayerParameters")
    cdo = pkg.default_object()
    props = pkg.properties(cdo)
    before = [dict((p.name, p.value) for p in item) for item in props.find("SprintFX").value.items]
    props.set("SprintFX[1].SocketName", "Bone__Head")
    props.set("SprintFX[2].LocationOffset", (1, 2, 3))
    props.set("SprintFX[0].PSTemplate", "/Game/Added/Longer_Particle_Path.Longer_Particle_Path")
    props.append("SprintFX", list(props.get("SprintFX[3]")))
    props.commit()
    again = Package.from_parts(*pkg.to_parts()).properties(cdo)
    check("nested structs in arrays", again.get("SprintFX[1].SocketName") == "Bone__Head"
          and again.get("SprintFX[2].LocationOffset") == (1.0, 2.0, 3.0)
          and again.get("SprintFX[0].PSTemplate").endswith("Longer_Particle_Path")
          and len(again.get("SprintFX")) == len(before) + 1
          and again.find("SprintFX[3].PSTemplate").value == before[3]["PSTemplate"])
    check("soft paths and objects have their classes",
          isinstance(again.find("SprintFX[0].PSTemplate").value, SoftPath)
          and isinstance(again.find("Team").value, ObjectRef))


def test_resize(archive) -> None:
    print("\nresizing payloads")
    # A material instance with a shader map: edit the properties in front of it.
    path = "Materials/Standard/Standard_Masked"
    pkg = load(archive, path)
    index = pkg.find_export(class_name="MaterialInstanceConstant")
    old = pkg.payload(index)
    fixups = pkg.fixups(index)
    pkg.set_property(index, "AddedText", "x" * 333, type="StrProperty")
    again = Package.from_parts(*pkg.to_parts())
    grown = len(again.payload(index)) - len(old)
    check("a shader map follows an edit in front of it",
          len(fixups) > 10 and [(f.at, f.target) for f in again.fixups(index)]
          == [(f.at + grown, f.target + grown) for f in fixups],
          f"{path.rsplit('/', 1)[-1]}: {len(fixups)} offsets, payload +{grown} bytes")

    a = load(archive, PARAMS + "007_Bill_Russell")
    b = load(archive, PARAMS + "007_Bill_Russell")
    i = a.default_object()
    a.set_property(i, "CharacterName", "William Felton Russell")
    b.names = a.names
    b.replace_payload(i, a.payload(i))
    b.exports[i].dependencies = a.exports[i].dependencies
    check("replace_payload with an edited copy gives the same package",
          a.to_parts() == b.to_parts())
    tex = load(archive, "Characters/Models/Players/007_Bill_Russell/007_Bill_Russell_NEW_N")
    check("an edit that destroys an internal offset is refused",
          refuses(lambda: tex.replace_payload(0, bytes(len(tex.payload(0)) + 5))))


def test_rename(archive) -> None:
    print("\ncloning")
    old, new = "/Game/" + PARAMS + "007_Bill_Russell", "/Game/" + PARAMS + "999_Test_Player"
    pkg = load(archive, PARAMS + "007_Bill_Russell")
    check("the package checksum formula holds",
          pkg.values["package_source"] & 0xFFFFFFFF
          == upackage.package_source_of("007_Bill_Russell"))
    pkg.rename_package(old, new)
    again = Package.from_parts(*pkg.to_parts())
    names = [again.export_name(i) for i in range(len(again.exports))]
    check("class and default object are renamed",
          "999_Test_Player_C" in names and "Default__999_Test_Player_C" in names, str(names))
    check("the old identity is gone", new in again.name_list()
          and old not in again.name_list()
          and again.values["package_source"] & 0xFFFFFFFF
          == upackage.package_source_of("999_Test_Player"))
    check("a name UE would split is refused",
          refuses(lambda: again.rename_package(new, "/Game/X/Player_7")))
    check("split_name follows FName",
          [pg2pkg.split_name(n) for n in ("A_3", "A_0", "A_03", "A_", "_3", "A3")]
          == [("A", 4), ("A", 1), ("A_03", 0), ("A_", 0), ("_3", 0), ("A3", 0)])

    team = next(e for e in pkg.imports if pkg.text(e.object_name).endswith("_C")
                and pkg.object_name(e.outer_index).startswith("/Game/Teams/"))
    package = pkg.object_name(team.outer_index)
    count = pkg.replace_path(package, "/Game/Teams/Blueprints/TestTeam")
    moved = Package.from_parts(*pkg.to_parts())
    check("replace_path repoints an import and its class", count >= 2 and any(
        moved.object_path(-i - 1) == "/Game/Teams/Blueprints/TestTeam.TestTeam_C"
        for i in range(len(moved.imports))), f"was {package}")


def test_pak(archive, folder: Path) -> None:
    print("\noverride pak")
    paths = [PARAMS + "007_Bill_Russell",
             "Characters/Models/Players/007_Bill_Russell/007_Bill_Russell_NEW_N"]
    files = {p + ext: archive.read_file(p + ext) for p in paths
             for ext in (".uasset", ".uexp", ".ubulk") if p + ext in archive.files}
    files["Made/Up/Émpty.txt"] = b""
    dst = folder / pg2pkg.MOD_PAK_NAME
    pg2pkg.write_pak(dst, files)
    sizes = pg2pkg.verify_pak(dst)
    check("every hash and name checks out",
          sizes == {pg2pkg.CONTENT_PREFIX + n: len(d) for n, d in files.items()},
          f"{len(sizes)} files")
    mount, entries = upak.read_index(str(dst))
    with open(dst, "rb") as fh:
        same = all(upak.read_entry(fh, entries["NBAPlaygrounds2/Content/" + n]) == d
                   for n, d in files.items())
        fh.seek(0)
        first = fh.read(53)
        fh.seek(-45, 2)
        ours = fh.read(9)
    check("upak reads the contents back", same and mount == "../../../")
    with open(next(p for p in archive.pak_paths if p.endswith("_P.pak")), "rb") as fh:
        fh.seek(-45, 2)
        shipped = fh.read(9)
    check("the footer starts like a shipped patch pak's", ours == shipped, shipped.hex())
    check("an entry header is laid out like UE's", struct.unpack_from("<QQQI", first)
          == (0, len(files[paths[0] + ".uasset"]), len(files[paths[0] + ".uasset"]), 0))

    order = {Path(p).name: pg2pkg.pak_order(Path(p).name) for p in archive.pak_paths}
    ours = pg2pkg.pak_order(pg2pkg.MOD_PAK_NAME)
    check("the pak outranks the shipped ones", ours > max(order.values()), f"{ours} vs {order}")
    check("PG2Archive does not mistake it for a shipped pak",
          not Path(pg2pkg.MOD_PAK_NAME).match("pakchunk*-WindowsNoEditor*.pak"))
    before = dst.read_bytes()
    for bad in ({}, {"A.uasset": b"", "a.uasset": b""}, {"../x": b""}):
        try:
            pg2pkg.write_pak(dst, bad)
            check("bad input is refused", False, str(bad))
        except ValueError:
            pass
    check("refusals leave the old pak alone",
          dst.read_bytes() == before and not list(folder.glob("*.tmp")))


def main() -> int:
    root = pg2.resolve_pg2_root()
    if root is None:
        print("NBA Playgrounds 2 not found; cannot run verification.")
        return 2
    started = time.time()
    paks = {p: (p.stat().st_size, p.stat().st_mtime) for p in pg2.pg2_paks_dir(root).iterdir()}
    with pg2.PG2Archive(root) as archive, tempfile.TemporaryDirectory(prefix="nbapg_") as tmp:
        test_round_trip(archive)
        test_internal_offsets(archive)
        test_properties(archive)
        test_nested(archive)
        test_resize(archive)
        test_rename(archive)
        test_pak(archive, Path(tmp))
    check("the install is untouched", paks == {
        p: (p.stat().st_size, p.stat().st_mtime) for p in pg2.pg2_paks_dir(root).iterdir()})
    print(f"\n{time.time() - started:.0f}s; "
          + (f"{len(FAILURES)} FAILED: {FAILURES}" if FAILURES else "all checks passed"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
