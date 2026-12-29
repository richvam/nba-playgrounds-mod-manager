"""Drawing a `courtkit.Design` for the app: colours, glow, sun and sky.

It shows what is where and which way it faces. Light is a plain sun and sky, so
the game's own picture is richer than this one.
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image

from . import courtkit, render3d
from .pg2look import to_linear, to_srgb

SHEET = 1024


def camera(eye, target, fov: float = 62.0) -> render3d.Camera:
    """A camera standing at `eye` looking at `target`."""
    eye, target = np.array(eye, float), np.array(target, float)
    away = eye - target
    distance = float(np.linalg.norm(away))
    return render3d.Camera(target, distance, math.atan2(away[1], away[0]),
                           math.asin(away[2] / distance), math.radians(fov))


VIEWS = {"Game": camera((0, 2050, 620), (0, 0, 130)),
         "Hoop": camera((-900, 0, 260), (1400, 0, 330), 75),
         "Above": camera((0, -40, 3600), (0, 0, 0), 50),
         "Outside": camera((2600, 5200, 3000), (0, -400, 300))}


class View:
    """A court flattened to one list of triangles, ready to draw repeatedly."""

    def __init__(self, design: courtkit.Design):
        self.design = design
        self.names = list(design.materials)
        number = {n: i for i, n in enumerate(self.names)}
        rows, start = [[], [], [], [], []], 0
        for thing in design.things:
            m = courtkit.matrix(thing.location, thing.rotation, thing.scale)
            turn = np.linalg.inv(m[:3, :3] + np.eye(3) * 1e-9).T
            flip = np.linalg.det(m[:3, :3]) < 0
            for p in design.shapes[thing.shape]:
                rows[0].append(p.positions @ m[:3, :3] + m[3, :3])
                rows[1].append(p.normals @ turn)
                rows[2].append(p.uvs)
                rows[3].append((p.tris[:, ::-1] if flip else p.tris).astype(np.int64) + start)
                rows[4].append(np.full(len(p.tris), number[p.material], np.int32))
                start += len(p.positions)
        if not rows[0]:
            raise ValueError("the court is empty")
        self.positions, self.normals, self.uvs, self.tris, self.material = (
            np.concatenate(r) for r in rows)
        cut = np.array([m.kind in (courtkit.CUTOUT, courtkit.UNLIT_CUTOUT)
                        for m in design.materials.values()])
        self.cut = cut[self.material]
        self._sheets: dict[tuple, np.ndarray] = {}

    def _sheet(self, index: int, what: str) -> np.ndarray | None:
        key = (index, what)
        if key not in self._sheets:
            image = getattr(self.design.materials[self.names[index]], what)
            if image is not None:
                image = image.convert("RGBA")
                image = image.resize((min(image.width, SHEET), min(image.height, SHEET)), Image.BOX)
                image = np.asarray(image, np.float32) / 255
                image = np.concatenate([to_linear(image[..., :3]), image[..., 3:]], 2)
            self._sheets[key] = image
        return self._sheets[key]

    def draw(self, cam: render3d.Camera, width: int, height: int, smooth: int = 1) -> Image.Image:
        w, h = width * smooth, height * smooth
        eye, right, up, forward = cam.basis()
        turn = np.stack([right, up, forward])
        view = ((self.positions - eye) @ turn.T).astype(np.float32)
        a, b, c = (self.positions[self.tris[:, k]] for k in range(3))
        # The games draw a triangle seen from the side its cross product leaves.
        front = (np.cross(b - a, c - a) * (a - eye)).sum(1) > 0
        front &= (view[self.tris][:, :, 2] > render3d.NEAR_PLANE).any(1)
        colour = np.zeros((h * w, 3), np.float32) + np.array([0.02, 0.025, 0.04], np.float32)
        depth = np.full(h * w, np.inf, np.float32)
        ignored = np.zeros(len(self.tris), bool)
        for layer in range(4):                  # the solid world, then cut-outs, nearest first
            chosen = np.nonzero(front & (self.cut if layer else ~self.cut) & ~ignored)[0]
            if not chosen.size:
                continue
            buffer, weights, source = self._cover(view, chosen, cam, w, h)
            hit = np.nonzero((buffer.triangle >= 0) & (buffer.depth < depth))[0]
            shaded, alpha = self._shade(chosen[source[buffer.triangle[hit]]],
                                        np.einsum("pc,pcv->pv", buffer.bary[hit],
                                                  weights[buffer.triangle[hit]]))
            keep = alpha > 0.4
            colour[hit[keep]] = shaded[keep]
            depth[hit[keep]] = buffer.depth[hit[keep]]
            if layer:                           # look behind the ones seen through
                through = np.unique(chosen[source[buffer.triangle[hit[~keep]]]])
                ignored[through] = True
                if not through.size:
                    break
        image = to_srgb(np.clip(colour, 0, None) / (1 + 0.25 * np.clip(colour, 0, None))).reshape(h, w, 3)
        if smooth > 1:
            image = image.reshape(height, smooth, width, smooth, 3).mean((1, 3))
        return Image.fromarray((np.clip(image, 0, 1) * 255 + 0.5).astype(np.uint8))

    def _cover(self, view, chosen, cam, w, h):
        positions, weights, source = render3d._clip_near(view, self.tris[chosen])
        focal = 1 / math.tan(cam.fov / 2)
        z = np.maximum(positions[:, :, 2], render3d.NEAR_PLANE)
        screen = np.stack([(positions[:, :, 0] / z * focal * h / w * 0.5 + 0.5) * w,
                           (0.5 - positions[:, :, 1] / z * focal * 0.5) * h], 2)
        return (render3d._rasterise(screen.astype(np.float32), (1 / z).astype(np.float32), w, h),
                weights, source)

    def _shade(self, tri: np.ndarray, weights: np.ndarray):
        corners = self.tris[tri]
        uv = np.einsum("pv,pvc->pc", weights, self.uvs[corners])
        n = np.einsum("pv,pvc->pc", weights, self.normals[corners])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
        where = np.einsum("pv,pvc->pc", weights, self.positions[corners]) if self.design.lamps else None
        sky = self.design.sky
        light = np.zeros((len(tri), 3), np.float32)
        if sky.rotation is not None:
            sun = courtkit.matrix(rotation=sky.rotation)[0, :3]
            light += (np.clip(-(n @ sun), 0, 1)[:, None] * to_linear(np.array(sky.colour[:3]) / 255)
                      * 0.9 * sky.strength)
        light += (0.65 + 0.35 * n[:, 2:]) * to_linear(np.array(sky.sky_colour[:3]) / 255) \
            * 0.45 * sky.sky_strength
        for lamp in self.design.lamps[:24]:
            away = np.array(lamp.location) - where
            far = np.linalg.norm(away, axis=1)
            fall = np.clip(1 - (far / lamp.radius) ** 2, 0, 1) ** 2
            light += (np.clip((n * away).sum(1) / np.maximum(far, 1), 0, 1) * fall * lamp.strength
                      )[:, None] * to_linear(np.array(lamp.colour[:3]) / 255)
        out, alpha = np.zeros((len(tri), 3), np.float32), np.ones(len(tri), np.float32)
        kinds = self.material[tri]
        for index in np.unique(kinds):
            at = np.nonzero(kinds == index)[0]
            material = self.design.materials[self.names[index]]
            sheet = self._sheet(index, "colour")
            texel = render3d._sample(sheet, uv[at]) if sheet is not None else np.ones((len(at), 4))
            out[at] = texel[:, :3]
            if material.kind in (courtkit.SOLID, courtkit.CUTOUT):
                out[at] *= light[at]
                glow = self._sheet(index, "glow")
                if glow is not None:
                    strength = np.array(material.glow_colour[:3]) * material.glow_colour[3]
                    out[at] += render3d._sample(glow, uv[at])[:, :3] * np.minimum(strength, 4)
            if material.kind in (courtkit.CUTOUT, courtkit.UNLIT_CUTOUT):
                alpha[at] = texel[:, 3]
        return out, alpha
