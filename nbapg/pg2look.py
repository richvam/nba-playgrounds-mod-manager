"""What a PG2 player or clothing item looks like: his meshes and painted surfaces.

PG2 colours most things in the shader: skin is two colours and a mask, a shoe
is three colours and a mask, a shirt is the team's cloth with the player's
number laid over it. PG1 has none of those materials, so a look is brought over
as geometry plus finished sheets. The formulas in `surface` are PG2's own, read
from the compiled pixel shaders of each material family (base pass), including
the static switches the shipped instances use:

    M_CharClothCheap      lerp(Main D, Logos D, Logos D.a) x Color Tint
    M_CharClothEnlighted  Diffuse x tint, or x lerp(tint, 1, Diffuse.a)
    M_CharSimpleVan       mask.r x (Color 1 > Color 2 by g > Color 3 by b > pattern)
    M_CharShoes           Diffuse, or mask.r x (Sole > Main by g > Lines by b)
    M_CharSocks           lerp(Main Color, Lines Color, mask.r)
    M_Van_ShoesSA_Parent  Mar.g x (Color1, pattern, Color2..5 by r, g, b, a)
    M_Char_Eyes_Teeth     Diffuse x teeth / retina / iris tint, chosen by alpha
    M_Char_Skin(_Body)    see `_skin`
    M_Char_Glasses        clear lenses, see `_lens`; Kareem's goggles, see `_goggles`

A `Mars` texture holds metallic, AO, roughness, specular in r, g, b, a in both
games. PG2's faked rim light is left out: PG1's own material adds its own.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np
from PIL import Image

from . import pg2, pg2pkg, pg2skel, pg2tex

DEFAULTS = "Characters/Blueprints/Parameters/_DefaultPlayerParameters"
BODIES = "Characters/Player/Models/Bodies/CharacterBody_{}_"
# ENB2CharacterBody -> the suffix PG2 gives that build's meshes, and PG1's name.
BUILDS = {"SmallSlim": ("SSL", "S_Slim"), "SmallStrong": ("SST", "S_Strong"),
          "MediumSlim": ("MSL", "M_Slim"), "MediumStrong": ("MST", "M_Strong"),
          "TallSlim": ("TSL", "T_Slim"), "TallStrong": ("TST", "T_Strong")}
BODY_NORMAL = "Materials/Char/Char_Body_N"
EYES = "Materials/Char/Char_Eyes_Teeth_D"        # the eye material's own picture
REFLECTION = "Materials/Textures/ReflectionMaps/reflection_01"
GOGGLE_ART = ("Characters/Models/Players/522_Kareem_Abdul-Jabbar/"
              "522_Kareem_Abdul-Jabbar_glasses_")
SKIN_MASKS = ("Mask Map (R)Red Skin (G)Thin Skin (B)Extra Mask [Beard] (A)Hair",
              "Mask Map (R)Red Skin (G)Thin Skin (B)Nails (A)AO")


EYE_FAMILIES = ("M_Char_Eyes_Teeth", "589_Trae_Young_Eyes")
GOGGLES = "522_Kareem_Abdul-Jabbar_glasses_Mat"
LENSES = (GOGGLES, "M_Char_Glasses", "testTrans")   # see-through; the last is PG1's
CLIP = 1 / 3                                # both games drop texels less solid than this
# Glass is clearest face on. One sheet has one answer, so it is this view's.
FACING = 0.85

SHIRT, SHORTS, SHOES = 0, 1, 2              # what a piece of clothing is


class LookError(ValueError):
    """A look that cannot be read."""


@dataclass
class Surface:
    """A finished sheet: linear colour, tangent normal (0..1), and 0..1 values."""
    rgb: np.ndarray                         # (H, W, 3)
    normal: np.ndarray | None = None        # (H, W, 2)
    metal: np.ndarray | float = 0.0
    ao: np.ndarray | float = 1.0
    rough: np.ndarray | float = 0.8
    spec: np.ndarray | float = 0.5
    alpha: np.ndarray | None = None         # (H, W): how solid; None is solid all over


@dataclass
class Piece:
    """Triangles that wear one material. Bones are named, not numbered."""
    positions: np.ndarray
    normals: np.ndarray
    tangents: np.ndarray
    sign: np.ndarray
    uvs: np.ndarray
    bones: np.ndarray                       # (V, 4) indices into `bone_names`
    weights: np.ndarray                     # (V, 4), rows sum to 255
    tris: np.ndarray
    bone_names: list[str]
    material: str = ""
    lettering: np.ndarray | None = None     # a shirt's second UVs, where its number is
    slot: int = -1                          # clothes: SHIRT, SHORTS or SHOES

    def area(self) -> float:
        a, b, c = (self.positions[self.tris[:, k]] for k in range(3))
        return float(np.linalg.norm(np.cross(b - a, c - a), axis=1).sum() / 2)

    def keep(self, mask: np.ndarray) -> "Piece":
        """Only the triangles in `mask`, and only the vertices they use."""
        tris = self.tris[mask]
        used, index = np.unique(tris, return_inverse=True)
        return Piece(self.positions[used], self.normals[used], self.tangents[used],
                     self.sign[used], self.uvs[used], self.bones[used], self.weights[used],
                     index.reshape(-1, 3), self.bone_names, self.material,
                     None if self.lettering is None else self.lettering[used], self.slot)


@dataclass
class Look:
    """One outfit of one player (or one item on one build), in PG2's terms."""
    name: str
    build: str                              # a key of BUILDS
    skin: str = ""                          # body skin material
    shape: str = ""                         # the body mesh itself, for a PG1 look
    head: list[Piece] = field(default_factory=list)
    body: list[Piece] = field(default_factory=list)
    cloth: list[Piece] = field(default_factory=list)
    shoes: list[Piece] = field(default_factory=list)


