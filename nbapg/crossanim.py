"""Player animations carried between NBA Playgrounds and NBA 2K Playgrounds 2.

Both games animate their players on `Body_Type_01_Skeleton`. PG2's copy has six
more bones (eyes and look-at helpers) after the 88 it shares with PG1, in the
same order and with the same parents, and the compressed motion of a cooked
AnimSequence has the same layout in both engines:

    tagged properties, "None", int32 0, skeleton guid, strip flags (2),
    int32 1, key / translation / rotation / scale format (4 x u8),
    track offsets, scale offsets, strip size, track -> bone map,
    float curves (tagged), [PG2: int32 uncompressed size],
    int32 size, motion bytes, int32 0

So the motion is copied, never resampled: a converted clip moves exactly as it
did in its own game. (451 of the 662 clips both games ship are byte-identical
in that part, which is how this was established.)

What does have to be translated:

* **Events.** A clip or montage carries notifies: ball release, rim hit, steps,
  sounds, trails. Their classes and enums were renamed (`NBCharacterAnimNotify`
  -> `NB2AnimNotify_CharacterEvent`), PG2 plays steps by surface where PG1 names
  a sound cue, and a few exist in one game only. Those are dropped, except the
  gameplay ones that have an older equivalent.
* **References** - sounds, particles, curves - are looked up by asset name in
  the other game.
* **Curves.** PG1 stores a curve's number beside its name (`PG1_CURVES`). PG2
  adds four curves saying how high the ball is and which hand holds it. They
  follow from the motion, so for a PG1 clip they are computed (`ball_curves`).

Packages are handled in a neutral form (`Draft`): objects with property trees
whose references are paths. `read_draft` makes one from either game,
`translate` moves it to the other side, `build` writes a package for it.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np

from . import pg2, pg2pkg, upackage
from .pg2pkg import Native, ObjectRef, Prop, Raw, StructArray

SKELETON = "/Game/Characters/Models/Bodies/Body_Type_01/Body_Type_01_Skeleton"
CLIP_DIR = "Characters/Animation/Body_Type_01/"
MONTAGE_DIR = "Characters/Blueprints/Body_Type_01/Montages/"
PG1_ROOT = "NBAPlaygrounds/Content/"

SKELETON_GUID = {1: bytes.fromhex("7a1ac1dfe242a44b97169eeeef57217c"),
                 2: bytes.fromhex("08a037e6da4ee74894d42d811dc792a9")}
SHARED_BONES = 88

# PG1 curve name -> its number in PG1's skeleton (read off every shipped clip).
PG1_CURVES = {name: i for i, name in enumerate((
    "JumpHeight",
    "Clavicle_L_back", "Clavicle_L_down", "Clavicle_L_front", "Clavicle_L_up",
    "Clavicle_R_back", "Clavicle_R_down", "Clavicle_R_front", "Clavicle_R_up",
    "Shoulder_L_back", "Shoulder_L_down", "Shoulder_L_front", "Shoulder_L_up",
    "Shoulder_R_back", "Shoulder_R_down", "Shoulder_R_front", "Shoulder_R_up",
    "Elbow_L", "Elbow_R", "Knee_L", "Knee_R",
    "Twist_L_ForeArm-", "Twist_L_ForeArm+", "Twist_L_UpperArm-", "Twist_L_UpperArm+",
    "Twist_R_ForeArm-", "Twist_R_ForeArm+", "Twist_R_UpperArm-", "Twist_R_UpperArm+"))}

BALL_CURVES = ("BallInterpolation", "BallZLocation", "LeftBallHandIKAlpha",
               "RightBallHandIKAlpha")

SOUND_LIBRARY = "NBPlayCharacterSoundLibraryAnimNotify"
SCRIPT = {1: "/Script/NBAPlaygrounds", 2: "/Script/NBAPlaygrounds2"}

# PG1 class -> PG2 class, where only the name (and an enum) changed.
_RENAMED = {
    "NBCharacterAnimNotify": "NB2AnimNotify_CharacterEvent",
    "NBAnimNotify_PlayForceFeedback": "PGAnimNotify_PlayForceFeedback",
    "NBBlinkFXAnimNotify": "NB2AnimNotify_BlinkFX",
    "NBAnimNotifyState_Trail": "NB2AnimNotifyState_Trail",
}
_ENGINE_NOTIFIES = {"AnimNotify_PlaySound", "AnimNotify_PlayParticleEffect",
                    "AnimNotifyState_Trail"}
_CLASSES = {(1, 2): dict(_RENAMED), (2, 1): {v: k for k, v in _RENAMED.items()}}

# PG1 names a cue where PG2 names a kind of sound and lets the floor decide.
_SURFACE = {"Step_Generic_Cue": "Step", "Step_PreJump_Cue": "PreJump",
            "Step_Fall_Cue": "Step_Fall", "Ball_Bounce_Cue": "Bounce",
            "Bodyfall_Cue": "Bodyfall"}
_SURFACE_CUE = {v: k for k, v in _SURFACE.items()}
_SURFACE_CLASSES = ("PGAnimNotify_PlaySurfaceSound", "PGPlaySurfaceSoundLibraryAnimNotify_C")

# Gameplay events: PG2 name -> PG1 name where they differ. None: PG1 has none.
_EVENTS_2_TO_1 = {
    "Pass_Disable": "Pass_Disble", "AlleyPass_BallDetach": "Pass_BallDetach",
    "AlleyPass_Disable": "Pass_Disble", "AutoPass_BallDetach": "Pass_BallDetach",
    "ThrowIn_CanPlayTurnAnim": None, "ThrowIn_ReadyToPass": None,
}
_EVENTS_1_TO_2 = {"Pass_Disble": "Pass_Disable"}


class CrossError(ValueError):
    pass


# --------------------------------------------------------------------------
# one view over both package classes
# --------------------------------------------------------------------------

class PG1View:
    """A PG1 `upackage.Package` with the reading interface of `pg2pkg.Package`."""

    def __init__(self, data: bytes):
        self.package = upackage.read_package(data)

    @property
    def names(self):
        return self.package.names

    @property
    def imports(self):
        return self.package.imports

    @property
    def exports(self):
        return self.package.exports

    def text(self, fname: tuple[int, int]) -> str:
        index, number = fname
        if not 0 <= index < len(self.names):
            raise pg2pkg.PackageError(f"name index {index} is out of range")
        return pg2pkg.join_name(self.names[index].text, number)

    def find_name(self, text: str) -> int:
        return self.package.find_name(text)

    def fname(self, text: str) -> tuple[int, int]:
        base, number = pg2pkg.split_name(text)
        return self.package.add_name(base), number

    def fname_bytes(self, text: str) -> bytes:
        return struct.pack("<ii", *self.fname(text))

    def payload(self, export: int) -> bytes:
        return self.package.export_blobs[export]

    object_name = pg2pkg.Package.object_name
    object_path = pg2pkg.Package.object_path
    class_of = pg2pkg.Package.class_of
    export_name = pg2pkg.Package.export_name
    find_export = pg2pkg.Package.find_export
    default_object = pg2pkg.Package.default_object


# --------------------------------------------------------------------------
# the neutral form
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Ref:
    """A reference: another object of the draft, or a path in the game's content."""
    path: str = ""                  # "/Game/Dir/Asset.Object"
    kind: str = ""                  # class of what `path` names
    local: int = -1                 # index into Draft.objects

    def __bool__(self) -> bool:
        return self.local >= 0 or bool(self.path)


