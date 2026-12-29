"""Putting a court into a game: `build(...)` gives the packages of a new court.

The gameplay comes from a donor, a shipped court of the same game: hoops, crowd,
score boards, invisible walls, intro, sound and fog. Its maps are copied under
the new name, their scenery taken out, and the design's put in.

A court based on one of the same game keeps that one's maps instead (`keep`):
only what the edit adds is put in, into a copy of its richest map.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import appearance, courtkit, courtlist, courtmap, courtview, courtwrite, pg2look, pg2pkg, pg2tex, uasset
from .courtscene import Scene

MAX_LAMPS = 24
MAX_FANS = 48


@dataclass(frozen=True)
class Donor:
    blueprint: str                  # content path
    main: str                       # "/Game/Maps/X/X_Main"
    lighting: str                   # a lighting map holding a sun, a sky and a point light
    snow: str                       # an effects map in which it snows


PG1_DONOR = Donor("Logic/Arenas/Arena_NewYork", "/Game/Maps/NewYork/NewYork_Main",
                  "/Game/Maps/Tokyo/Tokyo_Lighting", "/Game/Maps/Toronto/Toronto_FX")
PG2_DONOR = Donor("_DLC_PG1/Arenas/Blueprints/Arena_NewYork", "/Game/_DLC_PG1/Maps/NewYork/NewYork_Main",
                  "/Game/Maps/Playgrounds_Editor/Maps/PlaygroundsEditor_Lightings",
                  "/Game/_DLC2/Maps/Christmas/Maps/Christmas_FX")
_SCENERY = ("StaticMeshActor", "DecalActor", "Emitter", "Landscape", "InstancedFoliageActor",
            "SkeletalMeshActor", "LandscapeGizmoActiveActor")
_KEEP_FIGURES = ("_cinematic",)     # the intro animates these

# PG1's numbers. They hang in the DJ's stand and on boards by the hoops.
_DIGITS = ("Scoreboard_Score_C", "Scoreboard_Timer_C", "PossessionTimer_C")
_STAND = 25.0                       # fans higher than this sat on the donor's seats
_SPAWNED, _STANDING = "Std_NBCrowdSpawnPoint_BP_C", 2       # AnimSetIndex; 0 is a seated pose
_SEATED = ("Char_01_Idle", "_Sit_", "leaning")
_APART = 60.0                       # no two fans nearer to each other than this
DJ_STAND = (-4.0, -956.0, 0.0)      # where the donors have it, the DJ just behind
_BELOW = (0.0, 0.0, -6000.0)

# Corners of a card's picture, clockwise from the top left.
_CARD = {1: ((20, 33), (845, 15), (848, 625), (20, 607)),
         2: ((110, 112), (441, 39), (490, 264), (64, 350))}


def _warp(picture: Image.Image, corners, size) -> tuple[Image.Image, Image.Image]:
    """The picture stretched over four corners, and its mask."""
    w, h = picture.size
    rows, values = [], []
    for (x, y), (u, v) in zip(corners, ((0, 0), (w, 0), (w, h), (0, h))):
        rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        values += [u, v]
    found = np.linalg.solve(np.array(rows, float), np.array(values, float))
    mask = Image.new("L", (size[0] * 4, size[1] * 4), 0)
    ImageDraw.Draw(mask).polygon([(x * 4, y * 4) for x, y in corners], fill=255)
    return (picture.convert("RGB").transform(size, Image.PERSPECTIVE, found.tolist(), Image.BICUBIC),
            mask.resize(size, Image.BOX))


def card(donor_card: Image.Image, picture: Image.Image, game: int) -> Image.Image:
    """The donor's leaning card, frame and shadow with another picture in it."""
    out = donor_card.convert("RGBA")
    k = out.width / {1: 864, 2: 562}[game]
    inset, mask = _warp(picture, [(x * k, y * k) for x, y in _CARD[game]], out.size)
    out.paste(inset, (0, 0), mask)
    return out


def portrait(design: courtkit.Design, view: str = "Game") -> Image.Image:
    return courtview.View(design).draw(courtview.VIEWS[view], 1104, 820, 1).filter(
        ImageFilter.UnsharpMask(2, 60))