# --------------------------------------------------------------------------
# blueprints
# --------------------------------------------------------------------------

def content(path: str) -> str:
    """`/Game/A/B.B` -> `A/B`, the way the archive names files."""
    return path.split(".", 1)[0].removeprefix("/Game/")


def package(archive: pg2.PG2Archive, asset: str) -> pg2pkg.Package:
    if not archive.has(asset):
        raise LookError(f"NBA 2K Playgrounds 2 has no {asset}")
    return pg2pkg.Package.from_parts(archive.read_file(asset + ".uasset"),
                                     archive.read_file(asset + ".uexp"))


class Blueprint:
    """A blueprint's default values with everything it inherits."""

    def __init__(self, archive: pg2.PG2Archive, asset: str):
        self.links: list[tuple[pg2pkg.Package, pg2pkg.PropertyList]] = []
        while asset and archive.has(asset) and len(self.links) < 8:
            pkg = package(archive, asset)
            default = pkg.default_object()
            self.links.append((pkg, pkg.properties(default)))
            cls = pkg.exports[default].class_index
            above = pkg.exports[cls - 1].super_index if cls > 0 else 0
            asset = content(pkg.object_path(above)) if above < 0 else ""

    def get(self, name: str):
        """A property's value, nearest class first. A group of properties may be
        stored in part; the rest of it comes from the classes above."""
        out = None
        for pkg, props in self.links:
            found = props.find(name)
            if found is None:
                continue
            value = self._plain(pkg, found.value)
            if not isinstance(value, dict):
                return value if out is None else out
            out = {**value, **(out or {})}
        return out

    def inherited(self, slots) -> dict[str, object]:
        """Those of `slots` ("Name" or "Group.Name") the blueprint shows but leaves
        to the one above it, with their values.

        An alternate-team entry takes most of its look from the main player, so
        when that player is dressed differently these must be written into it.
        """
        out = {}
        for slot in slots:
            group, _, name = slot.partition(".")
            own = None
            for depth, (pkg, props) in enumerate(self.links):
                found = props.find(group)
                value = self._plain(pkg, found.value) if found is not None else None
                if name and isinstance(value, dict):
                    value = value.get(name)
                if value is not None:
                    own = (depth, value)
                    break
            if own is not None and own[0] > 0:
                out[slot] = own[1]
        return out

    def _plain(self, pkg, value):
        if isinstance(value, pg2pkg.ObjectRef):
            return content(pkg.object_path(value.index)) if value.index else ""
        if isinstance(value, pg2pkg.SoftPath):
            return content(value.path)
        if isinstance(value, list):
            if value and isinstance(value[0], pg2pkg.Prop):
                return {p.name: self._plain(pkg, p.value) for p in value}
            return [self._plain(pkg, v) for v in value]
        return value

    def array(self, name: str) -> dict[int, object]:
        """A fixed-size property's elements by index, nearest class first."""
        out: dict[int, object] = {}
        for pkg, props in self.links:
            for p in props.items:
                if p.name == name:
                    out.setdefault(p.index, self._plain(pkg, p.value))
        return out


# --------------------------------------------------------------------------
# materials
# --------------------------------------------------------------------------

@dataclass
class Material:
    family: str
    params: dict
    switches: dict

    def colour(self, name: str, fallback=(1.0, 1.0, 1.0)) -> np.ndarray:
        value = self.params.get(name)
        if not isinstance(value, (tuple, list)) or len(value) < 3:
            value = fallback
        return np.array(value[:3], np.float32)

    def number(self, name: str, fallback: float) -> float:
        value = self.params.get(name)
        return float(value) if isinstance(value, (int, float)) else fallback

    def on(self, name: str, fallback: bool) -> bool:
        return bool(self.switches.get(name, fallback))


def _settings(pkg: pg2pkg.Package) -> tuple[dict, dict]:
    """A material instance's own parameters (textures as paths) and switches."""
    params: dict = {}
    switches: dict = {}
    export = pkg.find_export(class_name="MaterialInstanceConstant")
    for p in pkg.properties(export).items if export >= 0 else ():
        if p.name.endswith("ParameterValues"):
            groups = [p.value]
        elif p.name == "StaticParameters":
            groups = [group.value for group in p.value]
        else:
            continue
        for item in (i for g in groups for i in getattr(g, "items", [])):
            fields = {f.name: f.value for f in item}
            name = next((f.value for f in fields.get("ParameterInfo") or []
                         if f.name == "Name"), "")
            value = fields.get("ParameterValue")
            if p.name == "StaticParameters":
                if fields.get("bOverride"):
                    switches[name] = fields["Value"] if "Value" in fields else \
                        "".join(c for c in "RGBA" if fields.get(c))
            elif isinstance(value, pg2pkg.ObjectRef):
                params[name] = content(pkg.object_path(value.index)) if value.index else ""
            else:
                params[name] = tuple(value.values) if isinstance(value, pg2pkg.Native) else value
    return params, switches


