"""A court as plain shapes, pictures and places, belonging to neither game.

`read_pg1` and `read_pg2` turn a shipped court into a `Design`; `courtwrite`
turns a `Design` into either game's packages. A court drawn in code
fills in a `Design` itself.

Both games use centimetres with the middle of the court at the origin, and both
name the same things in their scenery materials: a colour picture ("Diffuse"), a
"Normal", a "MARS" sheet (metal, occlusion, roughness, specular) and a glow
("Emissive"). A material's tint, tiling and forced values are painted into its
pictures and texture coordinates here, so that one shipped parent material can
stand for them all.

Left behind: animated figures, particle effects, moving parts. A landscape
becomes a flat sheet of ground.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field, replace

import numpy as np
from PIL import Image

from . import courtmap, crossanim, mesh, pg1look, pg2look, pg2mesh, pg2pkg, pg2tex, uasset, upackage
from .courtscene import Scene
from .jersey import _end_of_properties
from .roster import walk_properties

SOLID, CUTOUT, UNLIT, UNLIT_CUTOUT = "solid", "cutout", "unlit", "unlit_cutout"
NEAR = (1900.0, 1300.0)             # half size of the area players see up close
FAR_SHEET, NEAR_SHEET = 1024, 2048
_DOWN = 0.95                        # how straight a decal must look at the floor


@dataclass
class Material:
    """How a surface looks. Pictures may be None: plain white, flat, matt."""
    kind: str = SOLID
    colour: Image.Image | None = None           # RGB, RGBA for a cut-out
    normal: Image.Image | None = None
    mars: Image.Image | None = None             # metal, occlusion, roughness, specular
    glow: Image.Image | None = None
    glow_colour: tuple = (1.0, 1.0, 1.0, 1.0)   # the fourth number is a strength


@dataclass
class Part:
    """The triangles of a shape that share a material."""
    material: str                               # key into Design.materials
    positions: np.ndarray                       # (V, 3)
    normals: np.ndarray
    uvs: np.ndarray                             # (V, 2)
    tris: np.ndarray                            # (T, 3), wound the game's way


@dataclass
class Thing:
    """A shape standing somewhere in the court."""
    shape: str
    location: tuple = (0.0, 0.0, 0.0)
    rotation: tuple = (0.0, 0.0, 0.0)           # pitch, yaw, roll in degrees
    scale: tuple = (1.0, 1.0, 1.0)
    shadow: bool = True


# Models both games ship, for a design to stand in the court without holding them.
_PROPS = "Enviroment/Playgrounds/Playgrounds_01/Assets/"
STOCK = {name: {1: f"/Game/{_PROPS}{one}", 2: f"/Game/_DLC_PG1/{_PROPS}{two}"} for name, one, two in (
    ("taxi", "Taxi_NYC", "Taxi_NYC"), ("blue car", "Car_Blue_NYC", "Car_Blue_NYC"),
    ("red car", "Car_Red_NYC", "Car_Red_NYC"), ("blue van", "Van_Red", "Van_Red"),
    ("white van", "Van_White", "Van_White"), ("hydrant", "Hydrant", "Hydrant"),
    ("bin", "Bin_01", "Bin_01"), ("vending machine", "Vending_Machine", "Vending_Machine"),
    ("dj stand", "Dj_Stand", "dj_stand_new"))}
# PG2's stand comes without a look of its own; its court gives it this one.
STOCK_LOOK = {("dj stand", 2): f"/Game/_DLC_PG1/{_PROPS}Dj_Stand_M_Inst"}


def stock_look(name: str, game: int) -> list[str]:
    look = STOCK_LOOK.get((name, game))
    return [look] if look else []


@dataclass
class Stock:
    """One of STOCK standing somewhere in the court."""
    name: str
    location: tuple = (0.0, 0.0, 0.0)
    yaw: float = 0.0


@dataclass
class Lamp:
    location: tuple
    colour: tuple = (255, 255, 255)
    strength: float = 1.0                       # 1 is an ordinary street lamp
    radius: float = 1000.0


@dataclass
class Sky:
    """The sun (or moon) and the light of the sky."""
    rotation: tuple | None = None
    colour: tuple = (255, 255, 255)
    strength: float = 1.0                       # 1 is an ordinary sunny court
    sky_colour: tuple = (255, 255, 255)
    sky_strength: float = 1.0


@dataclass
class Design:
    materials: dict[str, Material] = field(default_factory=dict)
    shapes: dict[str, list[Part]] = field(default_factory=dict)
    things: list[Thing] = field(default_factory=list)
    lamps: list[Lamp] = field(default_factory=list)
    sky: Sky = field(default_factory=Sky)
    crowd: list[tuple] = field(default_factory=list)    # (x, y, z, yaw) of each fan
    snow: bool = False
    stock: list[Stock] = field(default_factory=list)
    dj: bool = False                            # the donor's DJ plays, at a stand of his own
    notes: list[str] = field(default_factory=list)      # what was left behind


# --------------------------------------------------------------------------
# places
# --------------------------------------------------------------------------

def matrix(location=(0, 0, 0), rotation=(0, 0, 0), scale=(1, 1, 1)) -> np.ndarray:
    """Unreal's transform for row vectors: (x, y, z, 1) @ matrix."""
    (sp, sy, sr), (cp, cy, cr) = (f(np.radians(np.array(rotation, float))) for f in (np.sin, np.cos))
    out = np.eye(4)
    out[:3, :3] = np.array([
        [cp * cy, cp * sy, sp],
        [sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, -sr * cp],
        [-(cr * sp * cy + sr * sy), cy * sr - cr * sp * sy, cr * cp]]) * np.array(scale, float)[:, None]
    out[3, :3] = location
    return out


