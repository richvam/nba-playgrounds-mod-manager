"""A software rasteriser for the model viewport.

Tkinter has no 3D canvas and the app deliberately ships without native
graphics dependencies, so the viewport draws itself: numpy rasterises into an
array and Tk blits it as a photo image. On the meshes in this game - a few
thousand triangles for a player, a hundred thousand for a merged building -
that is fast enough to orbit smoothly.

It is a deferred renderer, which is what makes it fast in Python. Rasterising
records only *which triangle won each pixel* and the barycentric weights that
go with it; nothing is shaded during coverage. Lighting, texturing and the
wireframe then run once per visible pixel over the whole framebuffer, so the
cost of shading does not multiply by overdraw and never enters a Python loop.

Coverage itself is vectorised by bucketing triangles by the size of their
screen bounding box. Every triangle in a bucket gets the same fixed sample
grid, so one bucket is one numpy expression regardless of how many triangles
are in it. Triangles are processed in chunks small enough to bound peak
memory, whatever the mesh.

Geometry stays in Unreal's own coordinates - left-handed, Z-up, centimetres -
because that is what the parser produces and what the importer will expect
back. The conversions live in `meshexport`, where they belong.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

# Shading modes offered by the viewport.
TEXTURED = "textured"
SHADED = "shaded"
FLAT = "flat"
NORMALS = "normals"
SHADING_MODES = (TEXTURED, SHADED, FLAT, NORMALS)
SHADING_LABELS = {
    TEXTURED: "Textured",
    SHADED: "Shaded",
    FLAT: "Flat",
    NORMALS: "Normals",
}

# Peak samples evaluated at once. Bounds memory rather than speed: every
# bucket is chunked to stay under it, so a 120k-triangle mesh and a 200-
# triangle one use the same working set.
MAX_SAMPLES_PER_CHUNK = 4_000_000

NEAR_PLANE = 0.05           # centimetres in front of the eye


# --------------------------------------------------------------------------
# camera
# --------------------------------------------------------------------------

@dataclass
class Camera:
    """An orbit camera: a point to look at, and a direction and distance."""
    target: np.ndarray = field(
        default_factory=lambda: np.zeros(3, dtype=np.float64))
    distance: float = 300.0
    yaw: float = math.radians(215.0)
    pitch: float = math.radians(12.0)
    fov: float = math.radians(40.0)

    MIN_PITCH = math.radians(-89.0)
    MAX_PITCH = math.radians(89.0)

    def clone(self) -> "Camera":
        return Camera(self.target.copy(), self.distance, self.yaw, self.pitch,
                      self.fov)

    # ------------------------------------------------------------ movement

    def orbit(self, dyaw: float, dpitch: float) -> None:
        self.yaw = (self.yaw - dyaw) % (2 * math.pi)    # drag right, turn right
        self.pitch = min(self.MAX_PITCH, max(self.MIN_PITCH, self.pitch + dpitch))

    def zoom(self, factor: float) -> None:
        self.distance = float(min(max(self.distance * factor, 1e-3), 1e7))

    def pan(self, dx: float, dy: float) -> None:
        """Slide the target across the view plane, in screen-relative units."""
        _, right, up, _ = self.basis()
        speed = self.distance * math.tan(self.fov / 2) * 2
        self.target = self.target + right * (-dx * speed) + up * (dy * speed)

    # -------------------------------------------------------------- frames

    def eye(self) -> np.ndarray:
        cp = math.cos(self.pitch)
        direction = np.array([cp * math.cos(self.yaw),
                              cp * math.sin(self.yaw),
                              math.sin(self.pitch)])
        return self.target + direction * self.distance

    def basis(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """Eye position and the right / up / forward vectors of the view."""
        eye = self.eye()
        forward = self.target - eye
        length = np.linalg.norm(forward)
        forward = forward / length if length > 1e-9 else np.array([1.0, 0.0, 0.0])
        world_up = np.array([0.0, 0.0, 1.0])
        if abs(float(np.dot(forward, world_up))) > 0.999:
            world_up = np.array([0.0, 1.0, 0.0])
        # Unreal is left-handed; the other order shows everything mirrored,
        # which is easy to miss until a jersey has a name on it.
        right = np.cross(world_up, forward)
        right /= max(float(np.linalg.norm(right)), 1e-9)
        up = np.cross(forward, right)
        return eye, right, up, forward

    def frame(self, centre, radius: float) -> None:
        """Point the camera at a bounding sphere and back off to fit it."""
        self.target = np.asarray(centre, dtype=np.float64).copy()
        radius = max(float(radius), 1e-3)
        self.distance = radius / max(math.sin(self.fov / 2), 1e-3) * 1.05

    def frame_box(self, low, high, aspect: float = 1.0, padding: float = 1.06) -> None:
        """Fit an axis-aligned box exactly, rather than the sphere around it.

        A sphere is a poor fit for anything long or flat - a whole skyline, or
        a player standing with their arms out - and framing one leaves the
        model as a speck in the middle of the viewport. Backing off only as
        far as the furthest corner actually needs fills the frame instead.
        """
        low = np.asarray(low, dtype=np.float64)
        high = np.asarray(high, dtype=np.float64)
        self.target = (low + high) / 2
        _, right, up, forward = self.basis()

        grid = np.array(np.meshgrid([0, 1], [0, 1], [0, 1])).reshape(3, -1).T
        corners = np.where(grid.astype(bool), high, low) - self.target
        along = corners @ forward
        tan_up = math.tan(self.fov / 2)
        tan_right = tan_up * max(aspect, 1e-3)

        needed = [np.abs(corners @ right) / tan_right - along,
                  np.abs(corners @ up) / tan_up - along]
        span = float(np.linalg.norm(high - low))
        self.distance = float(max(np.max(needed) * padding, span * 0.01, 1e-3))


# --------------------------------------------------------------------------
# scene
# --------------------------------------------------------------------------

@dataclass
class Scene:
    """Everything the renderer draws, in Unreal coordinates.

    One mesh needs one texture, but a figure assembled from several - a head,
    a body and an outfit, each with its own material slots - needs one per
    triangle. `textures` and `triangle_textures` carry that; a scene that sets
    only `texture` behaves exactly as it always did.
    """
    positions: np.ndarray                       # (V, 3) float32
    indices: np.ndarray                         # (T, 3) uint32
    normals: np.ndarray | None = None           # (V, 3) float32
    uvs: np.ndarray | None = None               # (V, 2) float32
    colors: np.ndarray | None = None            # (V, 4) uint8
    texture: np.ndarray | None = None           # (H, W, 3) uint8
    textures: list | None = None                # [(H, W, 3) uint8 | None]
    triangle_textures: np.ndarray | None = None  # (T,) int, index into textures

    @property
    def multi_textured(self) -> bool:
        return bool(self.textures) and self.triangle_textures is not None

    @property
    def bounds(self) -> tuple[np.ndarray, float]:
        if not len(self.positions):
            return np.zeros(3), 1.0
        lo = self.positions.min(axis=0).astype(np.float64)
        hi = self.positions.max(axis=0).astype(np.float64)
        centre = (lo + hi) / 2
        radius = float(np.linalg.norm(hi - centre))
        return centre, max(radius, 1e-3)


@dataclass
class RenderOptions:
    shading: str = TEXTURED
    wireframe: bool = False
    background: tuple[int, int, int] = (34, 36, 40)
    supersample: int = 2                # 1 while dragging, 2 when settled
    vertex_colors: bool = False


# --------------------------------------------------------------------------
# lighting
# --------------------------------------------------------------------------

# A key light over the viewer's shoulder, a dimmer fill from the other side,
# and enough ambient that nothing reads as pure black. Directions are in view
# space, so the rig follows the camera and a model never orbits into shadow.
_KEY_DIRECTION = np.array([-0.35, 0.45, -0.82])
_FILL_DIRECTION = np.array([0.55, -0.25, -0.79])
_KEY_STRENGTH = 0.78
_FILL_STRENGTH = 0.28
_AMBIENT = 0.26


def _shade(view_normals: np.ndarray) -> np.ndarray:
    """Lambert term per pixel from normals already in view space."""
    key = np.clip(view_normals @ _KEY_DIRECTION, 0.0, None) * _KEY_STRENGTH
    fill = np.clip(view_normals @ _FILL_DIRECTION, 0.0, None) * _FILL_STRENGTH
    return np.clip(key + fill + _AMBIENT, 0.0, 1.0)


def project(points: np.ndarray, camera: Camera, width: int, height: int
            ) -> tuple[np.ndarray, np.ndarray]:
    """Project world points to pixels, with a mask of the ones in front.

    Overlays drawn on top of the frame - the skeleton, say - need the same
    projection the rasteriser used, without going through it.
    """
    points = np.atleast_2d(np.asarray(points, dtype=np.float64))
    eye, right, up, forward = camera.basis()
    view = (points - eye) @ np.stack([right, up, forward]).T
    depth = view[:, 2]
    ahead = depth > NEAR_PLANE
    safe = np.maximum(depth, NEAR_PLANE)
    focal = 1.0 / math.tan(camera.fov / 2)
    aspect = max(width, 1) / max(height, 1)
    x = (view[:, 0] / safe * (focal / aspect) * 0.5 + 0.5) * width
    y = (0.5 - view[:, 1] / safe * focal * 0.5) * height
    return np.stack([x, y], axis=1), ahead


# --------------------------------------------------------------------------
# near-plane clipping
# --------------------------------------------------------------------------

def _clip_near(view: np.ndarray, tris: np.ndarray
               ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Clip triangles against the near plane.

    Returns the clipped corner positions in view space, the barycentric
    weights of each new corner against the original triangle, and the index of
    the triangle each output came from. Everything downstream interpolates
    through those weights, so clipping never has to know what the attributes
    are.
    """
    corners = view[tris]                                    # (T, 3, 3)
    behind = corners[:, :, 2] <= NEAR_PLANE
    count = behind.sum(axis=1)

    keep = count == 0
    out_pos = [corners[keep]]
    eye3 = np.eye(3, dtype=np.float32)
    out_bary = [np.broadcast_to(eye3, (int(keep.sum()), 3, 3)).copy()]
    out_source = [np.nonzero(keep)[0]]

    straddling = np.nonzero((count == 1) | (count == 2))[0]
    for t in straddling:
        polygon = _clip_polygon(corners[t], eye3)
        for i in range(1, len(polygon) - 1):
            out_pos.append(np.stack([polygon[0][0], polygon[i][0],
                                     polygon[i + 1][0]])[None])
            out_bary.append(np.stack([polygon[0][1], polygon[i][1],
                                      polygon[i + 1][1]])[None])
            out_source.append(np.array([t]))

    if len(out_pos) == 1:
        return out_pos[0], out_bary[0], out_source[0]
    return (np.concatenate(out_pos).astype(np.float32),
            np.concatenate(out_bary).astype(np.float32),
            np.concatenate(out_source))