@dataclass
class Clip:
    """The compressed motion of an AnimSequence."""
    formats: tuple
    offsets: tuple
    scale_offsets: tuple
    scale_strip: int
    bones: tuple                    # track -> bone
    curves: list[Prop]
    data: bytes
    raw_size: int = 0


@dataclass
class Item:
    name: str
    kind: str                       # class name
    props: list[Prop]
    outer: int = -1
    clip: Clip | None = None


@dataclass
class Draft:
    game: int
    path: str                       # "/Game/Dir/Asset"
    objects: list[Item]
    notes: list[str] = field(default_factory=list)

    @property
    def main(self) -> Item:
        return self.objects[0]


def _map(value, fn: Callable):
    """A property value with every ObjectRef / Ref replaced through `fn`."""
    if isinstance(value, (ObjectRef, Ref)):
        return fn(value)
    if isinstance(value, StructArray):
        return StructArray(value.name, value.struct, value.guid,
                           [_map(v, fn) for v in value.items])
    if isinstance(value, Prop):
        return Prop(value.name, value.type, _map(value.value, fn), value.index, value.struct,
                    value.struct_guid, value.inner, value.value_type, value.guid)
    if isinstance(value, list):
        return [_map(v, fn) for v in value]
    if isinstance(value, tuple):
        return tuple(_map(v, fn) for v in value)
    if isinstance(value, Native):
        return Native(value.struct, list(value.values))
    return value