def read_material(archive: pg2.PG2Archive, asset: str) -> Material:
    """A material's parameters and switches with its parents' filled in."""
    params: dict = {}
    switches: dict = {}
    family, current = "", asset
    for _ in range(8):
        if not archive.has(current):
            break
        pkg = package(archive, current)
        own, switched = _settings(pkg)
        params, switches = {**own, **params}, {**switched, **switches}
        parent = next(((pkg.text(i.class_name), pkg.object_path(-k - 1))
                       for k, i in enumerate(pkg.imports)
                       if pkg.text(i.class_name) in ("Material", "MaterialInstanceConstant")
                       and not pkg.text(i.object_name).startswith("Default__")), None)
        if parent is None:
            family = family or current.rsplit("/", 1)[-1]
            break
        family = parent[1].rsplit(".", 1)[-1]
        current = content(parent[1])
    return Material(family, params, switches)


class Painter:
    """Turns PG2 materials into finished sheets, with the textures it reads kept."""

    def __init__(self, archive: pg2.PG2Archive, limit: int = 2048):
        self.archive, self.limit = archive, limit
        self._images: dict[str, np.ndarray] = {}
        self._surfaces: dict[tuple, Surface] = {}

    def image(self, path) -> np.ndarray | None:
        """A texture as floats 0..1, (H, W, 4), values as stored."""
        if not isinstance(path, str) or not path:
            return None
        path = content(path)
        if path not in self._images:
            if not self.archive.has(path):
                return None
            image = self.archive.texture(path)
            if max(image.size) > self.limit:
                image = pg2tex.resize(image, *(max(1, s * self.limit // max(image.size))
                                               for s in image.size), data_alpha=True)
            self._images[path] = np.asarray(image.convert("RGBA"), np.float32) / 255
        return self._images[path]

    def material(self, asset: str) -> Material:
        return read_material(self.archive, content(asset))

    def surface(self, asset: str, piece: Piece | None = None) -> Surface:
        """The sheet a material paints. A shirt's also depends on the mesh: its
        number is laid out on UVs of its own, and is brought onto the first set."""
        asset = content(asset)
        lettered = piece is not None and piece.lettering is not None
        key = (asset, piece.lettering.tobytes() if lettered else b"")
        if key not in self._surfaces:
            m = self.material(asset)
            self._surfaces[key] = self._cheap(m, piece) if lettered and \
                m.family.startswith("M_CharClothCheap") else self._paint(m)
        return self._surfaces[key]

    # ---- the families

    def _paint(self, m: Material) -> Surface:
        family = m.family
        if family.startswith("M_Char_Skin"):
            return self._skin(m)
        if family in EYE_FAMILIES:
            return self._eyes(m)
        if family == GOGGLES:
            return self._goggles(m)
        if family == "M_Char_Glasses":
            return self._lens(m)
        if family.startswith("M_CharClothCheap"):
            return self._cheap(m)
        if family == "M_CharSimpleVan":
            return self._simple(m)
        if family == "M_Van_ShoesSA_Parent":
            return self._shoes_sa(m)
        if family == "M_CharSocks":
            return self._socks(m)
        if family == "M_CharShoes" and m.on("Use Color Mask", False):
            return self._shoes(m)
        return self._plain(m)

    def _mars(self, m: Material, out: Surface, size) -> None:
        mars = _fit(self.image(m.params.get("Mars") or m.params.get("MARS_Mask")), size)
        if mars is not None and m.on("Use Mars Map", True):
            out.metal, out.ao, out.rough, out.spec = (mars[..., k] for k in range(4))
            return
        out.metal = m.number("Metallic", 0.0)
        out.rough = m.number("Roughness", 0.8)
        out.spec = m.number("Specular", 0.5)
        ao = _fit(self.image(m.params.get("AO")), size)
        if ao is not None and m.on("Use Ao Map", False):
            out.ao = ao[..., 0]

    def _normal(self, m: Material, size) -> np.ndarray | None:
        for name in ("Normals", "Main N Map", "Normal Map", "Normal"):
            image = _fit(self.image(m.params.get(name)), size)
            if image is not None:
                return image[..., :2]
        return None

    def _plain(self, m: Material) -> Surface:
        image = self.image(m.params.get("Diffuse") or m.params.get("Difusse / Opacity"))
        if image is None:
            image = np.ones((64, 64, 4), np.float32)
        rgb = to_linear(image[..., :3])
        tint = m.colour("Color Tint", m.colour("Tint")) if m.on("Use Tint", False) else None
        if m.family == "Standard_Char" and "Diffuse Tint" in m.params:
            tint = m.colour("Diffuse Tint")
        if tint is not None and m.on("Use Masked Tint", False):
            rgb = rgb * (tint + (1 - tint) * image[..., 3:4])
        elif tint is not None:
            rgb = rgb * tint
        out = Surface(np.clip(rgb, 0, 1), self._normal(m, rgb.shape[:2]))
        self._mars(m, out, rgb.shape[:2])
        if "Difusse / Opacity" in m.params:     # slits cut by the picture's alpha
            contrast = m.number("Opacity Contrast", 1.0)
            solid = image[..., 3] * (1 + 2 * contrast) - contrast
            out.alpha = (solid >= CLIP).astype(np.float32)
        if m.family == "Standard_Char":
            for name in ("Roughness", "Specular"):
                low, high = m.number("Min " + name, 0.0), m.number("Max " + name, 1.0)
                key = "rough" if name == "Roughness" else "spec"
                setattr(out, key, np.clip(low + (high - low) * getattr(out, key), 0, 1))
        return out

    def _shine(self, m: Material) -> np.ndarray:
        """What a lens reflects on average; the game moves the picture with the view."""
        image = self.image(m.params.get("Reflection Map") or REFLECTION)
        if image is None:
            return np.zeros(3, np.float32)
        light = to_linear(image[..., :3]) ** m.number("Reflection Power", 1.0)
        return light.mean((0, 1)) * m.number("Reflection Intensity", 0.3)

    def _goggles(self, m: Material) -> Surface:
        """Clear plastic: mask.r is the dark of the rims, mask.g the solid nose pad."""
        mask = self.image(GOGGLE_ART + "Mask")
        if mask is None:
            raise LookError("goggles with no mask")
        pad = mask[..., 1:2]
        rgb = _mix(m.colour("Color Glass"), m.colour("Color Plastic"), pad)
        rgb = rgb + self._shine(m) * (1 - pad)
        edge = m.number("F Refl", 0.04)
        edge += (1 - edge) * (1 - FACING) ** m.number("F Exp", 5.0)
        alpha = edge + m.number("Min Opacity", 0.0) + pad[..., 0] + 1 - mask[..., 0]
        normal = _fit(self.image(GOGGLE_ART + "N"), mask.shape[:2])
        return Surface(np.clip(rgb, 0, 1), None if normal is None else normal[..., :2],
                       0.0, 1.0, 0.2, 0.5, np.clip(alpha, 0, 1))

    def _lens(self, m: Material) -> Surface:
        """A lens that only adds light: a faint sheet of the light it adds."""
        edge = m.number("Fresnel Refraction", 0.002)
        edge += (1 - edge) * (1 - FACING) ** m.number("Fresnel Power", 2.15)
        light = np.clip(m.colour("Color") * edge + self._shine(m), 0, 1)
        alpha = max(float(light.max()), 0.02)
        return Surface(np.broadcast_to(light / alpha, (64, 64, 3)).astype(np.float32), None,
                       0.0, 1.0, 0.2, 0.5, np.full((64, 64), alpha, np.float32))

    def _cheap(self, m: Material, piece: Piece | None = None) -> Surface:
        main = self.image(m.params.get("Main D Map"))
        logos = self.image(m.params.get("Logos D Map"))
        if main is None and logos is None:
            raise LookError("a shirt with no cloth picture")
        size = max((i.shape[:2] for i in (main, logos) if i is not None), key=lambda s: s[0] * s[1])
        if piece is not None and logos is not None:
            size = (self.limit, self.limit)
            logos = _bilinear(logos, uv_map(piece.uvs, piece.lettering, piece.tris, self.limit))
        main = _fit(main, size) if main is not None else np.ones((*size, 4), np.float32)
        logos = _fit(logos, size) if logos is not None else np.zeros((*size, 4), np.float32)
        a = logos[..., 3:4]
        rgb = to_linear(main[..., :3]) * (1 - a) + to_linear(logos[..., :3]) * a
        if m.on("Use Tint", False):
            rgb = rgb * m.colour("Color Tint", m.colour("Tint"))
        a = a[..., 0]

        def mix(letter: str, main_value: float, logo_value: float):
            low = m.number("Main " + letter, main_value)
            return np.clip(low + (m.number("Logos " + letter, logo_value) - low) * a, 0, 1)

        out = Surface(np.clip(rgb, 0, 1), self._normal(m, size), mix("M", 0.0, 0.0),
                      1.0, mix("R", 0.7, 0.25), mix("S", 0.5, 0.5))
        ao = _fit(self.image(m.params.get("Main AO (Linear Grayscale)")), size)
        if ao is not None:
            out.ao = ao[..., 0]
        return out

    def _pattern(self, m: Material, size) -> np.ndarray | None:
        image = self.image(m.params.get("Pattern Mask"))
        if image is None or not m.on("Use Pattern", m.family == "M_CharSimpleVan"):
            return None
        channel = "RGBA".index(str(m.switches.get("Pattern Channel") or "R")[0])
        tile = m.params.get("Pattern TillingXY/OffsetXY") or (1, 1, 0, 0)
        h, w = size
        u = (np.arange(w) + 0.5) / w * tile[0] + tile[2]
        v = (np.arange(h) + 0.5) / h * tile[1] + tile[3]
        ih, iw = image.shape[:2]
        x = (np.mod(u, 1) * iw).astype(int).clip(0, iw - 1)
        y = (np.mod(v, 1) * ih).astype(int).clip(0, ih - 1)
        return image[y[:, None], x[None, :], channel][..., None]

    def _simple(self, m: Material) -> Surface:
        mask = self.image(m.params.get("Mask"))
        normal = self.image(m.params.get("Normals"))
        if mask is None:
            mask = np.ones((512, 512, 4), np.float32) * np.array([1, 0, 0, 1], np.float32)
        size = max((i.shape[:2] for i in (mask, normal) if i is not None), key=lambda s: s[0])
        mask = _fit(mask, size)
        grey = (0.47, 0.47, 0.47)
        r, g, b = (mask[..., k:k + 1] for k in range(3))
        rgb = _mix(m.colour("Color 1", grey), m.colour("Color 2", grey), g)
        rgb = _mix(rgb, m.colour("Color 3", grey), b)
        pattern = self._pattern(m, size)
        if pattern is not None:
            if m.on("Use Mask on Pattern", False):
                pattern = pattern * (1 - b)
                if m.on("Mask: 0: BChannel / 1: GBChannels", False):
                    pattern = pattern * (1 - g)
            rgb = _mix(rgb, m.colour("Pattern Color", grey), pattern)
        out = Surface(np.clip(rgb * r, 0, 1), self._normal(m, size))
        if m.on("Use Mars Map", True) and not m.on("0:Mars / 1:Mar", True):
            self._mar(m, out, size)
        else:
            self._mars(m, out, size)
        return out

    def _mar(self, m: Material, out: Surface, size) -> None:
        mar = _fit(self.image(m.params.get("Mar")), size)
        if mar is not None:
            out.metal, out.ao, out.rough = (mar[..., k] for k in range(3))
        out.spec = m.number("Specular", 0.5)

    def _shoes(self, m: Material) -> Surface:
        mask = self.image(m.params.get("Shoes Color Mask")
                          or "Characters/Player/Outfits/ShoesNBA2/Shoes_NBA2_Color_Mask")
        size = mask.shape[:2]
        rgb = _mix(m.colour("Sole Color", (0.4,) * 3), m.colour("Main Color", (0.1,) * 3),
                   mask[..., 1:2])
        rgb = _mix(rgb, m.colour("Lines Color", (0.3,) * 3), mask[..., 2:3])
        out = Surface(np.clip(rgb * mask[..., :1], 0, 1), self._normal(m, size))
        self._mars(m, out, size)
        return out

    def _shoes_sa(self, m: Material) -> Surface:
        mask = self.image(m.params.get("Mask"))
        size, grey = mask.shape[:2], (0.4,) * 3
        rgb = np.broadcast_to(m.colour("Color1", grey), (*size, 3))
        pattern = self._pattern(m, size)
        if pattern is not None:
            rgb = _mix(rgb, m.colour("Pattern Color", grey), pattern)
        for k in range(4):
            rgb = _mix(rgb, m.colour(f"Color{k + 2}", grey), mask[..., k:k + 1])
        out = Surface(rgb, self._normal(m, size))
        self._mar(m, out, size)
        out.rgb = np.clip(rgb * np.asarray(out.ao, np.float32).reshape(
            (*size, 1) if np.ndim(out.ao) else (1, 1, 1)), 0, 1)
        return out

    def _socks(self, m: Material) -> Surface:
        mask = self.image(m.params.get("Socks Mask"))
        amount = mask[..., :1] if mask is not None else np.zeros((64, 64, 1), np.float32)
        rgb = _mix(m.colour("Main Color", (0.776,) * 3), m.colour("Lines Color", (0.318,) * 3),
                   amount)
        return Surface(np.clip(rgb, 0, 1), self._normal(m, amount.shape[:2]), 0.0, 1.0,
                       m.number("Roughness", 0.8), m.number("Specular", 0.5))

    def _eyes(self, m: Material) -> Surface:
        image = self.image(m.params.get("Diffuse Map") or EYES)
        if image is None:
            raise LookError("eyes with no picture")
        a = image[..., 3:4]
        out_of = 1 - np.clip(2 * (a - 0.5), 0, 1)
        iris = 1 - np.clip(4 * np.clip(2 * out_of * a - 0.5, 0, 1), 0, 1)
        rgb = to_linear(image[..., :3])
        rgb = rgb * np.clip(out_of + m.colour("0-Teeth Color", (0.705, 0.662, 0.62)), 0, 1)
        rgb = rgb * np.clip(1 - iris * out_of + m.colour("1-Retina Color", (0.82, 0.707, 0.599)),
                            0, 1)
        rgb = rgb * np.clip(iris + m.colour("Iris Color", (0.526, 0.284, 0.0)), 0, 1)
        return Surface(np.clip(rgb, 0, 1), None, 0.0, 1.0, 0.3, 0.5)

    def _skin(self, m: Material) -> Surface:
        """Skin: the two skin colours by mask.r, thin skin by g, beard or nails
        by b, all through a coloured occlusion, then the hair on top by a.

        The shader then multiplies by a fill light (`ERColor` plus a term that
        is 1 facing the light); what is painted here is the lit side. It also
        hands Unreal a subsurface colour, which is lit much like paint and is
        most of what a dark skin shows, so it is added to the colour: PG1's
        skin has no subsurface.
        """
        body = m.family.startswith("M_Char_Skin_Body")
        mask = self.image(m.params.get(SKIN_MASKS[body]))
        ao = None if body else self.image(m.params.get("AO Linear Grayscale"))
        size = max((i.shape[:2] for i in (mask, ao) if i is not None),
                   key=lambda s: s[0], default=(256, 256))
        mask = _fit(mask, size) if mask is not None else np.zeros((*size, 4), np.float32)
        r, g, b, a = (mask[..., k:k + 1] for k in range(4))
        ao = a if body else _fit(ao, size)[..., :1] if ao is not None else np.ones_like(r)
        rgb = _mix(m.colour("0-Color1", (0.56, 0.502, 0.375)),
                   m.colour("1-Color2", (0.265, 0.066, 0.089)), r)
        rgb = _mix(rgb, m.colour("2-Interior Color", (0.429, 0.418, 0.386)), g)
        rgb = _mix(rgb, m.colour("4-Nails Color", (0.318, 0.142, 0.163)) if body
                   else m.colour("4-Extra Color", (0.0, 0.044, 0.08)), b)
        rgb = rgb * _mix(m.colour("6-Colored AO", (0.5, 0.0, 0.0)), np.ones(3, np.float32), ao)
        rgb = rgb + m.colour("0-SSS Color", (0.0, 0.0, 0.0)) * ao
        rough = _mix(m.number("0-Base Rough", 1.0), m.number("2-Red Skin Rough", 0.3), r)
        rough = _mix(rough, m.number("3-Interior Rough", 0.5), g)
        rough = _mix(rough, m.number("4-Nails Rough", 0.3) if body
                     else m.number("4-Extra Rough", 1.2), b)
        spec = _mix(m.number("0-Base Spec", 0.35), m.number("1-Red Skin Spec", 0.5), r) * 0.5
        if not body:
            rgb = _mix(rgb, m.colour("0-Hair Color", (0.05, 0.008, 0.0)), a)
            rough = _mix(rough, m.number("1-Hair Rough", 0.6), a)
            spec = spec * (1 - a)
        normal = self._normal(m, size)
        if body and normal is None:
            image = _fit(self.image(BODY_NORMAL), size)
            normal = image[..., :2] if image is not None else None
        return Surface(np.clip(rgb, 0, 1), normal, 0.0, ao[..., 0],
                       np.clip(rough, 0, 1)[..., 0], np.clip(spec, 0, 1)[..., 0])


def to_linear(c: np.ndarray) -> np.ndarray:
    c = np.asarray(c, np.float32)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4).astype(np.float32)


