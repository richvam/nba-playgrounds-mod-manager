"""Block-compression encoders (BC1/BC3/BC4/BC5) built on numpy.

Imported artwork has to go back into the exact pixel format the game cooked, so
that the rebuilt .uasset keeps its original byte length. Encoding uses a
bounding-box endpoint fit with a small inset, which is the standard fast method
and is visually indistinguishable from the originals for this kind of artwork.
"""

from __future__ import annotations

import numpy as np
from PIL import Image

_SHIFT2 = (2 * np.arange(16)).astype(np.uint32)
_SHIFT3 = (3 * np.arange(16)).astype(np.uint64)

# quantised position along the endpoint line -> BC1 palette index
_BC1_LUT = np.array([1, 3, 2, 0], dtype=np.uint32)
# quantised position -> BC4 palette index (8-value mode)
_BC4_LUT = np.array([1, 7, 6, 5, 4, 3, 2, 0], dtype=np.uint64)


def _to_blocks(arr: np.ndarray, bw: int = 4, bh: int = 4) -> np.ndarray:
    """(H, W, C) image -> (num_blocks, bw*bh, C) in row-major block order."""
    h, w = arr.shape[:2]
    pad_h, pad_w = (-h) % bh, (-w) % bw
    if pad_h or pad_w:
        arr = np.pad(arr, ((0, pad_h), (0, pad_w), (0, 0)), mode="edge")
    h2, w2 = arr.shape[:2]
    tiled = arr.reshape(h2 // bh, bh, w2 // bw, bw, arr.shape[2]).transpose(0, 2, 1, 3, 4)
    return np.ascontiguousarray(tiled).reshape(-1, bh * bw, arr.shape[2])


def _quant565(c: np.ndarray) -> np.ndarray:
    r = np.clip(np.rint(c[:, 0] * (31.0 / 255.0)), 0, 31).astype(np.uint32)
    g = np.clip(np.rint(c[:, 1] * (63.0 / 255.0)), 0, 63).astype(np.uint32)
    b = np.clip(np.rint(c[:, 2] * (31.0 / 255.0)), 0, 31).astype(np.uint32)
    return (r << 11) | (g << 5) | b


def _dequant565(v: np.ndarray) -> np.ndarray:
    r = (v >> 11) & 31
    g = (v >> 5) & 63
    b = v & 31
    return np.stack([(r << 3) | (r >> 2),
                     (g << 2) | (g >> 4),
                     (b << 3) | (b >> 2)], axis=1).astype(np.float32)


def _weights(f: np.ndarray, e0: np.ndarray, e1: np.ndarray) -> np.ndarray:
    """Per-pixel blend weight toward e0, quantised to the 4 palette slots."""
    axis = e0 - e1
    length2 = (axis * axis).sum(1)
    nonzero = length2 > 0
    projected = ((f - e1[:, None, :]) * axis[:, None, :]).sum(-1)
    t = np.zeros(f.shape[:2], dtype=np.float32)
    np.divide(projected, length2[:, None], out=t, where=nonzero[:, None])
    return np.clip(np.rint(t * 3.0), 0, 3) / 3.0


def _refit(f: np.ndarray, w: np.ndarray, e0: np.ndarray, e1: np.ndarray):
    """Least-squares endpoints for fixed weights: min sum||c - (w*e0 + (1-w)*e1)||."""
    iw = 1.0 - w
    a = (w * w).sum(1)
    b = (w * iw).sum(1)
    c = (iw * iw).sum(1)
    va = (w[:, :, None] * f).sum(1)
    vb = (iw[:, :, None] * f).sum(1)

    det = a * c - b * b
    ok = np.abs(det) > 1e-6
    inv = np.zeros_like(det)
    np.divide(1.0, det, out=inv, where=ok)

    n0 = (c[:, None] * va - b[:, None] * vb) * inv[:, None]
    n1 = (a[:, None] * vb - b[:, None] * va) * inv[:, None]
    keep = ok[:, None]
    return (np.where(keep, np.clip(n0, 0, 255), e0),
            np.where(keep, np.clip(n1, 0, 255), e1))


def _color_block(blocks_rgb: np.ndarray) -> np.ndarray:
    """(N, 16, 3) uint8 -> (N, 8) uint8 BC1 colour blocks.

    A bounding-box fit alone loses the original endpoints when the input was
    already block-compressed, so two least-squares refinement passes follow it.
    Endpoints are ordered c0 >= c1, keeping standalone BC1 in opaque 4-colour
    mode; a degenerate block (c0 == c1) selects index 1, which is that same
    colour in 3-colour mode too - never the transparent slot.
    """
    f = blocks_rgb.astype(np.float32)
    e0, e1 = f.max(1), f.min(1)
    for _ in range(2):
        e0, e1 = _refit(f, _weights(f, e0, e1), e0, e1)

    c0, c1 = _quant565(e0), _quant565(e1)
    # Keep 4-colour mode: the packed endpoint order decides the BC1 block mode.
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)

    k = (_weights(f, _dequant565(c0), _dequant565(c1)) * 3.0).astype(np.intp)
    bits = np.bitwise_or.reduce(_BC1_LUT[k] << _SHIFT2, axis=1)

    out = np.empty((f.shape[0], 8), dtype=np.uint8)
    out[:, 0] = c0 & 0xFF
    out[:, 1] = (c0 >> 8) & 0xFF
    out[:, 2] = c1 & 0xFF
    out[:, 3] = (c1 >> 8) & 0xFF
    for i in range(4):
        out[:, 4 + i] = (bits >> np.uint32(8 * i)) & np.uint32(0xFF)
    return out


def _alpha_block(blocks_c: np.ndarray) -> np.ndarray:
    """(N, 16) uint8 single channel -> (N, 8) uint8 BC4 blocks."""
    f = blocks_c.astype(np.float32)
    a0, a1 = f.max(1), f.min(1)
    span = a0 - a1
    nonzero = span > 0
    t = np.zeros(f.shape, dtype=np.float32)
    np.divide(f - a1[:, None], span[:, None], out=t, where=nonzero[:, None])

    k = np.clip(np.rint(t * 7.0), 0, 7).astype(np.intp)
    bits = np.bitwise_or.reduce(_BC4_LUT[k] << _SHIFT3, axis=1)

    out = np.empty((f.shape[0], 8), dtype=np.uint8)
    out[:, 0] = a0.astype(np.uint8)
    out[:, 1] = a1.astype(np.uint8)
    for i in range(6):
        out[:, 2 + i] = (bits >> np.uint64(8 * i)) & np.uint64(0xFF)
    return out


def encode(pixel_format: str, img: Image.Image) -> bytes:
    """Encode an RGBA image to raw payload bytes for `pixel_format`."""
    arr = np.asarray(img.convert("RGBA"), dtype=np.uint8)

    if pixel_format == "PF_B8G8R8A8":
        return np.ascontiguousarray(arr[:, :, [2, 1, 0, 3]]).tobytes()

    blocks = _to_blocks(arr)
    if pixel_format == "PF_DXT1":
        return _color_block(blocks[:, :, :3]).tobytes()
    if pixel_format == "PF_DXT5":
        return np.concatenate([_alpha_block(blocks[:, :, 3]),
                               _color_block(blocks[:, :, :3])], axis=1).tobytes()
    if pixel_format == "PF_BC4":
        return _alpha_block(blocks[:, :, 0]).tobytes()
    if pixel_format == "PF_BC5":
        return np.concatenate([_alpha_block(blocks[:, :, 0]),
                               _alpha_block(blocks[:, :, 1])], axis=1).tobytes()
    raise ValueError(f"no encoder for {pixel_format}")
