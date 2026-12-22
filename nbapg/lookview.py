"""Small pictures of a player's look and of a move, for choosing what to import."""

from __future__ import annotations

import re

import numpy as np
from PIL import Image

from . import crossanim, crossmoves, pg2look, render3d
from .pg2look import Look

# The bones a stick figure needs, by limb.
LIMBS = (
    ("Bone__Pelvis", "Bone__Spine", "Bone__Spine1", "Bone__Neck", "Bone__Head"),
    ("Bone__Spine1", "Bone__Arm_L_UpperArm", "Bone__Arm_L_Forearm", "Bone__Arm_L_Hand"),
    ("Bone__Spine1", "Bone__Arm_R_UpperArm", "Bone__Arm_R_Forearm", "Bone__Arm_R_Hand"),
    ("Bone__Pelvis", "Bone__Leg_L_Thigh", "Bone__Leg_L_Calf", "Bone__Leg_L_Foot",
     "Bone__Leg_L_Toe"),
    ("Bone__Pelvis", "Bone__Leg_R_Thigh", "Bone__Leg_R_Calf", "Bone__Leg_R_Foot",
     "Bone__Leg_R_Toe"),
)


def scene(look: Look, painter) -> render3d.Scene:
    """A look as its own game wears it. `painter` is either game's, or pg2closet's."""
    pieces = look.head + look.body + look.cloth + look.shoes
    textures, tris, which, start = [], [], [], 0
    for k, p in enumerate(pieces):
        rgb = np.clip(pg2look.to_srgb(painter.surface(p.material, p).rgb), 0, 1)
        textures.append((rgb * 255).astype(np.uint8))
        tris.append(p.tris + start)
        which.append(np.full(len(p.tris), k))
        start += len(p.positions)
    return render3d.Scene(
        np.concatenate([p.positions for p in pieces]).astype(np.float32),
        np.concatenate(tris).astype(np.uint32), np.concatenate([p.normals for p in pieces]),
        np.concatenate([p.uvs for p in pieces]), textures=textures,
        triangle_textures=np.concatenate(which))


def picture(look: Look, painter, width: int = 210, height: int = 330) -> Image.Image:
    """Front, back and face, side by side."""
    drawn = scene(look, painter)
    low, high = drawn.positions.min(0), drawn.positions.max(0)
    side = min(max(-low[0], high[0]), 60.0)         # arms are held out wide
    full = np.array([-side, low[1], low[2]]), np.array([side, high[1], high[2]])
    face = np.array([-22, low[1], high[2] - 52]), np.array([22, high[1], high[2] + 2])
    out = Image.new("RGB", (width * 3, height))
    for i, (box, turn) in enumerate(((full, 75), (full, 285), (face, 75))):
        camera = render3d.Camera()
        camera.yaw = np.radians(turn)         # 90 looks them in the face
        camera.frame_box(*box, width / height)
        out.paste(Image.fromarray(render3d.render(drawn, camera, width, height)), (width * i, 0))
    return out


def figure(game: crossmoves.Game, move: crossmoves.Move) -> tuple[np.ndarray, float]:
    """A move as stick figures: (frames, limbs, joints, 2) in 0..1, and its length.

    Shown from a little to the front of the side, x to the right and y down.
    Short limbs repeat their last joint.
    """
    clips = [c for c in crossmoves._clips(game.draft(move.key))
             if not re.search("fail|feint|abort|miss|_idle_", c.rsplit("/", 1)[-1], re.I)]
    if not clips:
        raise crossanim.CrossError(f"{move.name} has no motion")
    wanted = [b for b in dict.fromkeys(b for limb in LIMBS for b in limb)
              if b in game.bones.names]
    parts, length, problem = [], 0.0, None
    for clip in clips:                          # a shot is a start, a hold and a release
        main = game.draft(clip.removeprefix("/Game/")).main
        count = int(crossanim.prop(main.props, "NumFrames").value)
        try:
            parts.append(crossanim.component_space(main.clip, count, game.bones, wanted))
        except crossanim.CrossError as exc:     # stored in a way only the game reads
            problem = exc
            continue
        length += float(crossanim.prop(main.props, "SequenceLength").value)
    if not parts:
        raise problem
    where = {b: np.concatenate([p[b] for p in parts]) for b in wanted}
    joints = max(map(len, LIMBS))
    limbs = []
    for limb in LIMBS:
        path = [where[b] for b in limb if b in where]
        limbs.append(np.stack(path + [path[-1]] * (joints - len(path)), 1))
    p = np.stack(limbs, 1)
    angle = np.radians(35)
    flat = np.stack([p[..., 1] * np.cos(angle) + p[..., 0] * np.sin(angle), -p[..., 2]], -1)
    low, high = flat.reshape(-1, 2).min(0), flat.reshape(-1, 2).max(0)
    size = float((high - low).max()) or 1.0
    return (flat - (low + high) / 2) / (size * 1.1) + 0.5, length