def unmatrix(m: np.ndarray) -> tuple[tuple, tuple, tuple]:
    """(location, rotation, scale) of a transform without shear."""
    axes = m[:3, :3].copy()
    scale = np.linalg.norm(axes, axis=1)
    if np.linalg.det(axes) < 0:
        scale[0] = -scale[0]
    axes /= np.where(np.abs(scale) < 1e-9, 1, scale)[:, None]
    x, y, z = axes
    pitch = np.arctan2(x[2], np.hypot(x[0], x[1]))
    yaw = np.arctan2(x[1], x[0])
    side = np.array([-np.sin(yaw), np.cos(yaw), 0.0])
    roll = np.arctan2(z @ side, y @ side)
    return (tuple(m[3, :3].tolist()), tuple(np.degrees([pitch, yaw, roll]).tolist()),
            tuple(scale.tolist()))


# --------------------------------------------------------------------------
# simple shapes
# --------------------------------------------------------------------------

def part(material: str, positions, normals, uvs, tris) -> Part:
    """A part with its triangles turned to face along their normals.

    The games draw a triangle whose cross product points away from its normal.
    """
    positions, normals = np.asarray(positions, np.float32), np.asarray(normals, np.float32)
    tris = np.asarray(tris, np.uint32).reshape(-1, 3).copy()
    a, b, c = (positions[tris[:, k]] for k in range(3))
    wrong = (np.cross(b - a, c - a) * normals[tris[:, 0]]).sum(1) > 0
    tris[wrong] = tris[wrong][:, ::-1]
    return Part(material, positions, normals, np.asarray(uvs, np.float32), tris)


def quad(material: str, corners, uvs=((0, 0), (1, 0), (1, 1), (0, 1))) -> Part:
    """A flat four-sided face; `corners` go round it, clockwise as seen."""
    p = np.asarray(corners, np.float32)
    n = np.cross(p[2] - p[0], p[1] - p[0])
    n /= max(float(np.linalg.norm(n)), 1e-9)
    return part(material, p, np.repeat(n[None], 4, 0), uvs, [[0, 1, 2], [0, 2, 3]])


def join(parts: list[Part]) -> list[Part]:
    """Parts with the same material put together."""
    groups: dict[str, list[Part]] = {}
    for p in parts:
        groups.setdefault(p.material, []).append(p)
    out = []
    for key, rows in groups.items():
        starts = np.cumsum([0] + [len(r.positions) for r in rows[:-1]])
        out.append(Part(key, *(np.concatenate([getattr(r, k) for r in rows])
                               for k in ("positions", "normals", "uvs")),
                        np.concatenate([r.tris + s for r, s in zip(rows, starts)]).astype(np.uint32)))
    return out


def moved(p: Part, m: np.ndarray, uv_scale=(1, 1), uv_shift=(0, 0)) -> Part:
    normals = p.normals @ np.linalg.inv(m[:3, :3]).T
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-9)
    return part(p.material, p.positions @ m[:3, :3] + m[3, :3], normals,
                p.uvs * np.array(uv_scale, np.float32) + np.array(uv_shift, np.float32), p.tris)


def box(material: str, size=(100, 100, 100), centre=(0, 0, 0), tile: float = 0.0,
        faces: str = "+x-x+y-y+z-z") -> Part:
    """A box. With `tile`, its picture repeats every `tile` cm."""
    s, out = np.array(size, float) / 2, []
    for at in range(0, len(faces), 2):
        sign, axis = (1 if faces[at] == "+" else -1), "xyz".index(faces[at + 1])
        n = np.zeros(3)
        n[axis] = sign
        up = np.array([0, 0, 1.0]) if axis != 2 else np.array([0, 1.0, 0])
        right = np.cross(n, up)
        w, h = abs(right @ s), abs(up @ s)
        c = n * s[axis]
        corners = [c - right * w + up * h, c + right * w + up * h,
                   c + right * w - up * h, c - right * w - up * h]
        u, v = (2 * w / tile, 2 * h / tile) if tile else (1, 1)
        out.append(part(material, np.array(corners) + centre, np.repeat(n[None], 4, 0),
                        [(0, 0), (u, 0), (u, v), (0, v)], [[0, 1, 2], [0, 2, 3]]))
    return join(out)[0]