def prop(items: list[Prop], name: str) -> Prop | None:
    return next((p for p in items if p.name == name), None)


def _read_clip(r: pg2pkg._Reader, game: int) -> Clip:
    if r.i32() != 1:
        raise CrossError("the clip carries no compressed motion")
    formats = r.unpack("<4B")

    def ints() -> tuple:
        return r.unpack(f"<{r.i32()}i")

    offsets, scale, strip, bones = ints(), ints(), r.i32(), ints()
    curves = pg2pkg._read_props(r)
    raw = r.i32() if game == 2 else 0
    data = r.take(r.i32())
    if r.take(len(r.d) - r.p) != bytes(4):
        raise CrossError("unexpected data after the motion")
    return Clip(formats, offsets, scale, strip, bones, curves, data, raw)


def _write_clip(w, clip: Clip, game: int) -> bytes:
    def ints(values) -> bytes:
        return struct.pack(f"<i{len(values)}i", len(values), *values)

    out = (struct.pack("<i4B", 1, *clip.formats) + ints(clip.offsets)
           + ints(clip.scale_offsets) + struct.pack("<i", clip.scale_strip)
           + ints(clip.bones) + pg2pkg._write_props(w, clip.curves))
    if game == 2:
        out += struct.pack("<i", clip.raw_size)
    return out + struct.pack("<i", len(clip.data)) + clip.data + bytes(4)


def _curve_name_out(view, value, game: int) -> str:
    raw = value.data if isinstance(value, Raw) else b""
    if len(raw) != (10 if game == 1 else 8):
        raise CrossError("unexpected curve name layout")
    return view.text(struct.unpack_from("<ii", raw))


def read_draft(view, game: int, path: str) -> Draft:
    """A clip or montage package as a `Draft`. `view` is PG1View or pg2pkg.Package."""
    count = len(view.exports)
    main = next((i for i in range(count)
                 if view.class_of(i) in ("AnimSequence", "AnimMontage")), -1)
    if main < 0:
        raise CrossError(f"{path} is not an animation")
    order = [main] + [i for i in range(count) if i != main]
    where = {export + 1: at for at, export in enumerate(order)}

    def ref(value):
        if value.index == 0:
            return Ref()
        if value.index > 0:
            return Ref(local=where[value.index])
        return Ref(view.object_path(value.index),
                   view.text(view.imports[-value.index - 1].class_name))

    objects = []
    for export in order:
        kind = view.class_of(export)
        r = pg2pkg._Reader(view, view.payload(export))
        items = _map(pg2pkg._read_props(r), ref)
        if r.i32() != 0:
            raise CrossError(f"{path} carries an object guid")
        item = Item(view.export_name(export), kind, items,
                    where.get(view.exports[export].outer_index, -1))
        if export == main:
            if r.take(16) != SKELETON_GUID[game]:
                raise CrossError(f"{path} is not animated on the players' skeleton")
            if kind == "AnimSequence":
                if r.take(2) != b"\x01\x00":
                    raise CrossError("unexpected strip flags")
                item.clip = _read_clip(r, game)
                for group in item.clip.curves:
                    for curve in getattr(group.value, "items", ()):
                        name = prop(curve, "Name")
                        name.value = _curve_name_out(view, name.value, game)
        if r.p != len(r.d):
            raise CrossError(f"{path}: {kind} has data this module does not know")
        objects.append(item)
    return Draft(game, path, objects)


# --------------------------------------------------------------------------
# motion
# --------------------------------------------------------------------------

def _quat_mul(a, b):
    ax, ay, az, aw = np.moveaxis(a, -1, 0)
    bx, by, bz, bw = np.moveaxis(b, -1, 0)
    return np.stack([aw * bx + ax * bw + ay * bz - az * by,
                     aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw,
                     aw * bw - ax * bx - ay * by - az * bz], -1)


def _quat_rotate(q, v):
    xyz, w = q[..., :3], q[..., 3:]
    t = 2 * np.cross(xyz, v)
    return v + w * t + np.cross(xyz, t)


@dataclass
class Bones:
    names: list[str]
    parents: list[int]
    pose: np.ndarray                # (n, 10): quaternion, translation, scale