def _clear(scene: Scene, figures: bool) -> None:
    kinds = [k for k in _SCENERY if figures or k != "SkeletalMeshActor"]
    scene.remove([a for a in scene.actors() if a > 0 and scene.io.class_of(a - 1) in kinds])


def _spread(crowd: list[tuple]) -> list[tuple]:
    """The places for fans, nearest the court first, none on top of another."""
    out: list[tuple] = []
    for p in sorted(crowd, key=lambda p: np.hypot(p[0], p[1] * 1.6)):
        if all(np.hypot(p[0] - q[0], p[1] - q[1]) >= _APART for q in out):
            out.append(p)
    return out


def _people(scene: Scene, design: courtkit.Design, nobody: bool, keep: bool) -> None:
    """Move the donor's fans to where the design has its own, or out of sight."""
    for actor in scene.actors():
        if actor > 0 and not keep and scene.io.class_of(actor - 1) in _DIGITS:
            root = courtkit.root_of(scene, actor)
            if root is not None and not (design.dj and abs(scene.vector(root, "RelativeLocation")[0]) < 200):
                scene.place(root, _BELOW)
    places = _spread(design.crowd)[:MAX_FANS]
    standing, seated = [], []
    for actor, root in courtkit.fans(scene):
        (standing if not nobody and _stands(scene, actor, root) else seated).append((actor, root))
    for _actor, root in seated + standing[len(places):]:
        scene.place(root, _BELOW)
    if not standing:
        return
    new = []
    for k, (x, y, z, yaw) in enumerate(places):
        if k < len(standing):
            root = standing[k][1]
        elif scene.game == 2:           # PG2's donor has few
            root = scene.copy_actor(*standing[k % len(standing)])
            new.append(scene.pkg.exports[root].outer_index)
        else:
            break
        scene.place(root, (x, y, z), (0, yaw, 0))
    scene.show(new)


def _stands(scene: Scene, actor: int, root: int) -> bool:
    """Whether a fan of the donor can go anywhere: the others sit or lean."""
    if scene.io.class_of(actor - 1) == _SPAWNED:
        scene._set(actor - 1, "AnimSetIndex", "IntProperty", struct.pack("<i", _STANDING))
        return True
    if scene.game == 1:
        return scene.vector(root, "RelativeLocation")[2] <= _STAND
    for p in scene._props(actor - 1):
        if p.name == "IdleAnimations":
            idle = scene.io.path(struct.unpack_from("<i", scene.io.blob(actor - 1), p.value_at)[0])
            return not any(w in idle for w in _SEATED)
    return False


def _figures(scene: Scene, design: courtkit.Design) -> None:
    """The donor's DJ goes, unless the design has a stand for him to play at."""
    if design.dj:
        return
    for actor in scene.actors():
        if actor > 0 and scene.io.class_of(actor - 1) == "SkeletalMeshActor":
            root = courtkit.root_of(scene, actor)
            if root is not None:
                scene.place(root, _BELOW)


def _sequences(source, raw: tuple[bytes, bytes], names: dict[str, str], folder: str,
               files: dict) -> tuple[bytes, bytes]:
    """Give a copied PG2 map its own copy of the sequences it plays.

    A sequence finds its cameras through the name of the map they are in. Left
    as it is, it finds none, and the intro looks out from under the floor.
    """
    package = pg2pkg.Package.from_parts(*raw)
    if not any(package.class_of(i) == "LevelSequenceActor" for i in range(len(package.exports))):
        return raw
    for text in [n.text for n in package.names]:
        path, dot, _name = text.partition(".")
        rel = path.removeprefix("/Game/")
        if not dot or rel + ".uasset" not in source.archive.files:
            continue
        copied = pg2pkg.Package.from_parts(*(source.archive.read_file(rel + e) for e in (".uasset", ".uexp")))
        if copied.class_of(0) != "LevelSequence":
            continue
        new = folder + rel.rsplit("/", 1)[-1] + "_Seq"
        copied.rename_package(path, new)
        for a, b in names.items():
            copied.rename_name(a, b)
            copied.rename_name(f"{a}.{a.rsplit('/', 1)[-1]}", f"{b}.{b.rsplit('/', 1)[-1]}")
        out = new.removeprefix("/Game/")
        files[out + ".uasset"], files[out + ".uexp"] = copied.to_parts()
        package.rename_name(path, new)
        package.rename_name(text, f"{new}.{new.rsplit('/', 1)[-1]}")
    return package.to_parts()


