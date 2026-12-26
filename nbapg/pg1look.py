"""What a PG1 player looks like, in the terms `pg2look` uses for PG2.

PG1 draws a head with materials of its own, a body in `SkinMaterialInstanceAP`
and an outfit of three slots: shirt and shorts, which share the cloth material,
and shoes. Nearly every character material is a child of `Standard_Char`: three
textures (`Diffuse`, `Normal`, `MARS_Mask`) and a handful of numbers.
"""

from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

import numpy as np

from . import crossanim, mesh, pg2look, pg2pkg, roster, skelmesh, uasset
from .pg2look import SHIRT, SHOES, SHORTS, Look, LookError, Piece, Surface, content

ROOT = "NBAPlaygrounds/Content/"
MAX_LINKS = 8
BODY_BUILDS = {"Small_Slim_V2": "SmallSlim", "Small_Strong_V2": "SmallStrong",
               "Medium_Slim_V2": "MediumSlim", "Medium_Strong_V2": "MediumStrong",
               "Tall_Slim_V2": "TallSlim", "Tall_Strong_V2": "TallStrong"}


def asset_of(path: str) -> str:
    """The pak path of a "/Game/…" path; pak paths are returned as they are."""
    if path.startswith(ROOT):
        return path
    return f"{ROOT}{content(path)}.uasset" if path else ""


def _properties(view: crossanim.PG1View, export: int) -> list[pg2pkg.Prop]:
    return pg2pkg._read_props(pg2pkg._Reader(view, view.payload(export)))


class Blueprint(pg2look.Blueprint):
    """A PG1 blueprint's default values with everything it inherits."""

    def __init__(self, read, asset: str):
        self.links = []
        asset = asset_of(asset)
        while asset and len(self.links) < MAX_LINKS:
            try:
                view = crossanim.PG1View(read(asset))
            except KeyError:
                break
            default = view.default_object()
            if default < 0:
                break
            self.links.append((view, pg2pkg.PropertyList(
                view, default, _properties(view, default), 0)))
            cls = view.exports[default].class_index
            above = view.exports[cls - 1].super_index if cls > 0 else 0
            asset = asset_of(view.object_path(above)) if above < 0 else ""
            if "/Script/" in asset:
                break

    def _plain(self, view, value):
        if isinstance(value, pg2pkg.Raw):       # PG1 keeps an asset path as plain text
            try:
                return pg2pkg._Reader(view, value.data).string()
            except (ValueError, IndexError, struct.error):
                return value
        return super()._plain(view, value)


@dataclass
class Material:
    """A PG1 material instance: its parent's name, numbers and textures."""
    asset: str
    family: str
    params: dict = field(default_factory=dict)      # numbers and colours
    textures: dict = field(default_factory=dict)    # parameter -> pak path
    blend: str = ""                                 # "BLEND_Masked" for cut-out hair

    @property
    def role(self) -> str:
        """Which of PG1's three set-ups it is, told by the settings it stores."""
        if self.family != "Standard_Char":
            return "other"
        if "Diffuse Tint" in self.params:
            return "shoes"
        return "cloth" if "Fresnel Data" in self.params else "skin"

    def number(self, name: str, fallback: float) -> float:
        value = self.params.get(name)
        return float(value) if isinstance(value, (int, float)) else fallback


def read_material(read, asset: str) -> Material:
    asset = asset_of(asset)
    out = Material(asset, "")
    current = asset
    for _ in range(MAX_LINKS):
        try:
            view = crossanim.PG1View(read(current))
        except KeyError:
            out.family = out.family or current.rsplit("/", 1)[-1].removesuffix(".uasset")
            break
        if view.class_of(0) != "MaterialInstanceConstant":
            out.family = view.export_name(0)
            break
        parent = ""
        for p in _properties(view, 0):
            if p.name == "BasePropertyOverrides":
                out.blend = out.blend or next((q.value for q in p.value
                                               if q.name == "BlendMode"), "")
            elif p.name == "Parent":
                parent = view.object_path(p.value.index)
            elif p.name.endswith("ParameterValues") and isinstance(p.value, pg2pkg.StructArray):
                for item in p.value.items:
                    fields = {f.name: f.value for f in item}
                    name, value = fields.get("ParameterName"), fields.get("ParameterValue")
                    if isinstance(value, pg2pkg.ObjectRef):
                        if value.index:
                            out.textures.setdefault(name, asset_of(view.object_path(value.index)))
                    else:
                        out.params.setdefault(name, tuple(value.values) if isinstance(
                            value, pg2pkg.Native) else value)
        if not parent:
            break
        out.family = parent.rsplit(".", 1)[-1]
        current = asset_of(parent)
    return out