def read_bones(view) -> Bones:
    """The reference skeleton of `Body_Type_01_Skeleton`."""
    export = view.find_export(class_name="Skeleton")
    r = pg2pkg._Reader(view, view.payload(export))
    pg2pkg._read_props(r)
    r.i32()
    names, parents = [], []
    for _ in range(r.i32()):
        names.append(r.name())
        parents.append(r.i32())
    pose = np.array([r.unpack("<10f") for _ in range(r.i32())], np.float64)
    return Bones(names, parents, pose)


def local_tracks(clip: Clip, frames: int, bones: Bones) -> tuple[np.ndarray, np.ndarray]:
    """(rotations, translations) per bone and frame, relative to the parent.

    Reads the one format nearly every clip uses: whole-float translations and
    96-bit rotations, keys evenly spaced.
    """
    if tuple(clip.formats[:3]) != (0, 0, 1):
        raise CrossError("this clip's compression is not decoded")
    n = len(bones.names)
    rot = np.repeat(bones.pose[:, None, :4], frames, 1)
    pos = np.repeat(bones.pose[:, None, 4:7], frames, 1)
    times = np.linspace(0.0, 1.0, frames) if frames > 1 else np.zeros(1)

    def keys(offset: int, count: int) -> np.ndarray:
        return np.frombuffer(clip.data, "<f4", count * 3, offset).reshape(count, 3).astype(float)

    def spread(k: np.ndarray) -> np.ndarray:
        if len(k) in (1, frames):
            return np.broadcast_to(k, (frames, k.shape[1]))
        at = times * (len(k) - 1)
        low = np.minimum(at.astype(int), len(k) - 2)
        t = (at - low)[:, None]
        return k[low] * (1 - t) + k[low + 1] * t

    for track, bone in enumerate(clip.bones):
        t_at, t_n, r_at, r_n = clip.offsets[4 * track:4 * track + 4]
        if not 0 <= bone < n:
            continue
        if t_n:
            pos[bone] = spread(keys(t_at, t_n))
        if r_n:
            xyz = keys(r_at, r_n)
            w = np.sqrt(np.clip(1 - (xyz ** 2).sum(1, keepdims=True), 0, 1))
            q = spread(np.concatenate([xyz, w], 1))
            rot[bone] = q / np.linalg.norm(q, axis=1, keepdims=True)
    return rot, pos


def component_space(clip: Clip, frames: int, bones: Bones,
                    wanted: list[str]) -> dict[str, np.ndarray]:
    """Positions of `wanted` bones relative to the player's root, per frame."""
    rot, pos = local_tracks(clip, frames, bones)
    world: dict[int, tuple] = {}

    def solve(i: int):
        if i not in world:
            parent = bones.parents[i]
            if parent < 0:
                world[i] = rot[i], pos[i]
            else:
                q, p = solve(parent)
                world[i] = _quat_mul(q, rot[i]), p + _quat_rotate(q, pos[i])
        return world[i]

    return {name: solve(bones.names.index(name))[1] for name in wanted}


def _curve(name: str, keys: list[tuple[float, float]], flags: int = 4) -> list[Prop]:
    items = [Native("RichCurveKey", [2, 0, 0, t, v, 0.0, 1 / 3, 0.0, 1 / 3]) for t, v in keys]
    zero = bytes(16)
    ends = [Prop(end, "ByteProperty", "RCCE_Constant", inner="ERichCurveExtrapolation")
            for end in ("PreInfinityExtrap", "PostInfinityExtrap")]
    return [Prop("FloatCurve", "StructProperty",
                 ends + [Prop("DefaultValue", "FloatProperty", 3.4028234663852886e+38),
                         Prop("Keys", "ArrayProperty",
                              StructArray("Keys", "RichCurveKey", zero, items),
                              inner="StructProperty")],
                 struct="RichCurve"),
            Prop("Name", "StructProperty", name, struct="SmartName"),
            Prop("CurveTypeFlags", "IntProperty", flags)]


def _thin(times: np.ndarray, values: np.ndarray, tol: float) -> list[tuple[float, float]]:
    """Drop keys a straight line between their neighbours already gives."""
    keep = [0]
    for i in range(1, len(values) - 1):
        a, b = keep[-1], i + 1
        t = (times[a + 1:b] - times[a]) / (times[b] - times[a])
        line = values[a] + (values[b] - values[a]) * t
        if np.abs(line - values[a + 1:b]).max() > tol:
            keep.append(i)
    if len(values) > 1:
        keep.append(len(values) - 1)
    return [(float(times[i]), float(values[i])) for i in keep]


