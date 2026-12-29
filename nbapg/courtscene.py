"""The objects placed in a court's map: list, move, hide, add and re-skin them.

A placed mesh is two exports: a `StaticMeshActor` and the `StaticMeshComponent`
that holds the mesh, its place and its material overrides. The level's own
export ends its properties with a zero and then the plain list of its actors:
int32 count, then one package index each. Both games store it the same way, so
one class serves both; only reading and writing the package differs.

A copy is made movable, because the light baked for its original would be wrong
for it, and a movable object is lit as the game runs.
"""

from __future__ import annotations

import copy
import math
import struct
from dataclasses import dataclass, field

from . import pg2pkg, roster, upackage

ACTOR, COMPONENT = "StaticMeshActor", "StaticMeshComponent"
LOCATION, ROTATION, SCALE = "RelativeLocation", "RelativeRotation", "RelativeScale3D"
_VECTORS = {LOCATION: "Vector", ROTATION: "Rotator", SCALE: "Vector"}
MOVABLE = "EComponentMobility::Movable"


class SceneError(ValueError):
    pass


@dataclass
class Placed:
    """One mesh standing in the court. `actor` is 0 for a part of a blueprint."""
    component: int                       # export number, from 0
    actor: int                           # package index of its actor
    mesh: str                            # "/Game/Dir/Mesh"
    location: tuple = (0.0, 0.0, 0.0)
    rotation: tuple = (0.0, 0.0, 0.0)    # pitch, yaw, roll in degrees
    scale: tuple = (1.0, 1.0, 1.0)
    materials: list[str] = field(default_factory=list)
    hidden: bool = False


# --------------------------------------------------------------------------
# the two package formats behind one small interface
# --------------------------------------------------------------------------

def _fname(pkg, text: str) -> bytes:
    return struct.pack("<ii", *pkg.fname(text))


class _PG1:
    def __init__(self, data: bytes):
        self.pkg = upackage.read_package(data)

    def class_of(self, i: int) -> str:
        entry = self.pkg.import_at(self.pkg.exports[i].class_index)
        return self.pkg.name_text(entry.object_name[0]) if entry else ""

    def blob(self, i: int) -> bytes:
        return self.pkg.export_blobs[i]

    def put(self, i: int, data: bytes) -> None:
        self.pkg.set_export_blob(i, data)

    def path(self, index: int) -> str:
        entry = self.pkg.import_at(index)
        if entry is None:
            return ""
        name, number = (self.pkg.import_at(entry.outer_index) or entry).object_name
        text = self.pkg.name_text(name)
        return f"{text}_{number - 1}" if number else text      # "Bench_2" is "Bench", 3

    def reference(self, export: int, path: str, kind: str) -> int:
        outer = self.pkg.add_import("/Script/CoreUObject", "Package", 0, path)
        return self.pkg.add_import("/Script/Engine", kind, outer, path.rsplit("/", 1)[-1])

    def duplicate(self, i: int) -> int:
        pkg = self.pkg
        entry = copy.copy(pkg.exports[i])
        # Payloads are laid out by old offset, so a new one goes last.
        entry.serial_offset = max(e.serial_offset for e in pkg.exports) + 1
        at = self._depends_end()
        pkg.extra = pkg.extra[:at] + struct.pack("<i", 0) + pkg.extra[at:]
        for key in ("string_asset_offset", "asset_registry_offset", "thumbnail_offset",
                    "gatherable_offset", "world_tile_offset", "preload_offset"):
            self._shift(key, at)
        pkg.values["total_header_size"] += 4
        pkg.values["bulk_data_start_offset"] += 4
        pkg.exports.append(entry)
        pkg.export_blobs.append(pkg.export_blobs[i])
        return len(pkg.exports) - 1

    def _extra_start(self) -> int:
        v = self.pkg.values
        return v["export_offset"] + v["export_count"] * upackage.EXPORT_ENTRY_SIZE

    def _depends_end(self) -> int:
        """Where the depends map ends inside `extra`: one array per export."""
        pkg = self.pkg
        # Cooked maps leave the offset at 0; the table still follows the exports.
        given = pkg.values["depends_offset"]
        at = given - self._extra_start() if given else 0
        for _ in pkg.exports:
            count = struct.unpack_from("<i", pkg.extra, at)[0]
            if not 0 <= count < 1 << 16:
                raise SceneError("the map's depends table could not be read")
            at += 4 + 4 * count
        return at

    def _shift(self, key: str, at: int) -> None:
        # These offsets are as read; `to_bytes` maps them by the old layout, so
        # the header is told it always held the inserted entry.
        v = self.pkg.values
        if v[key] >= self._extra_start() + at:
            v[key] += 4

    def rename(self, i: int, text: str) -> None:
        self.pkg.exports[i].object_name = self.pkg.fname(text)

    def depend(self, export: int, target: int) -> None:
        pass

    def write(self):
        return self.pkg.to_bytes()