def to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(np.asarray(c, np.float32), 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055).astype(np.float32)


def _mix(a, b, amount):
    return a + (b - a) * amount


def _fit(image: np.ndarray | None, size) -> np.ndarray | None:
    """`image` (H, W, C) resampled to `size` (h, w)."""
    if image is None or image.shape[:2] == tuple(size):
        return image
    h, w = size
    with ThreadPoolExecutor(4) as pool:     # PIL resizes outside the interpreter lock
        channels = pool.map(lambda k: np.asarray(Image.fromarray(image[..., k]).resize(
            (w, h), Image.BILINEAR)), range(image.shape[2]))
        return np.stack(list(channels), -1)


def uv_map(uvs: np.ndarray, other: np.ndarray, tris: np.ndarray, size: int,
           pad: float = 4.0) -> np.ndarray:
    """(size, size, C): per-vertex values (V, C), such as a mesh's second UVs,
    at each texel of its first UVs.

    Triangles are first drawn `pad` texels larger, then exactly, so the texels
    just past a seam continue the cloth they border.
    """
    out = np.zeros((size, size, np.shape(other)[1]), np.float32)
    corners = np.asarray(uvs, np.float64)[tris] * size
    values = np.asarray(other, np.float32)[tris]
    for grow in (pad, 0.0):
        for p, v in zip(corners, values):
            (x0, y0), (x1, y1), (x2, y2) = p
            det = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(det) < 1e-9:
                continue
            lo = np.floor(p.min(0) - grow).astype(int).clip(0, size - 1)
            hi = np.ceil(p.max(0) + grow).astype(int).clip(0, size - 1)
            x = np.arange(lo[0], hi[0] + 1)[None, :] + 0.5
            y = np.arange(lo[1], hi[1] + 1)[:, None] + 0.5
            a = ((y1 - y2) * (x - x2) + (x2 - x1) * (y - y2)) / det
            b = ((y2 - y0) * (x - x2) + (x0 - x2) * (y - y2)) / det
            c = 1 - a - b
            # A weight falls by one over the triangle's height on that corner.
            slack = [grow * np.hypot(*(p[i] - p[j])) / abs(det) + 1e-6
                     for i, j in ((1, 2), (2, 0), (0, 1))]
            inside = (a >= -slack[0]) & (b >= -slack[1]) & (c >= -slack[2])
            part = out[lo[1]:hi[1] + 1, lo[0]:hi[0] + 1]
            part[inside] = (a[..., None] * v[0] + b[..., None] * v[1] + c[..., None] * v[2])[inside]
    return out