# Distance (cm) from a hand's bone to the ball's centre: up to the first number
# the hand is on the ball, from the second it is off it. Measured on PG2's own
# clips: at 15-24 cm its curves say 1 four times in five, past 27 cm almost never.
HAND_ON, HAND_OFF = 24.0, 27.0


def ball_curves(clip: Clip, frames: int, length: float, bones: Bones) -> list[list[Prop]]:
    """PG2's four ball curves, worked out from a clip's motion."""
    at = component_space(clip, frames, bones, ["Bone__Ball", "Bone__Arm_L_Hand",
                                               "Bone__Arm_R_Hand"])
    ball = at["Bone__Ball"]
    times = np.linspace(0.0, length, frames)

    def grip(hand: str) -> np.ndarray:
        gap = np.linalg.norm(at[hand] - ball, axis=1)
        return np.round(np.clip((HAND_OFF - gap) / (HAND_OFF - HAND_ON), 0, 1), 1)

    return [_curve("BallInterpolation", [(0.0, 0.0)]),
            _curve("BallZLocation", _thin(times, ball[:, 2], 0.05)),
            _curve("LeftBallHandIKAlpha", _thin(times, grip("Bone__Arm_L_Hand"), 0.01)),
            _curve("RightBallHandIKAlpha", _thin(times, grip("Bone__Arm_R_Hand"), 0.01))]


# --------------------------------------------------------------------------
# translation
# --------------------------------------------------------------------------

class Library:
    """Where assets are in the game a draft is going to, by name."""

    def __init__(self, paths):
        """`paths`: content paths without extension, "Characters/.../Name"."""
        self.paths = set(paths)
        self._by_stem: dict[str, list[str]] = {}
        for path in self.paths:
            self._by_stem.setdefault(path.rsplit("/", 1)[-1].lower(), []).append(path)

    def find(self, path: str) -> str:
        """The asset a "/Game/..." path corresponds to ("" when there is none)."""
        relative = path.partition(".")[0].removeprefix("/Game/")
        if relative in self.paths:
            return relative
        found = self._by_stem.get(relative.rsplit("/", 1)[-1].lower(), [])
        return min(found, key=lambda p: (len(p), p)) if found else ""


def library(archive) -> Library:
    """The `Library` of a PG1 `upak.PakArchive` or a `pg2.PG2Archive`."""
    if isinstance(archive, pg2.PG2Archive):
        return Library(f[:-7] for f in archive.files if f.endswith(".uasset"))
    return Library(n[len(PG1_ROOT):-7] for n in archive.names()
                   if n.startswith(PG1_ROOT) and n.endswith(".uasset"))


def _enum_prop(p: Prop, game: int, enum: str, value: str) -> Prop:
    kind = "ByteProperty" if game == 1 else "EnumProperty"
    return Prop(p.name, kind, f"{enum}::{value}", inner=enum)


def _translate_notify(item: Item, to: int, lib: Library, notes: list[str]) -> Item | None:
    """One event object for the other game, or None when it has no equivalent."""
    kind, props = item.kind, item.props
    if kind in _SURFACE_CLASSES and to == 1:
        sound = prop(props, "SoundType")
        cue = _SURFACE_CUE.get(sound.value.partition("::")[2] if sound else "Step", "")
        found = lib.find("/Game/" + cue) if cue else ""
        if not found:
            return None
        ref = Ref(f"/Game/{found}.{cue}", "SoundCue")
        return Item("AnimNotify_PlaySound_0", "AnimNotify_PlaySound",
                    [Prop("Sound", "ObjectProperty", ref)])
    if kind == "AnimNotify_PlaySound" and to == 2:
        sound = prop(props, "Sound")
        name = sound.value.path.rpartition(".")[2] if sound and sound.value else ""
        if name in _SURFACE:
            kindname = _SURFACE[name]
            out = [] if kindname == "Step" else [
                Prop("SoundType", "EnumProperty", f"EPGSoundType::{kindname}",
                     inner="EPGSoundType")]
            return Item("PGAnimNotify_PlaySurfaceSound_0", _SURFACE_CLASSES[0], out)
    if kind in ("NBCharacterAnimNotify", "NB2AnimNotify_CharacterEvent"):
        event = prop(props, "Type")
        enum = {1: "ENBCharacterAnimNotifyEnum", 2: "ENB2CharacterAnimNotify"}[to]
        out = []
        if event is not None:
            value = str(event.value).partition("::")[2]
            table = _EVENTS_1_TO_2 if to == 2 else _EVENTS_2_TO_1
            value = table.get(value, value)
            if value is None:
                return None
            out = [_enum_prop(event, to, enum, value)]
        return Item("NBCharacterAnimNotify_0", _CLASSES[3 - to, to][kind], out)
    if kind == SOUND_LIBRARY + "_C":
        new = kind
    elif kind in _ENGINE_NOTIFIES:
        new = kind
    else:
        new = _CLASSES[3 - to, to].get(kind)
        if new is None:
            return None

    missing = []

    def move(ref: Ref) -> Ref:
        if not ref or ref.local >= 0:
            return ref
        found = lib.find(ref.path) or lib.find(ref.path.replace("_Var", ""))
        if not found:
            missing.append(ref.path)
            return Ref()
        name = found.rsplit("/", 1)[-1]
        return Ref(f"/Game/{found}.{name}", ref.kind)

    out = _map(props, move)
    if missing:
        notes.append("left out: " + ", ".join(m.rsplit(".", 1)[-1] for m in missing))
        return None
    return Item(new + "_0", new, out)


