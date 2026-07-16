"""A deliberately simple NumPy software rasterizer -- no GPU, no new
third-party rendering dependency. Enough to judge a building's silhouette,
roofline, and texture at a glance; not a beauty renderer (no
anti-aliasing, no smooth shading).
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import numpy as np


def _edge_function(ax, ay, bx, by, px, py):
    return (px - ax) * (by - ay) - (py - ay) * (bx - ax)


def render_to_rgba(
    positions: np.ndarray,
    uvs: np.ndarray,
    faces: np.ndarray,
    texture: np.ndarray,
    width: int,
    height: int,
) -> np.ndarray:
    """Orthographic projection (X, Y screen-mapped directly, Z used only for
    the depth buffer), single fixed light direction, nearest-neighbor
    texture sampling. `positions` are expected already in the [-1, 1] view
    volume on X/Y (camera setup and model-to-view transform are a later
    task's job, not this function's). Depth convention: smaller Z is nearer
    the camera (the buffer starts at +inf and only a strictly-smaller Z
    overwrites a pixel) -- callers feeding positions into this function
    must match that sense.
    """
    image = np.zeros((height, width, 4), dtype=np.uint8)
    depth = np.full((height, width), np.inf, dtype=np.float32)
    tex_h, tex_w = texture.shape[0], texture.shape[1]

    # A single fixed key light, angled up and to the right of the camera
    # (matching SC4's own game-camera lighting rather than a straight-on
    # headlight, so roofline/wall-facing differences stay visible).
    light_dir = np.array([0.4, 0.6, 0.7], dtype=np.float32)
    light_dir /= np.linalg.norm(light_dir)

    for face in faces:
        p0, p1, p2 = positions[face[0]], positions[face[1]], positions[face[2]]
        uv0, uv1, uv2 = uvs[face[0]], uvs[face[1]], uvs[face[2]]

        normal = np.cross(p1 - p0, p2 - p0)
        norm_len = np.linalg.norm(normal)
        if norm_len == 0:
            continue
        normal = normal / norm_len
        # Ambient + diffuse blend (not a hard floor/clamp): a hard
        # max(0.25, dot) only rescues faces angled away from the light, it
        # does nothing to lift the mid-brightness of a wall that faces the
        # light well but not perfectly, so front-facing geometry still
        # looks unexpectedly dull. Blending a 0.35 ambient term with the
        # diffuse term keeps that lift while still darkening faces angled
        # away from the light.
        ambient = 0.35
        diffuse = max(0.0, float(np.dot(normal, light_dir)))
        shade = ambient + (1 - ambient) * diffuse

        sx0, sy0 = (p0[0] + 1) * 0.5 * width, (1 - (p0[1] + 1) * 0.5) * height
        sx1, sy1 = (p1[0] + 1) * 0.5 * width, (1 - (p1[1] + 1) * 0.5) * height
        sx2, sy2 = (p2[0] + 1) * 0.5 * width, (1 - (p2[1] + 1) * 0.5) * height

        min_x = max(0, int(np.floor(min(sx0, sx1, sx2))))
        max_x = min(width - 1, int(np.ceil(max(sx0, sx1, sx2))))
        min_y = max(0, int(np.floor(min(sy0, sy1, sy2))))
        max_y = min(height - 1, int(np.ceil(max(sy0, sy1, sy2))))
        if min_x > max_x or min_y > max_y:
            continue

        area = _edge_function(sx0, sy0, sx1, sy1, sx2, sy2)
        if area == 0:
            continue

        for py in range(min_y, max_y + 1):
            for px in range(min_x, max_x + 1):
                cx, cy = px + 0.5, py + 0.5
                w0 = _edge_function(sx1, sy1, sx2, sy2, cx, cy) / area
                w1 = _edge_function(sx2, sy2, sx0, sy0, cx, cy) / area
                w2 = _edge_function(sx0, sy0, sx1, sy1, cx, cy) / area
                if w0 < 0 or w1 < 0 or w2 < 0:
                    continue

                z = w0 * p0[2] + w1 * p1[2] + w2 * p2[2]
                if z >= depth[py, px]:
                    continue

                u = w0 * uv0[0] + w1 * uv1[0] + w2 * uv2[0]
                v = w0 * uv0[1] + w1 * uv1[1] + w2 * uv2[1]
                tx = min(tex_w - 1, max(0, int(u * tex_w)))
                ty = min(tex_h - 1, max(0, int((1 - v) * tex_h)))
                texel = texture[ty, tx]
                if texel[3] == 0:
                    continue

                depth[py, px] = z
                image[py, px, 0:3] = (texel[0:3].astype(np.float32) * shade).astype(np.uint8)
                image[py, px, 3] = texel[3]

    return image


# Real SC4 building models are frequently a partial shell -- authors only
# model the 2-3 faces visible from the game's own fixed camera convention
# and texture the rest as transparent cutouts (confirmed by inspecting real
# S3D/FSH content: many models are just a roof + two walls, with the
# unmodeled faces genuinely absent, not a bug). A single fixed camera angle
# can end up looking at a model's unmodeled/cutout side, rendering as
# near-blank. These are the candidate angles tried per lot -- the one
# yielding the most non-transparent pixels is kept. (35, 25) is the
# original default and stays first so an unambiguous single-candidate call
# reproduces prior behavior exactly.
CANDIDATE_VIEW_ANGLES = [
    (35.0, 25.0), (-35.0, 25.0), (145.0, 25.0), (-145.0, 25.0),
    (35.0, 10.0), (-35.0, 10.0), (145.0, 10.0), (-145.0, 10.0),
]


def fit_to_view(positions: np.ndarray, yaw_deg: float = 35.0, pitch_deg: float = 25.0) -> np.ndarray:
    """Center a model on its own bounding box, rotate to a fixed elevated
    three-quarter angle (default yaw 35 deg, pitch 25 deg -- chosen to show
    roofline + two walls + texture, the cues this feature needs), then
    scale uniformly so the model fills the [-1, 1] view volume with a
    small margin. `yaw_deg`/`pitch_deg` are overridable so a caller can
    search `CANDIDATE_VIEW_ANGLES` for whichever angle actually shows a
    given model's modeled (non-cutout) faces.
    """
    center = (positions.min(axis=0) + positions.max(axis=0)) / 2.0
    centered = positions - center

    yaw = np.radians(yaw_deg)
    pitch = np.radians(pitch_deg)

    cos_y, sin_y = np.cos(yaw), np.sin(yaw)
    rot_yaw = np.array(
        [[cos_y, 0, sin_y], [0, 1, 0], [-sin_y, 0, cos_y]], dtype=np.float32
    )
    cos_p, sin_p = np.cos(pitch), np.sin(pitch)
    rot_pitch = np.array(
        [[1, 0, 0], [0, cos_p, -sin_p], [0, sin_p, cos_p]], dtype=np.float32
    )

    rotated = centered @ rot_yaw.T @ rot_pitch.T

    extent = np.abs(rotated).max()
    if extent == 0:
        return rotated
    scale = 0.9 / extent  # 0.9 leaves a small margin inside [-1, 1]
    return rotated * scale


def downsample_rgba(image: np.ndarray, factor: int) -> np.ndarray:
    """Box-downsample an (H*factor, W*factor, 4) RGBA image to (H, W, 4) --
    cheap anti-aliasing for render_to_rgba's hard, un-antialiased edges
    (render at `factor`x the final size, then call this). Averages in
    premultiplied-alpha space so a block mixing an opaque pixel with fully
    transparent neighbors keeps the opaque pixel's true color (just at
    reduced alpha) instead of a naive average dragging it toward black.
    """
    height = image.shape[0] // factor
    width = image.shape[1] // factor
    blocks = image.reshape(height, factor, width, factor, 4).astype(np.float32)

    # weighted_rgb = rgb * alpha (an alpha-weighted color, NOT divided by
    # 255 here -- that division belongs in the final average below, once
    # per output pixel, not once per source pixel, or the weighting
    # cancels itself out and produces a plain unweighted average instead.
    alpha = blocks[..., 3]
    weighted_rgb = blocks[..., :3] * alpha[..., None]

    alpha_sum = alpha.sum(axis=(1, 3))
    rgb_sum = weighted_rgb.sum(axis=(1, 3))

    safe_alpha_sum = np.where(alpha_sum == 0, 1.0, alpha_sum)
    rgb = rgb_sum / safe_alpha_sum[..., None]

    out = np.zeros((height, width, 4), dtype=np.uint8)
    out[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    out[..., 3] = np.clip(alpha_sum / (factor * factor), 0, 255).astype(np.uint8)
    return out


def encode_png(image: np.ndarray) -> bytes:
    """Minimal PNG encoder (stdlib zlib only, no Pillow dependency) --
    8-bit RGBA, no interlacing, one zlib-compressed IDAT.
    """
    height, width = image.shape[0], image.shape[1]

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload))

    signature = b"\x89PNG\r\n\x1a\n"
    # 8-bit depth, color type 6 (RGBA), no compression/filter/interlace variants.
    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))

    raw = bytearray()
    for row in range(height):
        raw.append(0)  # no filter
        raw.extend(image[row].tobytes())
    idat = chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    iend = chunk(b"IEND", b"")

    return signature + ihdr + idat + iend


def write_png(image: np.ndarray, path: Path) -> None:
    path.write_bytes(encode_png(image))