class Painter:
    """Reads PG1 materials as finished sheets. `read` gives a package's bytes."""

    def __init__(self, read):
        self.read = read
        self._images: dict[str, np.ndarray | None] = {}
        self._materials: dict[str, Material] = {}
        self._surfaces: dict[str, Surface] = {}

    def picture(self, asset: str):
        return uasset.decode_texture(self.read(asset_of(asset)))

    def image(self, asset: str) -> np.ndarray | None:
        """A texture as floats 0..1, (H, W, 4), values as stored."""
        if not asset:
            return None
        if asset not in self._images:
            try:
                self._images[asset] = np.asarray(self.picture(asset).convert("RGBA"),
                                                 np.float32) / 255
            except (KeyError, ValueError):
                self._images[asset] = None
        return self._images[asset]

    def material(self, asset: str) -> Material:
        asset = asset_of(asset)
        if asset not in self._materials:
            self._materials[asset] = read_material(self.read, asset)
        return self._materials[asset]

    def surface(self, asset: str, piece: Piece | None = None) -> Surface:
        """What a material paints, its limits already applied."""
        asset = asset_of(asset)
        if asset in self._surfaces:
            return self._surfaces[asset]
        m = self.material(asset)
        paint = self.image(m.textures.get("Diffuse", ""))
        if paint is None:
            paint = np.full((64, 64, 4), 0.5, np.float32)
        size = paint.shape[:2]
        out = Surface(pg2look.to_linear(paint[..., :3]), None)
        if m.family == "testTrans":             # clear lenses
            out.rgb = np.ones_like(out.rgb)
            out.alpha = np.full(size, m.number("Rangeop_Min", 0.1), np.float32)
        elif m.blend == "BLEND_Translucent":
            out.alpha = paint[..., 3]
        elif m.blend == "BLEND_Masked" and (paint[..., 3] < pg2look.CLIP).any():
            out.alpha = (paint[..., 3] >= pg2look.CLIP).astype(np.float32)
        normal = pg2look._fit(self.image(m.textures.get("Normal", "")), size)
        if normal is not None:
            out.normal = normal[..., :2]
        mars = pg2look._fit(self.image(m.textures.get("MARS_Mask", "")), size)
        if mars is not None:
            def between(name: str, share):
                low, high = m.number(f"Min {name}", 0.0), m.number(f"Max {name}", 1.0)
                return np.clip(low + (high - low) * share, 0, 1)

            out.metal, out.ao = mars[..., 0], mars[..., 1]
            out.rough = between("Roughness", mars[..., 2])
            out.spec = between("Specular", mars[..., 3])
        else:
            direct = m.params.get("MARS Direct value") or m.params.get("MARS_Direct_Value")
            out.metal, out.ao, out.rough, out.spec = direct[:4] if direct else (0.0, 1.0, 0.3, 0.5)
        self._surfaces[asset] = out
        return out


def read_pieces(read, asset: str, materials=()) -> list[Piece]:
    """A skeletal mesh's drawn sections. `materials` overrides the mesh's own."""
    asset = asset_of(asset)
    data = read(asset)
    _, _, skel = skelmesh.read_package_mesh(data)
    lod = skel.lods[0]
    d = skelmesh.decode_lod(lod)
    sign = np.where(lod.vertices[:, 7] < 128, -1, 1)
    slots = [asset_of(m) if m else "" for m in materials] or \
        [asset_of(m.asset) for m in mesh.parse_mesh(data, asset).materials]
    pieces = []
    for s in lod.sections:
        if s.disabled or not s.num_triangles:
            continue
        lo, hi = s.base_vertex, s.base_vertex + s.num_vertices
        first = s.base_index // 3
        bones, weights = pg2look._four(d["bones"][lo:hi], d["weights"][lo:hi])
        piece = Piece(d["positions"][lo:hi], d["normals"][lo:hi], d["tangents"][lo:hi],
                      sign[lo:hi], d["uvs"][lo:hi], bones, weights,
                      d["indices"][first:first + s.num_triangles] - lo, list(skel.bone_names),
                      slots[s.material_index] if s.material_index < len(slots) else "",
                      slot=s.material_index)
        pieces.append(piece)
    if not pieces:
        raise LookError(f"{asset} draws nothing")
    return pieces


def build_of(body: str) -> str:
    """The PG2 build whose shape a PG1 body has."""
    stem = body.rsplit("/", 1)[-1].split(".")[0]
    return BODY_BUILDS.get(stem, "MediumSlim")


def player_look(read, parameters: str, away: bool = False) -> Look:
    """What a PG1 player wears. `parameters` is the player's blueprint.

    `look.cloth` is the shirt and shorts, `look.shoes` the shoes; every piece
    also has its outfit slot in `piece.slot`.
    """
    bp = Blueprint(read, parameters)
    name = re.sub(r"\.uasset$", "", parameters).rsplit("/", 1)[-1]
    head = bp.get(roster.HEAD_MESH)
    body, outfit = bp.get(roster.BODY_MESH), bp.get(roster.OUTFIT_MESH)
    if not head or not body or not outfit:
        raise LookError(f"{name} has no body of his own to copy")
    worn = bp.get("AwayOutfitMaterials" if away else "HomeOutfitMaterials") or {}
    cloth, shoes = (worn.get(k) or "" for k in ("ClothMaterialInstanceAP",
                                               "ShoesMaterialInstanceAP"))
    skin = bp.get(roster.SKIN_MATERIAL) or ""
    look = Look(name, build_of(body), asset_of(skin), asset_of(body))
    look.head = read_pieces(read, head)
    look.body = read_pieces(read, body, [skin])
    pieces = read_pieces(read, outfit, [cloth, cloth, shoes])
    look.cloth = [p for p in pieces if p.slot != SHOES]
    look.shoes = [p for p in pieces if p.slot == SHOES]
    return look