_DROPPED = {1: {"AssetUserData", "bTriggerOnFollower", "MetaData"}, 2: {"RawCurveData"}}
# A notify's own name is what the class would show; PG1's events have another.
_NOTIFY_NAMES = {(1, 2): {"NBCharacterAnimNotify": "NB2CharacterEvent"},
                 (2, 1): {"NB2CharacterEvent": "NBCharacterAnimNotify"}}


def _drop(value, names: set[str]):
    if isinstance(value, StructArray):
        value.items = [_drop(v, names) for v in value.items]
    elif isinstance(value, list):
        value[:] = [_drop(v, names) for v in value
                    if not (isinstance(v, Prop) and v.name in names)]
    elif isinstance(value, Prop):
        _drop(value.value, names)
    return value


def translate(draft: Draft, new_path: str, lib: Library, bones: Bones | None = None,
              clips: dict[str, str] | None = None) -> Draft:
    """`draft` for the other game, to be saved as `new_path` ("/Game/Dir/Name").

    `clips` maps the clips a montage plays to where their converted copies are.
    `bones` is the source game's skeleton, needed to give PG1 clips PG2's ball
    curves.
    """
    to = 3 - draft.game
    clips = clips or {}
    notes: list[str] = []
    main = draft.main
    if main.kind == "AnimMontage":
        for track in getattr(getattr(prop(main.props, "SlotAnimTracks"), "value", None),
                             "items", ()):
            slot = prop(track, "SlotName")
            if slot is not None and slot.value != "DefaultSlot":
                # PG2 blends a hand change over the legs; PG1 plays the same clips whole.
                slot.value = "DefaultSlot"

    kept: dict[int, int] = {0: 0}
    objects: list[Item] = []
    counters: dict[str, int] = {}
    for i, item in enumerate(draft.objects[1:], 1):
        new = _translate_notify(item, to, lib, notes)
        if new is None:
            continue
        base = new.name.rpartition("_")[0]
        new.name = f"{base}_{counters.get(base, 0)}"
        counters[base] = counters.get(base, 0) + 1
        new.outer = 0
        kept[i] = len(objects) + 1
        objects.append(new)

    # Drop the events whose object went away.
    def alive(event: list[Prop]) -> bool:
        for name in ("Notify", "NotifyStateClass"):
            p = prop(event, name)
            if p is not None and p.value and p.value.local >= 0:
                return p.value.local in kept
        return True

    def move(ref: Ref) -> Ref:
        if ref.local >= 0:
            return Ref(local=kept[ref.local]) if ref.local in kept else Ref()
        if not ref.path:
            return ref
        package, _, name = ref.path.partition(".")
        if package == draft.path:
            return Ref(local=0)
        if package in clips:
            new = clips[package]
            return Ref(f"{new}.{new.rsplit('/', 1)[-1]}", ref.kind)
        found = lib.find(ref.path)
        if ref.kind == "AnimSequence":
            raise CrossError(f"no converted copy of {package}")
        if not found:
            notes.append(f"left out: {name}")
            return Ref()
        return Ref(f"/Game/{found}.{found.rsplit('/', 1)[-1]}", ref.kind)

    source = [p for p in main.props if p.name not in _DROPPED[to]]
    props = []
    for p in source:
        if p.name == "Notifies" and isinstance(p.value, StructArray):
            events = [e for e in p.value.items if alive(e)]
            if not events:
                continue
            p = Prop(p.name, p.type, StructArray(p.value.name, p.value.struct, p.value.guid,
                                                 events), inner=p.inner)
        props.append(_drop(_map(p, move), _DROPPED[to]))
    renames = _NOTIFY_NAMES[draft.game, to]
    for event in getattr(getattr(prop(props, "Notifies"), "value", None), "items", ()):
        label = prop(event, "NotifyName")
        if label is not None:
            label.value = renames.get(label.value, label.value)

    clip = None
    if main.clip is not None:
        c = main.clip
        if any(b >= SHARED_BONES for b in c.bones) and to == 1:
            raise CrossError("it moves bones PG1's players do not have")
        curves = _map(c.curves, lambda r: r)
        group = prop(curves, "FloatCurves")
        if group is not None and to == 1:
            group.value.items = [v for v in group.value.items
                                 if prop(v, "Name").value in PG1_CURVES]
            if not group.value.items:
                curves.remove(group)
        frames = prop(main.props, "NumFrames")
        length = prop(main.props, "SequenceLength")
        if to == 2 and bones is not None and frames is not None and length is not None:
            try:
                extra = ball_curves(c, int(frames.value), float(length.value), bones)
            except CrossError:
                extra = []
            if extra and group is not None:
                group.value.items += extra
            elif extra:
                curves.append(Prop("FloatCurves", "ArrayProperty",
                                   StructArray("FloatCurves", "FloatCurve", bytes(16), extra),
                                   inner="StructProperty"))
        frames_n = int(frames.value) if frames is not None else 1
        clip = Clip(c.formats, c.offsets, c.scale_offsets, c.scale_strip, c.bones, curves,
                    c.data, c.raw_size or frames_n * len(c.bones) * 40)
        if to == 1 and curves:
            # PG1 also keeps its curves as a property, before the skeleton.
            at = next((i for i, p in enumerate(props) if p.name == "Skeleton"), len(props))
            props.insert(at, Prop("RawCurveData", "StructProperty",
                                  _map(curves, lambda r: r), struct="RawCurveTracks"))
    objects.insert(0, Item(new_path.rsplit("/", 1)[-1], main.kind, props, clip=clip))
    return Draft(to, new_path, objects, notes)