def _clip_polygon(corners: np.ndarray, bary: np.ndarray) -> list[tuple]:
    """Sutherland-Hodgman against the single near plane."""
    polygon = [(corners[i], bary[i]) for i in range(3)]
    out: list[tuple] = []
    for i, (position, weights) in enumerate(polygon):
        previous_position, previous_weights = polygon[i - 1]
        inside = position[2] > NEAR_PLANE
        was_inside = previous_position[2] > NEAR_PLANE
        if inside != was_inside:
            span = position[2] - previous_position[2]
            t = 0.0 if abs(span) < 1e-9 else (NEAR_PLANE - previous_position[2]) / span
            out.append((previous_position + (position - previous_position) * t,
                        previous_weights + (weights - previous_weights) * t))
        if inside:
            out.append((position, weights))
    return out


# --------------------------------------------------------------------------
# rasteriser
# --------------------------------------------------------------------------

def _bucket(size: np.ndarray) -> np.ndarray:
    """Round each bounding-box side up to a power of two, at least one."""
    return np.maximum(1, 1 << np.ceil(np.log2(np.maximum(size, 1))).astype(np.int32))


class _Framebuffer:
    """Per-pixel winner of the depth test, and the weights to shade it with."""

    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self.depth = np.full(width * height, np.inf, dtype=np.float32)
        self.triangle = np.full(width * height, -1, dtype=np.int32)
        self.bary = np.zeros((width * height, 3), dtype=np.float32)

    def merge(self, pixels: np.ndarray, depth: np.ndarray, triangle: np.ndarray,
              bary: np.ndarray) -> None:
        """Resolve duplicates inside this batch, then against what is already there."""
        if not pixels.size:
            return
        order = np.lexsort((depth, pixels))
        pixels, depth = pixels[order], depth[order]
        triangle, bary = triangle[order], bary[order]
        first = np.empty(pixels.size, dtype=bool)
        first[0] = True
        np.not_equal(pixels[1:], pixels[:-1], out=first[1:])
        pixels, depth = pixels[first], depth[first]
        triangle, bary = triangle[first], bary[first]

        closer = depth < self.depth[pixels]
        pixels = pixels[closer]
        self.depth[pixels] = depth[closer]
        self.triangle[pixels] = triangle[closer]
        self.bary[pixels] = bary[closer]