def _light(scene: Scene, design: courtkit.Design, game: int) -> None:
    lights, sky = scene.lights(), design.sky
    _actor, sun = lights["DirectionalLightComponent"][0]
    scene.set_light(sun, courtkit.SUN[game] * sky.strength, sky.colour,
                    rotation=sky.rotation or (-60, 30, 0), shadow=True)
    _actor, dome = lights["SkyLightComponent"][0]
    scene.set_light(dome, courtkit.SKY[game] * sky.sky_strength, sky.sky_colour)
    points = lights["PointLightComponent"]
    new = []
    for lamp in sorted(design.lamps, key=lambda n: np.hypot(*n.location[:2]))[:MAX_LAMPS]:
        part = scene.copy_actor(*points[0])
        scene.set_light(part, courtkit.LAMP[game] * lamp.strength, lamp.colour, lamp.location,
                        radius=lamp.radius, shadow=False)
        new.append(scene.pkg.exports[part].outer_index)
    scene.remove([a for kind in ("PointLightComponent", "SpotLightComponent")
                  for a, _c in lights.get(kind, [])])
    scene.show(new)


def _own(main: str, streamed: list[str]) -> list[str]:
    """The streamed maps that belong to this court alone."""
    folder = main.rsplit("/", 1)[0]
    if folder.endswith("/Maps") and folder.count("/") > 2:
        folder = folder.rsplit("/", 1)[0]           # X/Maps/X_Main beside X/X_Environment
    return [p for p in streamed if p.lower().startswith(folder.lower() + "/")]


def _new_name(path: str, main: str, new: str) -> str:
    prefix, name = main.rsplit("/", 1)[-1].removesuffix("Main"), path.rsplit("/", 1)[-1]
    if name.lower().startswith(prefix.lower()):
        name = name[len(prefix):]
    return new.removesuffix("Main") + name


def _dressable(scene: Scene) -> bool:
    return any(row.actor for row in scene.meshes())


def _slot(maps: list[str], *endings: str) -> str:
    return next((p for e in endings for p in maps if p.lower().endswith(e)), "")


def _plan(source, donor: Donor, main: str, keep: bool, snow: bool, crowd: str) -> tuple[dict, dict, str]:
    """What becomes of the donor's maps: ({map: (new name, map it is made from)}
    to copy, {map: shipped map} to stream another one instead, the map that
    takes the scenery)."""
    own = _own(donor.main, source.streamed(source.map(donor.main)))
    swap, rich = {}, ""
    if crowd:                       # an extra map needs the place of one that is dispensable
        swap[_slot(own, *(("_sound",) if snow else ("_fx", "_sound")))] = crowd
    if keep:
        scenes = {p: Scene(source.map(p)) for p in own if not p.lower().endswith("_ns")}
        # The game puts the intro's map away once play starts, so that one last.
        rich = max((p for p in scenes if _dressable(scenes[p])),
                   key=lambda p: ("_cinematic" not in p.lower(), len(scenes[p].meshes())), default="")
        copied = {rich} | ({p for p in scenes if courtkit.fans(scenes[p])} if crowd else set())
        if snow:
            swap.setdefault(_slot(own, "_fx"), donor.snow)
        copied -= {"", *swap}
    else:
        copied = set(own) - set(swap)
        rich = _slot(own, "_env", "_environment")
    swap.pop("", None)
    copy = {}
    for path in sorted(copied):
        low, real = path.lower(), path
        if not keep and "_light" in low:
            real = donor.lighting
        elif not keep and snow and low.endswith("_fx"):
            real = donor.snow
        copy[path] = (_new_name(path, donor.main, main), real)
    return copy, swap, rich