# --------------------------------------------------------------------------
# writing
# --------------------------------------------------------------------------

def _encode_curve_names(value, view, game: int) -> None:
    """Turn curve names back into the bytes this game's package holds."""
    if isinstance(value, StructArray):
        value = value.items
    if isinstance(value, Prop):
        if value.struct == "SmartName" and isinstance(value.value, str):
            raw = view.fname_bytes(value.value)
            if game == 1:
                raw += struct.pack("<H", PG1_CURVES[value.value])
            value.value = Raw(raw)
        else:
            _encode_curve_names(value.value, view, game)
    elif isinstance(value, list):
        for v in value:
            _encode_curve_names(v, view, game)


class _Writer:
    """Collects names, imports and dependencies for one new package."""

    def __init__(self, game: int, template):
        self.game, self.view = game, template
        package = template.package if game == 1 else template
        package.names.clear()
        package.imports.clear()
        package._name_index.clear()
        if game == 2:
            package._names_cache = None
        self.package = package

    def fname_bytes(self, text: str) -> bytes:
        return self.view.fname_bytes(text)

    def add_import(self, class_package: str, class_name: str, outer: int, name: str) -> int:
        view, make = self.view, (upackage.ObjectImport if self.game == 1 else pg2pkg.Import)
        entry = make(view.fname(class_package), view.fname(class_name), outer, view.fname(name))
        for i, existing in enumerate(view.imports):
            if existing == entry:
                return -(i + 1)
        view.imports.append(entry)
        return -len(view.imports)

    def folder(self, path: str) -> int:
        return self.add_import("/Script/CoreUObject", "Package", 0, path)

    def class_import(self, kind: str) -> tuple[int, int]:
        """(class, its default object) as package indices."""
        if kind == SOUND_LIBRARY + "_C":
            home = {1: "/Game/Sounds/_Libraries/AnimNotifies/",
                    2: "/Game/Audio/_Libraries/AnimNotifies/"}[self.game] + SOUND_LIBRARY
            outer = self.folder(home)
            cls = self.add_import("/Script/Engine", "BlueprintGeneratedClass", outer, kind)
            owner = home
        else:
            engine = kind in _ENGINE_NOTIFIES or kind in ("AnimSequence", "AnimMontage")
            owner = "/Script/Engine" if engine else SCRIPT[self.game]
            if kind.startswith("PG"):
                owner = "/Script/PlaygroundsGame"
            outer = self.folder(owner)
            cls = self.add_import("/Script/CoreUObject", "Class", outer, kind)
        if self.game == 1:
            return cls, 0
        return cls, self.add_import(owner, kind, outer, "Default__" + kind)

    def ref(self, ref: Ref) -> int:
        if ref.local >= 0:
            return ref.local + 1
        if not ref.path:
            return 0
        package, _, name = ref.path.partition(".")
        return self.add_import("/Script/Engine", ref.kind, self.folder(package), name)


