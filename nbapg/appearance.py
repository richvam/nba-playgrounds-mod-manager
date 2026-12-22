"""What an added player looks like: their parts, and their own copy of the art.

A player's appearance is eleven soft object paths - three meshes, five material
instances and three card textures. Two very different things can be done with
them, and this module does both.

**Choosing parts.** The head, the build and the outfit are shipped skeletal
meshes shared across the roster: 297 heads, six builds, and outfits in matching
sizes. Picking among them costs nothing but a different string, and the three
choices are independent, so an added player need not resemble the donor it was
cloned from at all.

New geometry is a different matter and is deliberately not attempted. A
skeletal mesh's vertices carry skin weights against a specific bone list, which
no model file supplies, so heads and bodies can be chosen but not imported.

**Owning the art.** Materials and textures are ordinary packages that name
themselves twice - their own path, and their one export - so a texture can be
cloned to a brand-new path by rewriting two name-table entries, and a material
instance by rewriting those two plus the imports naming its textures. Cloning a
donor's whole tree into a folder of the new player's own therefore gives them a
private set of textures to paint over, instead of a reference to someone else's.

The clone is not an optimisation. Sharing the donor's textures would mean that
repainting a new player's face repaints the donor's too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import material, roster, uasset, upackage

BODIES_DIR = "NBAPlaygrounds/Content/Characters/Models/Bodies/Body_Type_01/"
OUTFITS_DIR = "NBAPlaygrounds/Content/Characters/Models/Outfits/"
PLAYER_MODELS_DIR = "NBAPlaygrounds/Content/Characters/Models/Players/"
CARDS_DIR = "NBAPlaygrounds/Content/UI/Textures/Character_Cards/"
ROUNDS_DIR = "NBAPlaygrounds/Content/UI/Textures/Rounds_Characters/"
NAMEPLATE_DIR = "NBAPlaygrounds/Content/UI/Textures/NameCharacters/"

HEAD_SUFFIX = "_Head.uasset"

# The two nested outfit structs, and the field inside each one.
HOME_OUTFIT = "HomeOutfitMaterials"
AWAY_OUTFIT = "AwayOutfitMaterials"
CLOTH_MATERIAL = "ClothMaterialInstanceAP"
SHOES_MATERIAL = "ShoesMaterialInstanceAP"

OUTFIT_STRUCTS = (HOME_OUTFIT, AWAY_OUTFIT)
OUTFIT_FIELDS = (CLOTH_MATERIAL, SHOES_MATERIAL)

# Every material instance an added player gets a private copy of. The nested
# ones are addressed as "Struct.Field" throughout.
MATERIAL_SLOTS = (
    (roster.SKIN_MATERIAL, "Skin"),
    (f"{HOME_OUTFIT}.{CLOTH_MATERIAL}", "Home jersey"),
    (f"{HOME_OUTFIT}.{SHOES_MATERIAL}", "Home shoes"),
    (f"{AWAY_OUTFIT}.{CLOTH_MATERIAL}", "Away jersey"),
    (f"{AWAY_OUTFIT}.{SHOES_MATERIAL}", "Away shoes"),
)

ICON_SLOTS = (
    (roster.LOBBY_ICON, "Card", CARDS_DIR, "Cards_{name}"),
    (roster.ROUND_ICON, "Round portrait", ROUNDS_DIR, "Rounds_{name}"),
    (roster.LEVELUP_ICON, "Nameplate", NAMEPLATE_DIR, "NameChar_{name}_Off"),
)

# The nameplate is drawn twice - dimmed and highlighted - and the game finds
# the second by name, so a new one is useless without its twin.
NAMEPLATE_TWIN = ("_Off", "_On")

SIZES = (("S", "Small"), ("M", "Medium"), ("T", "Tall"))
FRAMES = ("Slim", "Strong")


class AppearanceError(ValueError):
    pass


# --------------------------------------------------------------------------
# soft object paths
# --------------------------------------------------------------------------

def soft_path(asset: str) -> str:
    """`.../Foo/Bar.uasset` -> `/Game/Foo/Bar.Bar`, the form the game stores."""
    package = "/Game/" + asset.removeprefix("NBAPlaygrounds/Content/").removesuffix(".uasset")
    return f"{package}.{package.rsplit('/', 1)[-1]}"


def asset_of(soft: str) -> str:
    """The pak path a soft object path names, or "" if it names nothing here."""
    if not soft:
        return ""
    return material.package_to_asset(soft.split(".", 1)[0])


# --------------------------------------------------------------------------
# the parts that ship with the game
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Part:
    asset: str
    label: str
    size: str = ""        # "S", "M" or "T"
    frame: str = ""       # "Slim" or "Strong"
    family: str = ""      # outfits only

    @property
    def build(self) -> tuple[str, str]:
        return (self.size, self.frame)


def _pretty(stem: str) -> str:
    """`001_Allen_Iverson_Head` -> `Allen Iverson`."""
    stem = re.sub(r"^\d{3}_", "", stem).removesuffix("_Head")
    return stem.replace("_", " ").strip() or stem


def heads(names) -> list[Part]:
    """Every shipped head mesh, labelled by the player it was modelled for."""
    found = []
    for asset in names:
        if not (asset.startswith(PLAYER_MODELS_DIR) and asset.endswith(HEAD_SUFFIX)):
            continue
        stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
        found.append(Part(asset=asset, label=_pretty(stem)))
    found.sort(key=lambda p: p.label.lower())
    return found


def builds(names) -> list[Part]:
    """The six body meshes, as size and frame."""
    available = set(names)
    found = []
    for code, size in SIZES:
        for frame in FRAMES:
            asset = f"{BODIES_DIR}{size}_{frame}_V2.uasset"
            if asset in available:
                found.append(Part(asset=asset, label=f"{size} / {frame}",
                                  size=code, frame=frame))
    return found


_OUTFIT_STEM = re.compile(r"^(?P<family>Outfit_\w+?)_(?P<size>[SMT])_(?P<frame>Slim|Strong)$")


def outfits(names) -> list[Part]:
    """Every outfit mesh, tagged with the build it is cut for."""
    found = []
    for asset in names:
        if not (asset.startswith(OUTFITS_DIR) and asset.endswith(".uasset")):
            continue
        stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
        m = _OUTFIT_STEM.match(stem)
        if m is None:
            continue                    # the two shared default materials
        family = m.group("family")
        found.append(Part(asset=asset, label=family.replace("_", " "),
                          size=m.group("size"), frame=m.group("frame"),
                          family=family))
    found.sort(key=lambda p: (p.family, p.size, p.frame))
    return found


def outfits_for(parts: list[Part], size: str, frame: str) -> list[Part]:
    """The outfits cut for one build.

    An outfit is modelled per body, so a Tall/Strong jersey on a Small/Slim
    frame would not fit. Not every family covers every build - `Outfit_04` has
    no Small/Strong - so the list is filtered rather than assumed complete.
    """
    return [p for p in parts if p.size == size and p.frame == frame]


def build_of(body_asset: str, all_builds: list[Part]) -> Part | None:
    for part in all_builds:
        if part.asset == body_asset:
            return part
    return None


# --------------------------------------------------------------------------
# cloning a package to a new path
# --------------------------------------------------------------------------

def export_number(package: upackage.Package, stem: str) -> int:
    """The number the engine stores beside a package's one export name, or 0.

    `Name_2` is stored as `Name` with number 3 (the suffix plus one).
    """
    index, number = package.exports[0].object_name
    matches = number and f"{package.name_text(index)}_{number - 1}".lower() == stem.lower()
    return number if matches else 0


def _rename_self(package: upackage.Package, src_asset: str, dst_asset: str) -> None:
    """Point a package's own path and its single export at a new name."""
    src_stem = src_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    dst_stem = dst_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    src_package = soft_path(src_asset).split(".", 1)[0]
    dst_package = soft_path(dst_asset).split(".", 1)[0]

    # A trailing "_2" is not in the name table: the engine keeps it as a number
    # beside the name (Larry Bird's `..._Cloth_White_Mat_2`).
    number = export_number(package, src_stem)
    if number:
        tail = len(f"_{number - 1}")
        src_stem, src_package = src_stem[:-tail], src_package[:-tail]
        package.exports[0].object_name = (package.exports[0].object_name[0], 0)

    # Names compare without case in the engine, and a few shipped packages
    # spell themselves differently from their own file (`_Cloth_mat`/`_Mat`).
    renames = {src_package.lower(): dst_package, src_stem.lower(): dst_stem}
    seen = set()
    for entry in package.names:
        replacement = renames.get(entry.text.lower())
        if replacement is None:
            continue
        entry.text, entry.raw = replacement, None
        seen.add(replacement)
    missing = set(renames.values()) - seen
    if missing:
        raise AppearanceError(
            f"{src_stem} does not name itself as expected: {', '.join(sorted(missing))}")
    # The summary carries a checksum of the file name the package was saved as,
    # which the name table knows nothing about, so it has to be re-stamped by
    # hand or the clone still claims to be the package it was copied from.
    package.set_package_source(dst_stem)
    package._name_index.clear()