class _PG2:
    def __init__(self, pair: tuple[bytes, bytes]):
        self.pkg = pg2pkg.Package.from_parts(*pair)

    def class_of(self, i: int) -> str:
        return self.pkg.class_of(i)

    def blob(self, i: int) -> bytes:
        return self.pkg.payload(i)

    def put(self, i: int, data: bytes) -> None:
        self.pkg.set_raw_payload(i, data, [])

    def path(self, index: int) -> str:
        return self.pkg.object_path(index).split(".", 1)[0] if index < 0 else ""

    def reference(self, export: int, path: str, kind: str) -> int:
        ref = self.pkg.import_object(path, kind)
        self.pkg.add_dependency(export, ref)
        return ref

    def duplicate(self, i: int) -> int:
        pkg = self.pkg
        entry = copy.deepcopy(pkg.exports[i])
        pkg.exports.append(entry)
        pkg._payloads.append(pkg._payloads[i])
        pkg._base.append(-1)                       # never at its original address
        pkg._fixups[len(pkg.exports) - 1] = []
        # The depends map holds one zero per export, then the registry's zero.
        pkg._middle += struct.pack("<i", 0)
        return len(pkg.exports) - 1

    def rename(self, i: int, text: str) -> None:
        self.pkg.exports[i].object_name = self.pkg.fname(text)

    def depend(self, export: int, target: int) -> None:
        self.pkg.add_dependency(export, target)

    def write(self):
        return self.pkg.to_parts()


# --------------------------------------------------------------------------