def build(draft: Draft, template) -> bytes | tuple[bytes, bytes]:
    """The package of a translated draft.

    `template` is any shipped animation of the target game, freshly read
    (`PG1View` or `pg2pkg.Package`): its summary supplies the engine versions.
    Returns the .uasset for PG1, (.uasset, .uexp) for PG2.
    """
    game = draft.game
    main = template.find_export(class_name="AnimSequence")
    main = main if main >= 0 else template.find_export(class_name="AnimMontage")
    sample = template.exports[main]
    main_tail, main_flags = sample.tail, sample.object_flags
    w = _Writer(game, template)
    view = w.view
    view.fname(draft.path)
    exports, blobs = [], []
    for item in draft.objects:
        cls, default = w.class_import(item.kind)
        refs: list[int] = []

        def resolve(ref):
            index = w.ref(ref)
            if index:
                refs.append(index)
            return ObjectRef(index)

        items = _map(item.props, resolve)
        _encode_curve_names(items, view, game)
        blob = pg2pkg._write_props(view, items) + bytes(4)
        if item is draft.main:
            blob += SKELETON_GUID[game]
            if item.clip is not None:
                curves = _map(item.clip.curves, lambda r: r)
                _encode_curve_names(curves, view, game)
                c = item.clip
                blob += b"\x01\x00" + _write_clip(view, Clip(
                    c.formats, c.offsets, c.scale_offsets, c.scale_strip, c.bones, curves,
                    c.data, c.raw_size), game)
        is_main = item is draft.main
        flags = main_flags if is_main else 0x8
        tail = bytearray(main_tail)
        if not is_main:                     # bIsAsset, the word at 36
            struct.pack_into("<i", tail, 36, 0)
        outer = item.outer + 1
        if game == 1:
            exports.append(upackage.ObjectExport(cls, 0, 0, outer, view.fname(item.name), flags,
                                                 len(blob), len(exports), bytes(tail)))
        else:
            deps = [[], list(dict.fromkeys(refs)), [cls, default], [outer] if outer else []]
            exports.append(pg2pkg.Export(cls, 0, default, outer, view.fname(item.name), flags,
                                         len(blob), 0, bytes(tail), deps))
        blobs.append(blob)
    stem = draft.path.rsplit("/", 1)[-1]
    package = w.package
    package.exports[:] = exports
    if game == 1:
        package.export_blobs[:] = blobs
        package.set_package_source(stem)
        return _pg1_bytes(package)
    package._payloads[:] = blobs
    package._base[:] = [0] * len(blobs)
    package._fixups = {i: [] for i in range(len(blobs))}
    package._middle = bytes(4 * len(blobs) + 4)
    package.set_package_source(stem)
    return package.to_parts()


def _pg1_bytes(package: upackage.Package) -> bytes:
    """`Package.to_bytes` for a package whose export count changed.

    What follows a PG1 export map is one zero int32 per export and one for the
    (empty) asset registry. `to_bytes` places it by comparing with the offsets
    it read, so those are restated for the new length first.
    """
    count, old = len(package.exports), package.values
    start = old["export_offset"] + old["export_count"] * upackage.EXPORT_ENTRY_SIZE
    package.extra = bytes(4 * count + 4)
    old["asset_registry_offset"] = old["string_asset_offset"] = start + 4 * count
    old["total_header_size"] = old["preload_offset"] = start + 4 * count + 4
    old["bulk_data_start_offset"] = start + 4 * count + 5
    return package.to_bytes()