def clone_texture(data: bytes, src_asset: str, dst_asset: str) -> bytes:
    """A texture asset under a new path.

    The name table shifts, which moves every byte after it, but the mip records
    are re-read from the rebuilt file rather than carried over, so the streamed
    payloads still land where their offsets say they do. Inline mips record an
    absolute position instead, which has to follow the move.
    """
    package = upackage.read_package(data)
    if len(package.exports) != 1:
        raise AppearanceError(f"{src_asset} is not a single-export asset")
    _rename_self(package, src_asset, dst_asset)
    return uasset.restore_offsets(package.to_bytes())


def clone_material(data: bytes, src_asset: str, dst_asset: str,
                   texture_map: dict[str, str]) -> bytes:
    """A material instance under a new path, repointed at new textures.

    `texture_map` is keyed by the pak path of each texture the material names.
    Anything not in it keeps pointing at the shipped texture, so a material can
    be moved without dragging every map it touches along with it.
    """
    package = upackage.read_package(data)
    if len(package.exports) != 1:
        raise AppearanceError(f"{src_asset} is not a single-export asset")
    _rename_self(package, src_asset, dst_asset)

    # A texture is named twice in the import table: once as the package it
    # lives in, once as the Texture2D inside it. Both are rewritten in the name
    # table rather than appended alongside, so the donor's paths are gone from
    # the file instead of lingering as strings nothing points at any more.
    renames: dict[str, str] = {}
    for src, dst in texture_map.items():
        renames[soft_path(src).split(".", 1)[0]] = soft_path(dst).split(".", 1)[0]
        renames[src.rsplit("/", 1)[-1].removesuffix(".uasset")] = \
            dst.rsplit("/", 1)[-1].removesuffix(".uasset")
    for entry in package.names:
        replacement = renames.get(entry.text)
        if replacement is not None:
            entry.text, entry.raw = replacement, None
    package._name_index.clear()
    return package.to_bytes()