def _bilinear(image: np.ndarray, uv: np.ndarray) -> np.ndarray:
    h, w = image.shape[:2]
    x, y = np.clip(uv[..., 0], 0, 1) * w - 0.5, np.clip(uv[..., 1], 0, 1) * h - 0.5
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int)
    fx, fy = (x - x0)[..., None].astype(np.float32), (y - y0)[..., None].astype(np.float32)
    xs, ys = (np.clip(x0 + k, 0, w - 1) for k in (0, 1)), (np.clip(y0 + k, 0, h - 1) for k in (0, 1))
    (xa, xb), (ya, yb) = xs, ys
    return ((image[ya, xa] * (1 - fx) + image[ya, xb] * fx) * (1 - fy)
            + (image[yb, xa] * (1 - fx) + image[yb, xb] * fx) * fy)


# --------------------------------------------------------------------------
# meshes
# --------------------------------------------------------------------------

def read_pieces(archive: pg2.PG2Archive, asset: str, materials=()) -> list[Piece]:
    """A skeletal mesh's drawn sections. `materials` overrides the mesh's own, slot
    by slot; slots past its end keep theirs."""
    from . import pg2mesh

    asset = content(asset)
    pkg = package(archive, asset)
    _, skel = pg2skel.find(pkg)
    lod = skel.lods[0]
    slots = list(materials)
    if any(s.material_index >= len(slots) for s in lod.sections):
        slots += [s.asset for s in pg2mesh.load_mesh(archive, asset).materials][len(slots):]
    high = lod.frames.shape[1] == 16
    if high:
        raw = lod.frames.view("<i2").reshape(-1, 8).astype(np.float32) / 32767
        tangents, normals, sign = raw[:, :3], raw[:, 4:7], np.where(raw[:, 7] < 0, -1, 1)
    elif lod.unsigned:
        raw = lod.frames.astype(np.float32) / 127.5 - 1
        tangents, normals, sign = raw[:, :3], raw[:, 4:7], np.where(raw[:, 7] < 0, -1, 1)
    else:
        raw = lod.frames.view(np.int8).astype(np.float32) / 127
        tangents, normals, sign = raw[:, :3], raw[:, 4:7], np.where(raw[:, 7] < 0, -1, 1)
    influences = lod.weights.shape[1] // 2
    pieces = []
    for s in lod.sections:
        if s.disabled or not s.num_triangles:
            continue
        lo, hi = s.base_vertex, s.base_vertex + s.num_vertices
        tris = lod.indices[s.base_index:s.base_index + 3 * s.num_triangles].reshape(-1, 3)
        local = lod.weights[lo:hi, :influences].astype(int)
        weights = lod.weights[lo:hi, influences:].astype(int)
        bones, weights = _four(s.bone_map.astype(int)[local.clip(0, len(s.bone_map) - 1)], weights)
        pieces.append(Piece(
            lod.positions[lo:hi].astype(np.float32), normals[lo:hi], tangents[lo:hi],
            sign[lo:hi], lod.uvs[lo:hi, 0].astype(np.float32), bones, weights,
            tris.astype(np.int64) - lo, skel.bone_names,
            content(slots[s.material_index]) if s.material_index < len(slots) else "",
            lod.uvs[lo:hi, 1].astype(np.float32) if lod.num_uvs == 2 else None))
    if not pieces:
        raise LookError(f"{asset} draws nothing")
    return pieces