def _rasterise(screen: np.ndarray, inv_w: np.ndarray, width: int, height: int
               ) -> _Framebuffer:
    """Fill a framebuffer from triangles already projected to screen space.

    `screen` is (T, 3, 2) pixel coordinates and `inv_w` is (T, 3) reciprocal
    view depth, which is what makes the interpolation perspective-correct.
    """
    buffer = _Framebuffer(width, height)
    if not len(screen):
        return buffer

    x0, y0 = screen[:, 0, 0], screen[:, 0, 1]
    x1, y1 = screen[:, 1, 0], screen[:, 1, 1]
    x2, y2 = screen[:, 2, 0], screen[:, 2, 1]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)

    lo_x = np.clip(np.floor(screen[:, :, 0].min(axis=1)), 0, width - 1).astype(np.int32)
    hi_x = np.clip(np.ceil(screen[:, :, 0].max(axis=1)), 0, width - 1).astype(np.int32)
    lo_y = np.clip(np.floor(screen[:, :, 1].min(axis=1)), 0, height - 1).astype(np.int32)
    hi_y = np.clip(np.ceil(screen[:, :, 1].max(axis=1)), 0, height - 1).astype(np.int32)

    visible = (np.abs(area) > 1e-9) & (hi_x >= lo_x) & (hi_y >= lo_y)
    visible &= (screen[:, :, 0].max(axis=1) >= 0) & (screen[:, :, 0].min(axis=1) < width)
    visible &= (screen[:, :, 1].max(axis=1) >= 0) & (screen[:, :, 1].min(axis=1) < height)
    candidates = np.nonzero(visible)[0]
    if not candidates.size:
        return buffer

    box_w = _bucket(hi_x[candidates] - lo_x[candidates] + 1)
    box_h = _bucket(hi_y[candidates] - lo_y[candidates] + 1)

    for shape in np.unique(np.stack([box_w, box_h], axis=1), axis=0):
        bw, bh = int(shape[0]), int(shape[1])
        members = candidates[(box_w == bw) & (box_h == bh)]
        samples = bw * bh
        step = max(1, MAX_SAMPLES_PER_CHUNK // samples)
        grid_x = np.tile(np.arange(bw, dtype=np.int32), bh)
        grid_y = np.repeat(np.arange(bh, dtype=np.int32), bw)
        for start in range(0, members.size, step):
            _rasterise_bucket(buffer, screen, inv_w, area,
                              members[start:start + step], lo_x, lo_y,
                              grid_x, grid_y, width, height)
    return buffer


def _rasterise_bucket(buffer: _Framebuffer, screen: np.ndarray, inv_w: np.ndarray,
                      area: np.ndarray, members: np.ndarray, lo_x: np.ndarray,
                      lo_y: np.ndarray, grid_x: np.ndarray, grid_y: np.ndarray,
                      width: int, height: int) -> None:
    px = lo_x[members][:, None] + grid_x[None, :]
    py = lo_y[members][:, None] + grid_y[None, :]
    inside_view = (px < width) & (py < height)

    sx = px + 0.5
    sy = py + 0.5
    tri = screen[members]
    x0, y0 = tri[:, 0, 0][:, None], tri[:, 0, 1][:, None]
    x1, y1 = tri[:, 1, 0][:, None], tri[:, 1, 1][:, None]
    x2, y2 = tri[:, 2, 0][:, None], tri[:, 2, 1][:, None]

    # Edge functions, normalised so the winding does not matter: a triangle
    # facing away simply has a negative area and all three flip with it.
    sign = np.where(area[members] < 0, -1.0, 1.0)[:, None]
    w0 = ((x2 - x1) * (sy - y1) - (y2 - y1) * (sx - x1)) * sign
    w1 = ((x0 - x2) * (sy - y2) - (y0 - y2) * (sx - x2)) * sign
    w2 = ((x1 - x0) * (sy - y0) - (y1 - y0) * (sx - x0)) * sign

    covered = inside_view & (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
    if not covered.any():
        return

    total = np.abs(area[members])[:, None]
    rows, cols = np.nonzero(covered)
    b0 = (w0[rows, cols] / total[rows, 0])
    b1 = (w1[rows, cols] / total[rows, 0])
    b2 = np.clip(1.0 - b0 - b1, 0.0, 1.0)

    weights = inv_w[members][rows]
    reciprocal = b0 * weights[:, 0] + b1 * weights[:, 1] + b2 * weights[:, 2]
    depth = 1.0 / np.maximum(reciprocal, 1e-12)

    # Perspective-correct barycentrics, ready for shading to interpolate with.
    bary = np.stack([b0 * weights[:, 0], b1 * weights[:, 1],
                     b2 * weights[:, 2]], axis=1)
    bary *= depth[:, None]

    pixels = py[rows, cols].astype(np.int64) * width + px[rows, cols]
    buffer.merge(pixels, depth.astype(np.float32), members[rows].astype(np.int32),
                 bary.astype(np.float32))


# --------------------------------------------------------------------------
# texture sampling
# --------------------------------------------------------------------------

def _sample(texture: np.ndarray, uv: np.ndarray) -> np.ndarray:
    """Bilinear lookup, wrapping like the game's own samplers do."""
    height, width = texture.shape[:2]
    u = uv[:, 0] * width - 0.5
    v = uv[:, 1] * height - 0.5
    x0 = np.floor(u).astype(np.int64)
    y0 = np.floor(v).astype(np.int64)
    fx = (u - x0)[:, None]
    fy = (v - y0)[:, None]
    x1, y1 = x0 + 1, y0 + 1
    x0 %= width
    x1 %= width
    y0 %= height
    y1 %= height
    top = texture[y0, x0] * (1 - fx) + texture[y0, x1] * fx
    bottom = texture[y1, x0] * (1 - fx) + texture[y1, x1] * fx
    return top * (1 - fy) + bottom * fy


# --------------------------------------------------------------------------
# the renderer
# --------------------------------------------------------------------------

def render(scene: Scene, camera: Camera, width: int, height: int,
           options: RenderOptions | None = None) -> np.ndarray:
    """Draw the scene and return an (H, W, 3) uint8 image."""
    options = options or RenderOptions()
    scale = max(1, int(options.supersample))
    w, h = max(1, width) * scale, max(1, height) * scale

    image = np.empty((h * w, 3), dtype=np.float32)
    image[:] = np.array(options.background, dtype=np.float32) / 255.0

    eye, right, up, forward = camera.basis()
    rotation = np.stack([right, up, forward]).astype(np.float32)
    view = (scene.positions.astype(np.float32) - eye.astype(np.float32)) @ rotation.T

    positions, weights, source = _clip_near(view, scene.indices.astype(np.int64))
    if len(positions):
        focal = 1.0 / math.tan(camera.fov / 2)
        aspect = w / h
        depth = np.maximum(positions[:, :, 2], NEAR_PLANE)
        ndc_x = positions[:, :, 0] / depth * (focal / aspect)
        ndc_y = positions[:, :, 1] / depth * focal
        screen = np.stack([(ndc_x * 0.5 + 0.5) * w, (0.5 - ndc_y * 0.5) * h], axis=2)
        buffer = _rasterise(screen.astype(np.float32), (1.0 / depth).astype(np.float32),
                            w, h)
        _shade_pixels(image, buffer, scene, weights, source, rotation, options,
                      screen)

    frame = np.clip(image, 0.0, 1.0).reshape(h, w, 3)
    if scale > 1:
        frame = frame.reshape(height, scale, width, scale, 3).mean(axis=(1, 3))
    return (frame * 255.0 + 0.5).astype(np.uint8)


def _shade_pixels(image: np.ndarray, buffer: _Framebuffer, scene: Scene,
                  weights: np.ndarray, source: np.ndarray, rotation: np.ndarray,
                  options: RenderOptions, screen: np.ndarray) -> None:
    hit = np.nonzero(buffer.triangle >= 0)[0]
    if not hit.size:
        return
    fragment = buffer.triangle[hit]
    bary = buffer.bary[hit]

    # Weights are against the clipped corner; fold in the corner's own weights
    # against the original triangle to land back on the source vertices.
    corner_weights = weights[fragment]                    # (P, 3, 3)
    vertex_weights = np.einsum("pc,pcv->pv", bary, corner_weights)
    corners = scene.indices[source[fragment]].astype(np.int64)   # (P, 3)

    shading = options.shading
    if shading == FLAT or scene.normals is None:
        triangle_positions = scene.positions[corners].astype(np.float32)
        normals = np.cross(triangle_positions[:, 1] - triangle_positions[:, 0],
                           triangle_positions[:, 2] - triangle_positions[:, 0])
    else:
        normals = np.einsum("pv,pvc->pc", vertex_weights,
                            scene.normals[corners].astype(np.float32))
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(lengths, 1e-8)

    view_normals = normals @ rotation.T
    # Two-sided: a surface facing away is lit as though it faced the viewer,
    # so the inside of an open mesh reads as geometry instead of a black hole.
    flip = view_normals[:, 2] > 0
    view_normals[flip] *= -1.0

    if shading == NORMALS:
        colour = view_normals * 0.5 + 0.5
    else:
        colour = np.ones((hit.size, 3), dtype=np.float32) * 0.72
        if shading == TEXTURED and scene.uvs is not None and scene.multi_textured:
            uv = np.einsum("pv,pvc->pc", vertex_weights,
                           scene.uvs[corners].astype(np.float32))
            # One sample call per texture in play, rather than per pixel: the
            # figure is a handful of materials, and every pixel of a given one
            # is gathered in a single masked lookup.
            per_pixel = scene.triangle_textures[source[fragment]]
            for slot in np.unique(per_pixel):
                texture = scene.textures[slot] if 0 <= slot < len(scene.textures) else None
                if texture is None:
                    continue
                mask = per_pixel == slot
                colour[mask] = _sample(texture, uv[mask]).astype(np.float32) / 255.0
        elif shading == TEXTURED and scene.texture is not None and scene.uvs is not None:
            uv = np.einsum("pv,pvc->pc", vertex_weights,
                           scene.uvs[corners].astype(np.float32))
            colour = _sample(scene.texture, uv).astype(np.float32) / 255.0
        elif options.vertex_colors and scene.colors is not None:
            vertex = scene.colors[corners][:, :, :3].astype(np.float32) / 255.0
            colour = np.einsum("pv,pvc->pc", vertex_weights, vertex)
        colour = colour * _shade(view_normals)[:, None]

    if options.wireframe:
        px = (hit % buffer.width).astype(np.float32) + 0.5
        py = (hit // buffer.width).astype(np.float32) + 0.5
        colour = _overlay_wireframe(colour, px, py, screen[fragment])

    image[hit] = colour


def _overlay_wireframe(colour: np.ndarray, px: np.ndarray, py: np.ndarray,
                       screen: np.ndarray) -> np.ndarray:
    """Darken pixels close to a triangle edge, one pixel wide at any depth.

    The distance to each edge is measured in screen space from the pixel
    itself rather than reused from the shading weights: those are
    perspective-correct, which is right for interpolating an attribute and
    wrong for measuring a distance on screen. A steeply angled triangle would
    otherwise get a wireframe that thickens towards its far end.
    """
    edge_distance = []
    for a, b in ((1, 2), (2, 0), (0, 1)):
        ax, ay = screen[:, a, 0], screen[:, a, 1]
        bx, by = screen[:, b, 0], screen[:, b, 1]
        dx, dy = bx - ax, by - ay
        length = np.maximum(np.hypot(dx, dy), 1e-6)
        edge_distance.append(np.abs(dx * (ay - py) - dy * (ax - px)) / length)
    closest = np.min(np.stack(edge_distance, axis=1), axis=1)
    edge = np.clip(1.0 - closest, 0.0, 1.0)[:, None]
    return colour * (1.0 - edge) + np.float32(0.08) * edge