class Scene:
    """`Scene(bytes)` for a PG1 map, `Scene((umap, uexp))` for a PG2 one."""

    def __init__(self, data):
        self.game = 2 if isinstance(data, tuple) else 1
        self.io = _PG2(data) if self.game == 2 else _PG1(data)
        self.pkg = self.io.pkg
        kinds = [self.io.class_of(i) for i in range(len(self.pkg.exports))]
        self.level = next((i for i, k in enumerate(kinds) if k == "Level"), -1)
        if self.level < 0:
            raise SceneError("the map has no level")
        self.actors()                              # check the layout up front

    # ------------------------------------------------------------ properties

    def _props(self, i: int) -> list[roster.Property]:
        props = roster.walk_properties(self.io.blob(i), self.pkg.name_list(), 0)
        if props is None:
            raise SceneError(f"object {i} could not be read")
        return props

    def _set(self, i: int, name: str, kind: str, value: bytes, extra: bytes = b"") -> None:
        """Write one top-level property, replacing or adding it."""
        blob, props = self.io.blob(i), self._props(i)
        tag = (_fname(self.pkg, name) + _fname(self.pkg, kind)
               + struct.pack("<ii", len(value), 0) + extra + b"\x00" + value)
        old = next((p for p in props if p.name == name), None)
        if old is not None:
            start, end = old.tag_at, old.value_at + old.size
        else:
            start = end = (props[-1].value_at + props[-1].size) if props else 0
        self.io.put(i, blob[:start] + tag + blob[end:])

    def _drop(self, i: int, name: str) -> None:
        blob = self.io.blob(i)
        for p in self._props(i):
            if p.name == name:
                self.io.put(i, blob[:p.tag_at] + blob[p.value_at + p.size:])
                return

    def _set_vector(self, i: int, name: str, value) -> None:
        value = [float(v) for v in value]
        if len(value) != 3 or not all(map(math.isfinite, value)):
            raise SceneError(f"{name} needs three numbers")
        self._set(i, name, "StructProperty", struct.pack("<3f", *value),
                  _fname(self.pkg, _VECTORS[name]) + bytes(16))

    def vector(self, i: int, name: str) -> tuple:
        """A place, turn or size of an object, by its property's name."""
        for p in self._props(i):
            if p.name == name:
                return struct.unpack_from("<3f", self.io.blob(i), p.value_at)
        return (1.0,) * 3 if name == SCALE else (0.0,) * 3

    def _set_bool(self, i: int, name: str, on: bool) -> None:
        # A bool lives in its tag and has no value bytes.
        self._set(i, name, "BoolProperty", b"", bytes([bool(on)]))

    def _set_enum(self, i: int, name: str, enum: str, value: str) -> None:
        self._set(i, name, "ByteProperty", _fname(self.pkg, value), _fname(self.pkg, enum))

    # ---------------------------------------------------------------- actors

    def _actor_list(self) -> tuple[int, list[int]]:
        blob, props = self.io.blob(self.level), self._props(self.level)
        at = props[-1].value_at + props[-1].size + 8 + 4      # "None", no guid
        count = struct.unpack_from("<i", blob, at)[0]
        if not 0 <= count <= 1 << 16 or at + 4 + 4 * count > len(blob):
            raise SceneError("the level's list of objects could not be read")
        return at, list(struct.unpack_from(f"<{count}i", blob, at + 4))

    def actors(self) -> list[int]:
        return self._actor_list()[1]

    def _put_actors(self, actors: list[int]) -> None:
        at, old = self._actor_list()
        blob = self.io.blob(self.level)
        self.io.put(self.level, blob[:at] + struct.pack(f"<{len(actors) + 1}i", len(actors),
                                                       *actors) + blob[at + 4 + 4 * len(old):])

    def meshes(self) -> list[Placed]:
        out = []
        listed = set(self.actors())
        for i in range(len(self.pkg.exports)):
            if self.io.class_of(i) != COMPONENT:
                continue
            blob, row = self.io.blob(i), Placed(i, 0, "")
            outer = self.pkg.exports[i].outer_index
            if outer > 0 and self.io.class_of(outer - 1) == ACTOR:
                row.actor = outer
                if outer not in listed:
                    continue                       # removed from the level
            for p in self._props(i):
                if p.name == "StaticMesh":
                    row.mesh = self.io.path(struct.unpack_from("<i", blob, p.value_at)[0])
                elif p.name in _VECTORS:
                    value = struct.unpack_from("<3f", blob, p.value_at)
                    setattr(row, {LOCATION: "location", ROTATION: "rotation",
                                  SCALE: "scale"}[p.name], value)
                elif p.name == "OverrideMaterials":
                    n = struct.unpack_from("<i", blob, p.value_at)[0]
                    row.materials = [self.io.path(r) for r in
                                     struct.unpack_from(f"<{n}i", blob, p.value_at + 4)]
                elif p.name == "bVisible":
                    row.hidden = not blob[p.value_at - 2]
            out.append(row)
        return out

    # --------------------------------------------------------------- editing

    def place(self, component: int, location=None, rotation=None, scale=None) -> None:
        for name, value in ((LOCATION, location), (ROTATION, rotation), (SCALE, scale)):
            if value is not None:
                self._set_vector(component, name, value)

    def set_mesh(self, component: int, mesh: str) -> None:
        ref = self.io.reference(component, mesh, "StaticMesh")
        self._set(component, "StaticMesh", "ObjectProperty", struct.pack("<i", ref))

    def set_materials(self, component: int, materials: list[str],
                      kind: str = "MaterialInstanceConstant") -> None:
        """One material path per slot; "" keeps the mesh's own."""
        if not any(materials):
            self._drop(component, "OverrideMaterials")
            return
        refs = [self.io.reference(component, m, kind) if m else 0 for m in materials]
        self._set(component, "OverrideMaterials", "ArrayProperty",
                  struct.pack(f"<{len(refs) + 1}i", len(refs), *refs),
                  _fname(self.pkg, "ObjectProperty"))

    def remove(self, actors) -> None:
        """Take actors out of the level. Their exports stay, unreferenced."""
        gone = set(actors)
        self._put_actors([0 if a in gone else a for a in self.actors()])

    def template(self) -> Placed:
        """A plain mesh actor of this map to copy."""
        for row in self.meshes():
            if row.actor:
                return row
        raise SceneError("the map has no placed mesh to copy")

    def copy_actor(self, actor: int, component: int) -> int:
        """A second `actor` with its `component`. Returns the component's export."""
        new = self.io.duplicate(actor - 1)
        part = self.io.duplicate(component)
        self.io.rename(new, f"CourtActor_N{new}")
        self.pkg.exports[part].outer_index = new + 1
        blob = bytearray(self.io.blob(new))
        for p in self._props(new):
            if p.type == "ObjectProperty" and \
                    struct.unpack_from("<i", blob, p.value_at)[0] == component + 1:
                struct.pack_into("<i", blob, p.value_at, part + 1)
        self.io.put(new, bytes(blob))
        if self.game == 2:
            for runs in self.pkg.exports[new].dependencies:
                runs[:] = [part + 1 if r == component + 1 else r for r in runs]
            for runs in self.pkg.exports[part].dependencies:
                runs[:] = [new + 1 if r == actor else r for r in runs]
            self.io.depend(self.level, new + 1)
        return part

    def add(self, mesh: str, location, rotation=(0, 0, 0), scale=(1, 1, 1),
            materials: list[str] = (), like: Placed | None = None,
            solid: bool = False, shadow: bool = True) -> int:
        """A new mesh in the court. Returns its component's export number."""
        like = like or self.template()
        component = self.copy_actor(like.actor, like.component)
        actor = self.pkg.exports[component].outer_index - 1
        self._drop(actor, "bHidden")
        self._strip_light(component)
        self.set_mesh(component, mesh)
        self.place(component, location, rotation, scale)
        self.set_materials(component, list(materials))
        self._set_enum(component, "Mobility", "EComponentMobility", MOVABLE)
        self._set_bool(component, "bVisible", True)
        self._set_bool(component, "bHiddenInGame", False)
        self._set_bool(component, "CastShadow", shadow)
        self._set_bool(component, "bReceivesDecals", False)
        for name in ("VisibilityId", "bOverrideLightMapRes", "OverriddenLightMapRes"):
            self._drop(component, name)
        if not solid:
            self._no_collision(component)
        self.show([actor + 1])
        return component

    def _no_collision(self, component: int) -> None:
        """Let players, the ball and the camera pass through."""
        name = lambda text: _fname(self.pkg, text)
        value = (name("CollisionProfileName") + name("NameProperty") + struct.pack("<ii", 8, 0)
                 + b"\x00" + name("NoCollision")
                 + name("CollisionEnabled") + name("ByteProperty") + struct.pack("<ii", 8, 0)
                 + name("ECollisionEnabled") + b"\x00" + name("ECollisionEnabled::NoCollision")
                 + name("None"))
        self._set(component, "BodyInstance", "StructProperty", value,
                  name("BodyInstance") + bytes(16))
        self._set_bool(component, "bCanEverAffectNavigation", False)

    # ----------------------------------------------------------------- light

    def lights(self) -> dict[str, list[tuple[int, int]]]:
        """{component class: [(actor, component)]} of the lights in the level."""
        listed, out = set(self.actors()), {}
        for i in range(len(self.pkg.exports)):
            kind, outer = self.io.class_of(i), self.pkg.exports[i].outer_index
            if kind.endswith("LightComponent") and outer in listed:
                out.setdefault(kind, []).append((outer, i))
        return out

    def set_light(self, component: int, strength: float, colour=(255, 255, 255), location=None,
                  rotation=None, radius: float | None = None, shadow: bool | None = None) -> None:
        """Set a light, and have the game work it out as it runs."""
        self._set(component, "Intensity", "FloatProperty", struct.pack("<f", strength))
        r, g, b = (min(max(int(v), 0), 255) for v in colour[:3])
        self._set(component, "LightColor", "StructProperty", bytes([b, g, r, 255]),
                  _fname(self.pkg, "Color") + bytes(16))
        self.place(component, location, rotation)
        if radius is not None:
            self._set(component, "AttenuationRadius", "FloatProperty", struct.pack("<f", radius))
        if shadow is not None:
            self._set_bool(component, "CastDynamicShadows", shadow)
        self._set_enum(component, "Mobility", "EComponentMobility", MOVABLE)

    def show(self, actors: list[int]) -> None:
        """List actors made with `copy_actor` in the level."""
        self._put_actors(self.actors() + actors)

    def _strip_light(self, component: int) -> None:
        """Forget the baked light: an empty LOD list after the properties."""
        blob, props = self.io.blob(component), self._props(component)
        end = (props[-1].value_at + props[-1].size if props else 0) + 8
        self.io.put(component, blob[:end] + struct.pack("<ii", 0, 0))

    def write(self):
        return self.io.write()