def holed(piece: Piece, alpha: np.ndarray | None, below: float = CLIP) -> np.ndarray:
    """Which triangles can be seen through somewhere."""
    if alpha is None:
        return np.zeros(len(piece.tris), bool)
    steps = [(a / 6, b / 6, 1 - (a + b) / 6) for a in range(7) for b in range(7 - a)]
    uv = np.einsum("sk,tkc->tsc", np.array(steps), piece.uvs[piece.tris])
    h, w = alpha.shape
    x, y = (np.floor(uv[..., k] % 1 * n).astype(int).clip(0, n - 1) for k, n in ((0, w), (1, h)))
    return (alpha[y, x] < below).any(1)


def _four(bones: np.ndarray, weights: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The four strongest influences, summing to 255 again."""
    order = np.argsort(-weights, axis=1, kind="stable")[:, :4]
    bones, weights = np.take_along_axis(bones, order, 1), np.take_along_axis(weights, order, 1)
    total = weights.sum(1, keepdims=True)
    scaled = weights * 255 // np.maximum(total, 1)
    scaled[:, 0] += 255 - scaled.sum(1)
    return np.where(scaled > 0, bones, bones[:, :1]), scaled


# --------------------------------------------------------------------------
# players and clothing
# --------------------------------------------------------------------------

def _build_of(blueprint: Blueprint) -> str:
    build = str(blueprint.get("BodyType") or "").rsplit("::", 1)[-1]
    return build if build in BUILDS else "MediumSlim"


def _item_mesh(archive: pg2.PG2Archive, config: str, build: str) -> str:
    """The mesh an item uses for a build.

    There is one slot per build, in `BUILDS` order, but a few items list them in
    another order, so a mesh named for the build is preferred. An outfit made
    for one star has only his build (and another star's as a stand-in).
    """
    slots = Blueprint(archive, config).array("MeshesAP")
    meshes = {k: m for k, m in slots.items() if m}
    if not meshes:
        raise LookError(f"{config} names no meshes")
    suffix = BUILDS[build][0]
    pattern = re.compile(rf"(?<![A-Z]){suffix[0]}_?{suffix[1:]}(?![A-Z])", re.I)
    named = [m for m in meshes.values()
             if pattern.search(re.sub(r"(?<=[a-z])(?=[A-Z])", "_", m.rsplit("/", 1)[-1]))]
    folder = config.rsplit("/", 1)[0]
    own = [m for m in meshes.values() if m.startswith(folder + "/")]
    slot = meshes.get(list(BUILDS).index(build))
    return (named or [m for m in [slot] if m in own] or own or list(meshes.values()))[0]


def player_look(archive: pg2.PG2Archive, parameters: str, away: bool = False) -> Look:
    """What a PG2 player wears by default. `parameters` is his blueprint."""
    bp = Blueprint(archive, parameters)
    if not bp.get("HeadMeshAP"):
        raise LookError(f"{parameters.rsplit('/', 1)[-1]} has no head of his own")
    side = "AwayMaterialInstanceAP" if away else "HomeMaterialInstanceAP"
    build = _build_of(bp)

    def worn(part: str) -> str:
        return (bp.get(f"DefaultOutfit{part}Material") or {}).get(side) or ""

    def pieces(part: str, slot: int, *materials) -> list[Piece]:
        config = bp.get(f"DefaultOutfit{part}Mesh")
        found = read_pieces(archive, _item_mesh(archive, config, build), materials) \
            if config else []
        for piece in found:
            piece.slot = slot
        return found

    skin = bp.get("SkinMaterialInstanceAP") or ""
    look = Look(parameters.rsplit("/", 1)[-1], build, skin)
    look.head = read_pieces(archive, bp.get("HeadMeshAP"))
    eyes = next((p.material for p in look.head if p.material
                 and read_material(archive, p.material).family in EYE_FAMILIES), "")
    for piece in look.head:                 # two legends' teeth name no material
        piece.material = piece.material or eyes
    look.body = read_pieces(archive, BODIES.format(BUILDS[build][0]), [skin])
    look.cloth = pieces("Chest", SHIRT, worn("Chest")) + \
        pieces("Thighs", SHORTS, worn("Thighs"))
    look.shoes = pieces("Shoes", SHOES, worn("Shoes"), worn("Socks"))
    return look


@dataclass
class Item:
    """A piece of clothing from PG2's closet."""
    asset: str
    kind: str                               # Shirt, Jacket, Trousers, Shorts, Shoes, Outfit
    config: str
    home: list[str]
    away: list[str]
    hides_head: bool
    covers: set[str]
    picture: str = ""


KINDS = ("Shirt", "Jacket", "Trousers", "Shorts", "Shoes", "Outfit")


def item_assets(archive: pg2.PG2Archive) -> list[str]:
    return sorted(f[:-7] for f in archive.files
                  if "VanityItems/" in f and f.endswith(".uasset")
                  and re.match(r"\d{3}_", f.rsplit("/", 1)[-1]))


def read_item(archive: pg2.PG2Archive, asset: str) -> Item:
    asset = content(asset)
    bp = Blueprint(archive, asset)
    config = bp.get("MeshConfig") or ""
    if not config:
        raise LookError(f"{asset} names no meshes")
    stem = asset.rsplit("/", 1)[-1]
    kind = next((k for k in KINDS if f"_{k}" in stem), "Outfit")
    return Item(asset, kind, config,
                [m for m in bp.get("MaterialsInstanceHomeAP") or [] if m],
                [m for m in bp.get("MaterialsInstanceAwayAP") or [] if m],
                bool(bp.get("bHideHeadMesh")),
                {str(p).rsplit("::", 1)[-1] for p in bp.get("BodyPartsOcuppied") or []},
                bp.get("VanityCardWidgetImageUnselected") or "")


def item_pieces(archive: pg2.PG2Archive, item: Item, build: str, away: bool = False
                ) -> list[Piece]:
    materials = (item.away if away else item.home) or item.home
    return read_pieces(archive, _item_mesh(archive, item.config, build), materials)


def item_name(item: Item) -> str:
    """A readable name; PG2 gives these items none of their own."""
    stem = item.asset.rsplit("/", 1)[-1]
    number = int(stem[:3])
    source = f"{item.config} {' '.join(item.home)}"
    theme = next((t for t in ("Halloween", "Christmas", "AllStar") if t in source), "")
    match = re.search(r"VanityItems/([A-Z][a-z]+_[A-Z][A-Za-z]+)/", item.asset)
    owner = match.group(1).replace("_", " ") if match else ""
    label = f"{item.kind} {number:03d}"
    extra = owner or {"AllStar": "All-Star"}.get(theme, theme)
    return f"{label} ({extra})" if extra else label