def cylinder(material: str, radius: float, height: float, sides: int = 16,
             top_radius: float | None = None, base=(0, 0, 0), cap: bool = True) -> Part:
    top = radius if top_radius is None else top_radius
    a = np.linspace(0, 2 * np.pi, sides + 1)
    ring = np.stack([np.cos(a), np.sin(a), np.zeros_like(a)], 1)
    up = np.array([0, 0, 1.0])
    p = np.concatenate([ring * radius, ring * top + up * height])
    n = ring + up * (radius - top) / max(height, 1e-6)
    n = np.tile(n / np.linalg.norm(n, axis=1, keepdims=True), (2, 1))
    uv = np.concatenate([np.stack([a / (2 * np.pi), np.full_like(a, v)], 1) for v in (1, 0)])
    k = np.arange(sides)
    tris = np.concatenate([np.stack([k, k + 1, k + sides + 2], 1),
                           np.stack([k, k + sides + 2, k + sides + 1], 1)])
    out = [part(material, p + np.array(base), n, uv, tris)]
    if cap and top > 0:
        p = np.concatenate([ring * top + up * height, [up * height]])
        out.append(part(material, p + np.array(base), np.repeat(up[None], len(p), 0),
                        p[:, :2] / (2 * top) + 0.5, np.stack([k, k + 1, np.full(sides, sides + 1)], 1)))
    return join(out)[0]


def sphere(material: str, radius: float, centre=(0, 0, 0), rings: int = 16,
           inside: bool = False) -> Part:
    v, u = np.meshgrid(np.linspace(0, 1, rings + 1), np.linspace(0, 1, 2 * rings + 1), indexing="ij")
    t, f = v * np.pi, u * 2 * np.pi
    n = np.stack([np.sin(t) * np.cos(f), np.sin(t) * np.sin(f), np.cos(t)], -1).reshape(-1, 3)
    w = 2 * rings + 1
    i, j = (k.ravel() for k in np.meshgrid(np.arange(rings), np.arange(w - 1), indexing="ij"))
    q = i * w + j
    tris = np.concatenate([np.stack([q, q + 1, q + w + 1], 1), np.stack([q, q + w + 1, q + w], 1)])
    p = n * radius
    flat = np.linalg.norm(np.cross(p[tris[:, 1]] - p[tris[:, 0]], p[tris[:, 2]] - p[tris[:, 0]]), axis=1)
    return part(material, p + np.array(centre), -n if inside else n,
                np.stack([u.ravel(), v.ravel()], 1), tris[flat > 1e-6])


def both_sides(p: Part) -> Part:
    return join([p, Part(p.material, p.positions, -p.normals, p.uvs, p.tris[:, ::-1])])[0]


# --------------------------------------------------------------------------
# pictures
# --------------------------------------------------------------------------

def flat_picture(colour, size: int = 8) -> Image.Image:
    mode = "RGBA" if len(colour) == 4 else "RGB"
    return Image.new(mode, (size, size), tuple(int(round(min(max(c, 0), 1) * 255)) for c in colour))


def _shrunk(image: Image.Image, limit: int) -> Image.Image:
    if max(image.size) <= limit:
        return image
    k = limit / max(image.size)
    return image.resize((max(1, round(image.width * k)), max(1, round(image.height * k))), Image.BOX)


def _tinted(image: Image.Image, tint) -> Image.Image:
    """The picture times a linear colour."""
    tint = [max(float(t), 0.0) for t in list(tint)[:3]]
    if all(abs(t - 1) < 0.02 for t in tint):
        return image
    ramp = pg2look.to_linear(np.arange(256, dtype=np.float32) / 255)
    bands = list(image.split())
    for k, t in enumerate(tint):
        table = np.clip(pg2look.to_srgb(np.clip(ramp * t, 0, 1)) * 255 + 0.5, 0, 255)
        bands[k] = bands[k].point(table.astype(int).tolist())
    return Image.merge(image.mode, bands)


# --------------------------------------------------------------------------
# reading a game's materials
# --------------------------------------------------------------------------

COLOURS = ("Diffuse", "(RGB)Diffuse (A)Mask", "Difuse + Alpha", "DiffuseTexture",
           "Diffuse Texture", "Skybox texture", "Difusse / Opacity", "BaseColor", "Texture")
NORMALS = ("Normal", "Normals", "NormalTexture", "Normal Map")
MARS = ("MARS_Mask", "Mars", "MARS", "PackedTexture", "MARS Map", "MAR")
GLOWS = ("Emissive", "Map Emissive", "Emissive Map")
TINTS = ("Diffuse Tint", "Tint", "Default_Tint")
_LEAF = ("leaves", "leaf", "branches", "fronds", "palm", "plant", "vegetation", "bush", "tree",
         "mask", "fence", "wire", "grass", "net")
_NOT_COLOUR = ("_n", "_mars", "_nm", "_normal", "_e", "_m", "_mask", "noise", "cubemap", "_ref", "hdr")


@dataclass
class _Raw:
    """A material as a game stores it."""
    family: str = ""
    params: dict = field(default_factory=dict)
    textures: dict = field(default_factory=dict)        # parameter -> key for `picture`
    switches: dict = field(default_factory=dict)
    blend: str = ""
    unlit: bool = False
    two_sided: bool = False
    loose: list = field(default_factory=list)           # textures a base material uses


def _first(table: dict, names):
    return next((table[n] for n in names if table.get(n)), None)