def own_material(data: bytes, src_asset: str, dst_asset: str,
                 texture_map: dict[str, str]) -> bytes:
    """A material of a new player's own that the game will load.

    A shipped material embeds a ~1 MB compiled shader map, and a full copy of
    one never finishes loading: the game crashes, or sits on the match loading
    screen reading the pak for ever. So those become a small child instance of
    the shipped material that overrides only the textures. A material with no
    shader map (such a child itself) is safe to copy as it is.
    """
    from . import jersey                # jersey builds on this module

    if not jersey.describe_material(data)["static_permutation"]:
        return clone_material(data, src_asset, dst_asset, texture_map)
    try:
        return jersey.child_material(data, src_asset, dst_asset, texture_map)
    except jersey.JerseyError as exc:
        raise AppearanceError(str(exc)) from exc


# --------------------------------------------------------------------------
# a private set of art for an added player
# --------------------------------------------------------------------------

@dataclass
class AppearanceKit:
    """Everything an added player needs beyond its own blueprint."""

    files: dict[str, bytes] = field(default_factory=dict)     # new asset -> bytes
    paths: dict[str, str] = field(default_factory=dict)       # slot -> soft path
    textures: list[str] = field(default_factory=list)         # new texture assets
    materials: list[str] = field(default_factory=list)        # new material assets
    labels: dict[str, str] = field(default_factory=dict)      # new asset -> what it is

    @property
    def assets(self) -> list[str]:
        return list(self.files)


def _new_stem(file_name: str, src_asset: str) -> str:
    """What a donor's asset is called once it belongs to the new player.

    `001_Allen_Iverson_Cloth_White_Mat` in Iverson's folder becomes
    `388_My_Guy_Cloth_White_Mat`. Shoes are often borrowed from another
    player's folder, so a name that does not start with its own folder's stem
    keeps its whole name after the new prefix rather than being mangled.
    """
    stem = src_asset.rsplit("/", 1)[-1].removesuffix(".uasset")
    folder = src_asset.rsplit("/", 2)[-2] if src_asset.count("/") > 1 else ""
    if folder and stem.startswith(folder + "_"):
        suffix = stem[len(folder) + 1:]
    else:
        suffix = re.sub(r"^\d{3}_", "", stem)
    return f"{file_name}_{suffix}"