def build(source: courtkit._Source, design: courtkit.Design, court: courtlist.NewCourt,
          picture: Image.Image | None = None, progress=None, donor: Donor | None = None,
          keep: bool = False, hoop: dict | None = None, crowd: str = "") -> dict[str, bytes]:
    """Every package of the court, by pak path (PG1) or content path (PG2).

    `source` reads the game the court is for. `court.map_path` and `court.card`
    are filled in here. The list of courts is not touched: see `courtlist`.
    `hoop` holds arena properties, `crowd` a map to stream; both are PG2's.
    """
    game = source.game
    donor = donor or (PG1_DONOR if game == 1 else PG2_DONOR)
    stem = court.stem.removeprefix("Arena_")
    folder = f"/Game/Maps/{stem}/"
    main = f"{folder}{stem}_Main"
    writer = courtwrite.PG1CourtWriter(source.bytes_of_file, folder) if game == 1 \
        else courtwrite.PG2CourtWriter(source.archive, folder)
    try:
        meshes = writer.write(design, progress)
    finally:
        writer.close()
    files = writer.files

    copy, swap, rich = _plan(source, donor, main, keep, design.snow, crowd)
    rename = courtmap.rename_pg1 if game == 1 else courtmap.rename_pg2
    names = {**{old: new for old, (new, _real) in copy.items()}, **swap}
    placed = False
    for old, (new, real) in {donor.main: (main, donor.main), **copy}.items():
        raw = rename(source.map(real), real, new, names if old == donor.main else {})
        low = old.lower()
        if not low.endswith(("_sound", "_logic", "_collision")) and not (keep and old == donor.main):
            scene = Scene(raw)
            scenery = old == rich
            if scenery:
                like = scene.template()
                if not keep:
                    _clear(scene, True)
                for thing in design.things:
                    scene.add(meshes[thing.shape][0], thing.location, thing.rotation, thing.scale,
                              like=like, shadow=thing.shadow)
                stock = design.stock + ([courtkit.Stock("dj stand", DJ_STAND)] if design.dj else [])
                for row in stock:
                    scene.add(courtkit.STOCK[row.name][game], row.location, (0, row.yaw, 0),
                              materials=courtkit.stock_look(row.name, game), like=like)
                placed = True
            elif real == donor.lighting and not keep:
                _light(scene, design, game)
            elif real != donor.snow and not keep:
                _clear(scene, not low.endswith(_KEEP_FIGURES))
            if crowd or (not keep and not scenery):
                _people(scene, design, bool(crowd), keep)
            if not keep and not scenery and low.endswith(_KEEP_FIGURES):
                _figures(scene, design)
            raw = scene.write()
        if game == 1:
            files[courtwrite.pg1_file(new).removesuffix(".uasset") + ".umap"] = raw
        else:
            rel = new.removeprefix("/Game/")
            files[rel + ".umap"], files[rel + ".uexp"] = _sequences(source, raw, names, folder, files)
    if not placed and (design.things or design.stock):
        raise courtwrite.CourtWriteError("the donor court has no scenery map")

    court.map_path, court.card = main, f"{folder}{stem}_Card"
    picture = picture or portrait(design)
    _blueprint(source, donor, court, picture, files, hoop or {})
    return files


def _blueprint(source, donor: Donor, court, picture: Image.Image, files: dict,
               hoop: dict) -> None:
    if source.game == 1:
        data = source.bytes_of("/Game/" + donor.blueprint)
        old = courtlist.pg1_fields(data)["CardIcon"].split(".")[0]
        image = card(source.picture(old), picture, 1)
        path = courtwrite.pg1_file(old)
        files[courtwrite.pg1_file(court.card)] = uasset.replace_texture(
            appearance.clone_texture(source.bytes_of(old), path, courtwrite.pg1_file(court.card)), image)
        files[courtwrite.pg1_file(courtlist.PG1_DIR + court.stem)] = courtlist.pg1_clone(data, court)
        return
    archive = source.archive
    pair = tuple(archive.read_file(donor.blueprint + e) for e in (".uasset", ".uexp"))
    old = str(courtlist.pg2_fields(pair)["CardIcon"]).split(".")[0].removeprefix("/Game/")
    image = card(source.picture("/Game/" + old), picture, 2)
    pkg = pg2look.package(archive, old)
    pkg.rename_package("/Game/" + old, court.card)
    bulk = archive.read_file(old + ".ubulk") if old + ".ubulk" in archive.files else b""
    bulk = pg2tex.replace_in(pkg, bulk, image)
    rel = court.card.removeprefix("/Game/")
    files[rel + ".uasset"], files[rel + ".uexp"] = pkg.to_parts()
    if bulk:
        files[rel + ".ubulk"] = bulk
    asset, made = courtlist.pg2_clone(pair, donor.blueprint, court, hoop)
    files[asset + ".uasset"], files[asset + ".uexp"] = made