class _Source:
    """What both readers share: turning `_Raw` materials into finished ones."""
    game = 0

    def __init__(self):
        self._pictures: dict[str, Image.Image | None] = {}
        self._raws: dict[str, _Raw] = {}

    def picture(self, key: str) -> Image.Image | None:
        if key not in self._pictures:
            try:
                image = self._decode(key)
                # Decoded pictures stay in memory while a court is read.
                self._pictures[key] = _shrunk(image, NEAR_SHEET)
            except (KeyError, ValueError, IndexError, struct.error, OSError):
                self._pictures[key] = None
        return self._pictures[key]

    def raw(self, asset: str) -> _Raw:
        if asset not in self._raws:
            try:
                self._raws[asset] = self._read(asset)
            except (KeyError, ValueError, IndexError, struct.error, OSError):
                self._raws[asset] = _Raw(asset.rsplit("/", 1)[-1])
        return self._raws[asset]

    def tiling(self, raw: _Raw) -> tuple[float, float]:
        for name in ("DiffTile", "Tile"):
            value = raw.params.get(name)
            if isinstance(value, (int, float)) and value > 0 and \
                    (name == "Tile" or raw.switches.get("Use DiffTile", self.game == 2 and
                                                        raw.family == "Standard_Old")):
                return float(value), float(value)
        u, v = (raw.params.get(n, 1.0) for n in ("Tilling Hor.", "Tilling Ver"))
        return (float(u or 1), float(v or 1))

    def material(self, asset: str, limit: int) -> Material | None:
        """None for something that cannot be shown: a light beam, a shine."""
        raw = self.raw(asset)
        name = f"{raw.family} {asset.rsplit('/', 1)[-1]}".lower()
        see_through = "Translucent" in raw.blend or "Additive" in raw.blend or "Modulate" in raw.blend
        key = _first(raw.textures, COLOURS)
        if key is None:
            loose = [t for t in raw.loose if not t.lower().removesuffix(".uasset").endswith(_NOT_COLOUR)
                     and not any(w in t.lower() for w in ("cubemap", "noise", "hdr"))]
            key = next((t for t in loose if t.lower().removesuffix(".uasset").endswith(
                ("_d", "_diff", "_diffuse", "_bc", "_basecolor", "_albedo"))), loose[0] if loose else None)
        image = self.picture(key) if key else None
        glassy = "glass" in name or "testtrans" in name
        if see_through and not glassy:
            return None
        if glassy and (see_through or image is None):
            return Material(SOLID, flat_picture((0.16, 0.2, 0.24)), None, flat_picture((0.3, 1, 0.12)))

        tint = _first(raw.params, TINTS) if raw.switches.get("Use Diffuse Tint", True) else None
        if image is None:
            colour = next((v for v in (raw.params.get("Color"), raw.params.get("Tint"))
                           if isinstance(v, tuple)), (0.35, 0.35, 0.35))
            image = flat_picture(pg2look.to_srgb(np.clip(np.array(colour[:3], np.float32), 0, 1)))
        elif isinstance(tint, tuple):
            image = _tinted(image, tint)
        if isinstance(raw.params.get("Color"), tuple) and "car_color" in raw.family:
            image = self._painted_car(image, raw.params["Color"])
        image = _shrunk(image, limit)

        cut = "Masked" in raw.blend or (not raw.blend and any(w in name for w in _LEAF))
        if cut:
            alpha = image.getchannel("A") if image.mode == "RGBA" else None
            cut = alpha is not None and alpha.getextrema()[0] < 128 < alpha.getextrema()[1]
        if not cut:
            image = image.convert("RGB")
        if raw.unlit or "unlit" in name or "sky" in name:
            return Material(UNLIT_CUTOUT if cut else UNLIT, image)

        small = max(limit // 2, 256)
        out = Material(CUTOUT if cut else SOLID, image)
        if raw.switches.get("Use Normal Map", raw.family not in ("Standard", "Standard_Old")):
            normal = self.picture(_first(raw.textures, NORMALS) or "")
            out.normal = _shrunk(normal, limit).convert("RGB") if normal else None
        out.mars = self._mars(raw, small)
        if raw.switches.get("Emissive Map", False) or raw.switches.get("Use Emissive Map") \
                or raw.switches.get("Use Map Emissive"):
            glow = self.picture(_first(raw.textures, GLOWS) or "")
            if glow is not None:
                out.glow = _shrunk(glow, limit).convert("RGB")
                strength = raw.params.get("Emissive Color")
                out.glow_colour = strength if isinstance(strength, tuple) else (1.0, 1.0, 1.0, 1.0)
        return out

    @staticmethod
    def _painted_car(image: Image.Image, colour) -> Image.Image:
        """Car paint: the colour shows where the picture's alpha is dark."""
        if image.mode != "RGBA":
            return _tinted(image, colour)
        plain = image.convert("RGB")
        return Image.composite(plain, _tinted(plain, colour), image.getchannel("A"))

    def _mars(self, raw: _Raw, limit: int) -> Image.Image:
        """Metal, occlusion and roughness as they come out after the settings."""
        direct = raw.params.get("MARS_Direct_Value") or raw.params.get("MARS Direct value")
        direct = list(direct) if isinstance(direct, tuple) else [0.0, 1.0, 0.7, 0.5]
        sheet = self.picture(_first(raw.textures, MARS) or "") \
            if raw.switches.get("Use MARS Mask", raw.switches.get("Use Mars Map", True)) else None
        if sheet is None:
            return flat_picture((direct[0], 1.0, direct[2]))
        bands = list(_shrunk(sheet, limit).convert("RGB").split())
        for k, name in enumerate(("Metallic", "AO", "Roughness")):
            low, high = (raw.params.get(f"{end} {name}") for end in ("Min", "Max"))
            if raw.switches.get(f"MARS_Force_{name}"):
                bands[k] = Image.new("L", bands[k].size, int(min(max(direct[k], 0), 1) * 255))
            elif raw.switches.get(f"MARS_Mask2Range_{name}"):
                low = float(low) if isinstance(low, (int, float)) else 0.0
                high = float(high) if isinstance(high, (int, float)) else 1.0
                bands[k] = bands[k].point([int(min(max(low + (high - low) * v / 255, 0), 1) * 255)
                                           for v in range(256)])
        return Image.merge("RGB", bands)


def _base_material(props: dict, raw: _Raw) -> None:
    raw.blend = raw.blend or str(props.get("BlendMode") or "BLEND_Opaque")
    raw.unlit = raw.unlit or "Unlit" in str(props.get("ShadingModel") or "")
    raw.two_sided = raw.two_sided or bool(props.get("TwoSided"))


def _overrides(value, raw: _Raw) -> None:
    fields = {f.name: f.value for f in value or []}
    if fields.get("bOverride_BlendMode", "BlendMode" in fields):
        raw.blend = raw.blend or str(fields.get("BlendMode") or "")
    raw.two_sided = raw.two_sided or bool(fields.get("TwoSided"))


class PG1Source(_Source):
    """`read` gives a package's bytes by its pak path."""
    game = 1

    def __init__(self, read, names):
        super().__init__()
        self._bytes, self._names = read, {n.lower(): n for n in names}

    def bytes_of(self, path: str, ext: str = ".uasset") -> bytes:
        """The package at "/Game/Dir/Name"."""
        full = pg1look.ROOT + path.removeprefix("/Game/") + ext if path.startswith("/Game/") else path
        return self._bytes(self._names[full.lower()])

    def bytes_of_file(self, name: str) -> bytes:
        return self._bytes(self._names[name.lower()])

    def map(self, path: str) -> bytes:
        return self.bytes_of(path, ".umap")

    def streamed(self, data) -> list[str]:
        return courtmap.streamed_pg1(data)

    def properties(self, scene: Scene, export: int) -> dict:
        view = scene.__dict__.setdefault("_view", _live_view(scene.pkg))
        return {p.name: p.value for p in pg2pkg._read_props(
            pg2pkg._Reader(view, scene.io.blob(export)))}

    def mesh(self, path: str):
        return mesh.parse_mesh(self.bytes_of(path), path)

    def _decode(self, key: str) -> Image.Image:
        return uasset.decode_texture(self.bytes_of(key))

    def _shipped(self, asset: str) -> str:
        """`asset`, or the numbered one beside it if the game ships without it.

        PG1's palms in Las Vegas and Venice Beach name a leaf material that is
        not in its pak, while "palm_Leafs_2" to "palm_Leafs_4" are.
        """
        full = pg1look.ROOT + asset.removeprefix("/Game/")
        if f"{full}.uasset".lower() in self._names:
            return asset
        return next((f"{asset}_{k}" for k in range(2, 10) if f"{full}_{k}.uasset".lower() in self._names), asset)

    def _read(self, asset: str) -> _Raw:
        asset = self._shipped(asset)
        found = pg1look.read_material(lambda p: self._bytes(self._names[p.lower()]), asset)
        raw = _Raw(found.family, found.params, dict(found.textures))
        path = asset
        for _ in range(8):
            view = crossanim.PG1View(self.bytes_of(path))
            at = next((i for i in range(len(view.exports))
                       if view.class_of(i) in ("Material", "MaterialInstanceConstant")), 0)
            props = {p.name: p.value for p in pg2pkg._read_props(
                pg2pkg._Reader(view, view.payload(at)))}
            if view.class_of(at) == "Material":
                _base_material(props, raw)
                raw.loose = _texture_imports(view)
                break
            _overrides(props.get("BasePropertyOverrides"), raw)
            if props.get("bHasStaticPermutationResource"):
                raw.switches = {**pg1_switches(view.package, at), **raw.switches}
            parent = props.get("Parent")
            if not parent or not parent.index:
                break
            path = view.object_path(parent.index).split(".", 1)[0]
            if not path.startswith("/Game/"):
                break
        return raw


def _live_view(package):
    view = crossanim.PG1View.__new__(crossanim.PG1View)
    view.package = package
    return view


def pg1_switches(package: upackage.Package, export: int = 0) -> dict[str, bool]:
    """The static switches a PG1 instance was cooked with.

    They follow the properties: a count, then name, value, override and guid.
    """
    names, blob = package.name_list(), package.export_blobs[export]
    at = _end_of_properties(blob, names, walk_properties(blob, names, 0))
    count = struct.unpack_from("<i", blob, at)[0]
    if not 0 <= count <= 64 or at + 4 + 32 * count > len(blob):
        return {}
    out = {}
    for k in range(count):
        index, _number, value, _own = struct.unpack_from("<4i", blob, at + 4 + 32 * k)
        if 0 <= index < len(names):
            out[names[index]] = bool(value)
    return out


def _texture_imports(view) -> list[str]:
    out = []
    for k, entry in enumerate(view.imports):
        if view.text(entry.class_name) == "Texture2D":
            path = view.object_path(-k - 1).split(".", 1)[0]
            if path.startswith("/Game/"):
                out.append(path)
    return out


class PG2Source(_Source):
    game = 2

    def __init__(self, archive):
        super().__init__()
        self.archive = archive

    def _content(self, path: str) -> str:
        found = pg2mesh.content_path(self.archive, path if path.startswith("/Game/") else f"/Game/{path}")
        if not found:
            raise KeyError(path)
        return found

    def map(self, path: str) -> tuple[bytes, bytes]:
        lookup = self.archive.__dict__.setdefault(
            "_map_paths", {n.lower(): n for n in self.archive.files if n.endswith((".umap", ".uexp"))})
        rel = path.removeprefix("/Game/").lower()
        return tuple(self.archive.read_file(lookup[rel + e]) for e in (".umap", ".uexp"))

    def streamed(self, data) -> list[str]:
        return courtmap.streamed_pg2(data)

    def properties(self, scene: Scene, export: int) -> dict:
        return {p.name: p.value for p in pg2pkg._read_props(
            pg2pkg._Reader(scene.pkg, scene.io.blob(export)))}

    def mesh(self, path: str):
        return pg2mesh.load_mesh(self.archive, self._content(path))

    def _decode(self, key: str) -> Image.Image:
        content = self._content(key)
        pkg = pg2look.package(self.archive, content)
        bulk = self.archive.read_file(content + ".ubulk") \
            if content + ".ubulk" in self.archive.files else b""
        return pg2tex.decode(pkg, bulk)

    def _read(self, asset: str) -> _Raw:
        content = self._content(asset)
        found = pg2look.read_material(self.archive, content)
        raw = _Raw(found.family, found.params,
                   {k: v for k, v in found.params.items() if isinstance(v, str) and v},
                   found.switches)
        for _ in range(8):
            pkg = pg2look.package(self.archive, content)
            at = next((i for i in range(len(pkg.exports))
                       if pkg.class_of(i) in ("Material", "MaterialInstanceConstant")), 0)
            props = {p.name: p.value for p in pkg.properties(at).items}
            if pkg.class_of(at) == "Material":
                _base_material(props, raw)
                raw.loose = _texture_imports(pkg)
                break
            _overrides(props.get("BasePropertyOverrides"), raw)
            parent = props.get("Parent")
            if not parent or not parent.index:
                break
            try:
                content = self._content(pkg.object_path(parent.index).split(".", 1)[0])
            except KeyError:
                break                           # the engine's own material: what was read so far stands
        return raw


# --------------------------------------------------------------------------
# reading a court
# --------------------------------------------------------------------------

_SKIP_MAPS = ("/Game/Maps/Common/", "/Game/UI/")
_SKIP_ACTORS = ("Basket", "Ball", "Trigger", "Volume", "Scoreboard", "PossessionTimer", "Camera",
                "AIArea", "ArenaEditorMesh")
_ENGINE = {"Cube": lambda m: box(m), "Sphere": lambda m: sphere(m, 50),
           "Cylinder": lambda m: cylinder(m, 50, 100, 32, base=(0, 0, -50)),
           "Cone": lambda m: cylinder(m, 50, 100, 32, 0.0, base=(0, 0, -50)),
           "Plane": lambda m: quad(m, [(-50, -50, 0), (50, -50, 0), (50, 50, 0), (-50, 50, 0)])}


def _world(source: _Source, scene: Scene, export: int, cache: dict) -> np.ndarray:
    """Where a component stands, through whatever it is attached to."""
    if export in cache:
        return cache[export]
    cache[export] = np.eye(4)                   # a loop would end here
    props = source.properties(scene, export)
    place = [tuple(props[k].values) if hasattr(props.get(k), "values") else d for k, d in (
        ("RelativeLocation", (0, 0, 0)), ("RelativeRotation", (0, 0, 0)), ("RelativeScale3D", (1, 1, 1)))]
    here = matrix(*place)
    above = props.get("AttachParent")
    if above is not None and above.index > 0:
        here = here @ _world(source, scene, above.index - 1, cache)
    cache[export] = here
    return here


FANS = ("Std_NBCrowdSpawnPoint_BP_C", "NB2CrowdCharacter", "NBCrowdCustomCharacter")


def root_of(scene: Scene, actor: int) -> int | None:
    """The export number of an actor's root component."""
    blob = scene.io.blob(actor - 1)
    for p in scene._props(actor - 1):
        if p.name == "RootComponent" and p.type == "ObjectProperty":
            root = struct.unpack_from("<i", blob, p.value_at)[0]
            return root - 1 if root > 0 else None
    return None


def fans(scene: Scene) -> list[tuple[int, int]]:
    """(actor, root component) of everyone in the crowd."""
    rows = [(a, root_of(scene, a)) for a in scene.actors()
            if a > 0 and scene.io.class_of(a - 1) in FANS]
    return [(a, r) for a, r in rows if r is not None]


class _Reader:
    def __init__(self, source: _Source, progress=None):
        self.source, self.design = source, Design()
        self.keys: dict[tuple, str | None] = {}
        self.shapes: dict[tuple, str | None] = {}
        self.progress = progress or (lambda done, total, text: None)
        self.figures = 0

    def material(self, asset: str, near: bool) -> str | None:
        key = (asset, near)
        if key not in self.keys:
            made = self.source.material(asset, NEAR_SHEET if near else FAR_SHEET) if asset else \
                Material(SOLID, flat_picture((0.5, 0.5, 0.5)))
            name = None
            if made is not None:
                name = f"M{len(self.design.materials):03d}"
                self.design.materials[name] = made
            self.keys[key] = name
        return self.keys[key]

    def shape(self, path: str, overrides: list[str], near: bool) -> str | None:
        key = (path.lower(), tuple(overrides), near)
        if key in self.shapes:
            return self.shapes[key]
        self.shapes[key] = None
        parts = self._engine(path, overrides, near) if path.startswith("/Engine/") \
            else self._parts(path, overrides, near)
        if parts:
            name = f"S{len(self.design.shapes):03d}"
            self.design.shapes[name] = join(parts)
            self.shapes[key] = name
        return self.shapes[key]

    def _engine(self, path, overrides, near) -> list[Part]:
        make = _ENGINE.get(path.rsplit("/", 1)[-1])
        key = self.material(overrides[0] if overrides else "", near) if make else None
        return [make(key)] if key else []

    def _parts(self, path: str, overrides: list[str], near: bool) -> list[Part]:
        try:
            asset = self.source.mesh(path)
        except (KeyError, ValueError, IndexError, struct.error):
            self.design.notes.append(f"{path.rsplit('/', 1)[-1]} could not be read")
            return []
        lod, out = asset.lod, []
        if not lod.uvs:
            return []
        for section in lod.drawn_sections:
            slot = section.material_index
            path_of = overrides[slot] if slot < len(overrides) and overrides[slot] else \
                (asset.materials[slot].asset if slot < len(asset.materials) else "")
            key = self.material(path_of, near)
            tris = lod.indices[section.first_triangle:section.first_triangle + section.num_triangles]
            if key is None or not len(tris):
                continue
            used, flat = np.unique(tris, return_inverse=True)
            raw = self.source.raw(path_of) if path_of else _Raw()
            piece = Part(key, lod.positions[used].astype(np.float32), lod.normals[used].astype(np.float32),
                         lod.uvs[0][used].astype(np.float32) * np.array(self.source.tiling(raw), np.float32),
                         flat.reshape(-1, 3).astype(np.uint32))
            out.append(both_sides(piece) if raw.two_sided else piece)
        return out

    def decal(self, scene: Scene, export: int, cache: dict) -> None:
        """A picture projected on the floor becomes a thin sheet on it."""
        props = self.source.properties(scene, export)
        asset = props.get("DecalMaterial")
        if not asset or not asset.index:
            return
        m = _world(self.source, scene, export, cache)
        forward = m[0, :3] / max(np.linalg.norm(m[0, :3]), 1e-9)
        x, y, z = m[3, :3]
        if -forward[2] < _DOWN or abs(z) > 120 or abs(x) > NEAR[0] or abs(y) > NEAR[1]:
            return
        size = props.get("DecalSize")
        size = tuple(size.values) if hasattr(size, "values") else (128.0, 256.0, 256.0)
        path = scene.io.path(asset.index)
        raw = self.source.raw(path)
        raw.blend, raw.unlit = "BLEND_Masked", False
        key = self.material(path, True)
        if key is None or self.design.materials[key].kind != CUTOUT:
            return
        corner = [np.array([0, sy * size[1], sz * size[2], 1]) @ m
                  for sy, sz in ((-1, -1), (-1, 1), (1, 1), (1, -1))]
        lift = 0.6 + 0.02 * len(self.design.things) % 0.4
        points = [(c[0], c[1], lift) for c in corner]
        n = np.repeat(np.array([[0, 0, 1.0]]), 4, 0)
        name = f"S{len(self.design.shapes):03d}"
        self.design.shapes[name] = [part(key, points, n, [(0, 0), (1, 0), (1, 1), (0, 1)],
                                         [[0, 1, 2], [0, 2, 3]])]
        self.design.things.append(Thing(name, shadow=False))

    def court(self, main: str) -> Design:
        data = self.source.map(main)
        maps = [main] + [m for m in self.source.streamed(data) if not m.startswith(_SKIP_MAPS)
                         and not m.lower().endswith(("_cinematic", "_collision", "_logic", "_sound"))]
        for number, path in enumerate(maps):
            try:
                scene = Scene(self.source.map(path))
            except (KeyError, ValueError):
                self.design.notes.append(f"{path.rsplit('/', 1)[-1]} could not be read")
                continue
            self._scene(scene, number, len(maps))
        for path in self.source.streamed(data):
            if path.lower().endswith("_cinematic") and not path.startswith(_SKIP_MAPS):
                try:
                    self._crowd(Scene(self.source.map(path)))
                except (KeyError, ValueError):
                    pass
        if self.figures:
            self.design.notes.append(f"{self.figures} animated figures left behind")
        return self.design

    def _scene(self, scene: Scene, number: int, total: int) -> None:
        cache: dict[int, np.ndarray] = {}
        self._crowd(scene)
        rows = scene.meshes()
        for k, row in enumerate(rows):
            self.progress(number * 1000 + 1000 * k // max(len(rows), 1), total * 1000, "Reading")
            if not row.mesh or row.hidden:
                continue
            outer = scene.pkg.exports[row.component].outer_index
            actor = scene.io.class_of(outer - 1) if outer > 0 else ""
            if any(w in actor for w in _SKIP_ACTORS):
                continue
            props = self.source.properties(scene, row.component)
            if props.get("bHiddenInGame") or (
                    outer > 0 and self.source.properties(scene, outer - 1).get("bHidden")):
                continue
            place = _world(self.source, scene, row.component, cache)
            near = abs(place[3, 0]) < NEAR[0] and abs(place[3, 1]) < NEAR[1] and place[3, 2] < 1500
            shape = self.shape(row.mesh, row.materials, near)
            if shape is None:
                continue
            kinds = {self.design.materials[p.material].kind for p in self.design.shapes[shape]}
            self.design.things.append(Thing(shape, *unmatrix(place),
                                            shadow=props.get("CastShadow", True) is not False
                                            and not kinds <= {UNLIT, UNLIT_CUTOUT}))
        for i in range(len(scene.pkg.exports)):
            kind = scene.io.class_of(i)
            if kind == "DecalComponent":
                self.decal(scene, i, cache)
            elif kind.endswith("LightComponent"):
                self._light(kind, self.source.properties(scene, i), _world(self.source, scene, i, cache))
            elif kind == "Landscape":
                self._ground(self.source.properties(scene, i), scene)
            elif kind == "SkeletalMeshActor":
                self.figures += 1

    def _crowd(self, scene: Scene) -> None:
        for actor, root in fans(scene):
            place = _world(self.source, scene, root, {})
            self.design.crowd.append((*place[3, :3].tolist(), unmatrix(place)[1][1]))

    def _ground(self, props: dict, scene: Scene, half: float = 9000.0, tile: float = 500.0) -> None:
        """Flat ground just under the court in place of a landscape."""
        asset = props.get("LandscapeMaterial")
        key = self.material(scene.io.path(asset.index) if asset and asset.index else "", False)
        if key is None:
            return
        self.design.shapes["Ground"] = [quad(
            key, [(-half, half, -4), (half, half, -4), (half, -half, -4), (-half, -half, -4)],
            [(0, 0), (2 * half / tile, 0), (2 * half / tile, 2 * half / tile), (0, 2 * half / tile)])]
        self.design.things.append(Thing("Ground", shadow=False))

    def _light(self, kind: str, props: dict, place: np.ndarray) -> None:
        if props.get("bVisible") is False or props.get("bAffectsWorld") is False:
            return
        colour = props.get("LightColor")
        colour = tuple(colour.values)[:3] if hasattr(colour, "values") else (255, 255, 255)
        if hasattr(props.get("LightColor"), "values"):
            colour = colour[::-1]                       # stored blue first
        power = props.get("Intensity")
        sun, sky, lamp = SUN[self.source.game], SKY[self.source.game], LAMP[self.source.game]
        out = self.design.sky
        if kind == "DirectionalLightComponent":
            out.rotation, out.colour = unmatrix(place)[1], colour
            out.strength = (3.1415 if power is None else power) / sun
        elif kind == "SkyLightComponent":
            out.sky_colour, out.sky_strength = colour, (1.0 if power is None else power) / sky
        else:
            power = 5000.0 if power is None else power
            if props.get("bUseInverseSquaredFalloff") is False:
                power *= 400
            self.design.lamps.append(Lamp(tuple(place[3, :3].tolist()), colour, min(power / lamp, 8.0),
                                          float(props.get("AttenuationRadius") or 1000.0)))


# An ordinary court's sun, sky and lamp in each game's own numbers.
SUN = {1: 1.7, 2: 7.5}
SKY = {1: 0.4, 2: 1.6}
LAMP = {1: 5000.0, 2: 20000.0}


def with_stock(design: Design, source: _Source) -> Design:
    """A copy with the stock models as shapes of its own, to look at."""
    reader = _Reader(source)
    out = replace(design, materials=dict(design.materials), shapes=dict(design.shapes),
                  things=list(design.things), stock=[])
    made = {}
    for row in design.stock:
        if row.name not in made:
            shape = reader.shape(STOCK[row.name][source.game],
                                 stock_look(row.name, source.game), False)
            made[row.name] = None
            if shape:
                made[row.name] = f"stock {row.name}"
                parts = reader.design.shapes[shape]
                out.shapes[made[row.name]] = [replace(p, material=f"stock {p.material}") for p in parts]
                for part_ in parts:
                    out.materials[f"stock {part_.material}"] = reader.design.materials[part_.material]
        if made[row.name]:
            out.things.append(Thing(made[row.name], row.location, (0, row.yaw, 0)))
    return out


def read(source: _Source, main: str, progress=None) -> Design:
    """The court whose main map is `main` ("/Game/Maps/X/X_Main")."""
    return _Reader(source, progress).court(main)