def donor_paths(player: roster.PlayerAsset) -> dict[str, str]:
    """Every art reference a player stores, nested outfit fields included."""
    paths: dict[str, str] = {}
    for key in roster.ASSET_PATH_PROPERTIES:
        value = player.get(key)
        if value:
            paths[key] = value
    for struct in OUTFIT_STRUCTS:
        prop = player.by_name.get(struct)
        if prop is None:
            continue
        for sub in roster.walk_properties(player.blob, player.names, prop.value_at) or []:
            if sub.type == "AssetObjectProperty" and sub.name in OUTFIT_FIELDS:
                value = upackage.decode_fstring(player.blob, sub.value_at)[0]
                if value:
                    paths[f"{struct}.{sub.name}"] = value
    return paths


def build_kit(read_asset, player: roster.PlayerAsset, file_name: str,
              copy_icons: bool = True) -> AppearanceKit:
    """Clone a donor's materials, textures and card art for a new player.

    `read_asset(path) -> bytes` supplies package bytes. Sources are cloned once
    each and shared within the kit, which matters because home and away shoes
    are usually the same material.
    """
    kit = AppearanceKit()
    sources = donor_paths(player)
    folder = f"{PLAYER_MODELS_DIR}{file_name}/"
    cloned: dict[str, str] = {}          # source asset -> new asset

    def clone_one(src_asset: str, dst_asset: str, label: str,
                  texture_map: dict[str, str] | None = None) -> str:
        if src_asset in cloned:
            return cloned[src_asset]
        data = read_asset(src_asset)
        if texture_map is None:
            kit.files[dst_asset] = clone_texture(data, src_asset, dst_asset)
            kit.textures.append(dst_asset)
        else:
            kit.files[dst_asset] = own_material(data, src_asset, dst_asset,
                                                texture_map)
            kit.materials.append(dst_asset)
        kit.labels[dst_asset] = label
        cloned[src_asset] = dst_asset
        return dst_asset

    for slot, label in MATERIAL_SLOTS:
        src_material = asset_of(sources.get(slot, ""))
        if not src_material:
            continue
        if src_material in cloned:
            kit.paths[slot] = soft_path(cloned[src_material])
            continue
        try:
            material_data = read_asset(src_material)
        except Exception as exc:
            raise AppearanceError(f"could not read {src_material}: {exc}") from exc

        texture_map: dict[str, str] = {}
        for _, texture_asset in material.texture_parameters(material_data):
            if not texture_asset or texture_asset in texture_map:
                continue
            new_texture = clone_one(
                texture_asset, folder + _new_stem(file_name, texture_asset) + ".uasset",
                f"{label} texture")
            texture_map[texture_asset] = new_texture

        new_material = folder + _new_stem(file_name, src_material) + ".uasset"
        kit.files[new_material] = own_material(material_data, src_material,
                                               new_material, texture_map)
        kit.materials.append(new_material)
        kit.labels[new_material] = f"{label} material"
        cloned[src_material] = new_material
        kit.paths[slot] = soft_path(new_material)

    if copy_icons:
        for slot, label, directory, pattern in ICON_SLOTS:
            src_icon = asset_of(sources.get(slot, ""))
            if not src_icon:
                continue
            new_icon = directory + pattern.format(name=file_name) + ".uasset"
            clone_one(src_icon, new_icon, label)
            kit.paths[slot] = soft_path(new_icon)

            # The nameplate's highlighted twin is found by name, not by a
            # reference, so it has to be cloned alongside or the name lights up
            # as somebody else when the player is selected.
            off, on = NAMEPLATE_TWIN
            if src_icon.endswith(off + ".uasset"):
                twin = src_icon[:-len(off + ".uasset")] + on + ".uasset"
                new_twin = new_icon[:-len(off + ".uasset")] + on + ".uasset"
                try:
                    clone_one(twin, new_twin, f"{label} (selected)")
                except Exception:
                    pass                # a few players ship without the twin
    return kit


def own_asset_of(data: bytes) -> str:
    """The asset path a single-export package believes it lives at.

    Every texture and material an added player owns names itself twice, so a
    stored file can be matched back to its asset without any bookkeeping - the
    same trick that lets an added player be recovered from its own blueprint.
    """
    try:
        package = upackage.read_package(data)
    except Exception:
        return ""
    if len(package.exports) != 1:
        return ""
    stem = package.name_text(package.exports[0].object_name[0])
    if not stem:
        return ""
    for name in package.name_list():
        if name.rsplit("/", 1)[-1] == stem and name.startswith(("/Game/", "/Engine/")):
            return material.package_to_asset(name)
    return ""
