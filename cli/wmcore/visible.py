"""The visible grid watermark: a repeating tiled text layer (a horizontal lattice,
odd rows offset by half a tile, the text of each tile turned by `angle`) where
every tile gets its own random position offset, opacity, and rotation
(per-tile jitter breaks the FFT-periodicity a perfectly regular grid would
have, which is what makes averaging-based removal attacks work).
"""

import math
import random

import numpy as np
from PIL import Image, ImageDraw

from .primitives import derive_seed, load_font


_INK_PAD = 4          # px around the ink: bicubic reads 2 px either side of a sample, plus rounding of the box


def _rotate_geometry(w, h, angle):
    """(matrix, nw, nh): the affine matrix (output pixel -> source pixel) and the output size that
    Image.rotate(angle, expand=True) uses for a w x h image. Same arithmetic as Pillow's (so same floats)."""
    a = -math.radians(angle % 360.0)
    m = [round(math.cos(a), 15), round(math.sin(a), 15), 0.0, round(-math.sin(a), 15), round(math.cos(a), 15), 0.0]

    def apply(x, y):
        return m[0] * x + m[1] * y + m[2], m[3] * x + m[4] * y + m[5]

    m[2], m[5] = apply(-w / 2, -h / 2)
    m[2] += w / 2
    m[5] += h / 2
    pts = [apply(x, y) for x, y in ((0, 0), (w, 0), (w, h), (0, h))]
    nw = math.ceil(max(p[0] for p in pts)) - math.floor(min(p[0] for p in pts))
    nh = math.ceil(max(p[1] for p in pts)) - math.floor(min(p[1] for p in pts))
    m[2], m[5] = apply(-(nw - w) / 2.0, -(nh - h) / 2.0)
    return m, nw, nh


def _rotate_ink(tile, angle, ink_box):
    """What tile.rotate(angle, expand=True, resample=BICUBIC) gives, but computing only the part of the output
    that can hold ink. Returns (patch, (ox, oy), (nw, nh)): the patch, where its top-left corner sits inside the full
    rotated image, and that image's size; everything of the full image outside the patch is fully transparent, so
    compositing the patch alone changes exactly the pixels compositing the whole rotated tile would. A tile is mostly
    empty (the text is ~230 x 36 px in a ~255 x 255 one) and rotating it whole was 90% of the time of a layer."""
    w, h = tile.size
    m, nw, nh = _rotate_geometry(w, h, angle)
    (a, b, c, d, e, f), det = m, m[0] * m[4] - m[1] * m[3]
    x0, y0, x1, y1 = ink_box
    corners = [(x0 - _INK_PAD, y0 - _INK_PAD), (x1 + _INK_PAD, y0 - _INK_PAD), (x1 + _INK_PAD, y1 + _INK_PAD), (x0 - _INK_PAD, y1 + _INK_PAD)]
    # source -> output is the inverse of the affine: out = A^-1 (src - t)
    outs = [((e * (sx - c) - b * (sy - f)) / det, (-d * (sx - c) + a * (sy - f)) / det) for sx, sy in corners]
    ox0 = max(0, math.floor(min(p[0] for p in outs)) - 1)
    oy0 = max(0, math.floor(min(p[1] for p in outs)) - 1)
    ox1 = min(nw, math.ceil(max(p[0] for p in outs)) + 1)
    oy1 = min(nh, math.ceil(max(p[1] for p in outs)) + 1)
    if ox1 <= ox0 or oy1 <= oy0:
        return None, (0, 0), (nw, nh)
    shifted = (a, b, c + a * ox0 + b * oy0, d, e, f + d * ox0 + e * oy0)
    patch = tile.transform((ox1 - ox0, oy1 - oy0), Image.AFFINE, shifted, Image.BICUBIC)
    return patch, (ox0, oy0), (nw, nh)


_fast_rotate_ok = None


def _fast_rotate_matches_pillow():
    """Does _rotate_ink() reproduce this Pillow's rotate() exactly? Checked once on a small tile at a few angles, so that a
    Pillow that changes rotate()'s arithmetic makes the layer builder fall back to rotate() and not to different pixels."""
    global _fast_rotate_ok
    if _fast_rotate_ok is None:
        try:
            tile = Image.new("RGBA", (61, 61), (0, 0, 0, 0))
            ImageDraw.Draw(tile).rectangle((8, 26, 52, 35), fill=(255, 255, 255, 200))
            ok = True
            for ang in (23.5, 38.0, -7.25, 91.5):
                full = tile.rotate(ang, expand=True, resample=Image.BICUBIC)
                patch, (ox, oy), size = _rotate_ink(tile, ang, tile.getbbox())
                mine = Image.new("RGBA", size, (0, 0, 0, 0))
                mine.paste(patch, (ox, oy))
                ok = ok and full.size == size and full.tobytes() == mine.tobytes()
            _fast_rotate_ok = ok
        except Exception:                                  # any surprise from a future Pillow: use rotate()
            _fast_rotate_ok = False
    return _fast_rotate_ok


def _build_grid_layer(
    size,
    text,
    font_size,
    opacity,
    angle,
    spacing,
    font_path,
    seed,
    jitter_pos,
    jitter_opacity,
    jitter_angle,
):
    """Build a transparent RGBA layer with `text` repeated in a jittered
    grid, reproducible from `seed`. This is the plain, non-adaptive grid
    builder; create_watermark_layer() below calls it twice (base + infill)
    for adaptive placement, so both grids share this exact tiling logic.

    The lattice is laid out as if on a square canvas of side `diagonal` whose middle width x height is kept (that is what
    the first version did, and what fixes where every tile goes and which random numbers it gets). Now only the kept window
    is allocated (width x height x 4 bytes: 48 MB at 12 MP, where the square was 121 MB) and a tile that cannot touch it is
    drawn from the random generator but not rendered. The pixels are the same as before for the same seed.
    """
    rng = random.Random(seed)
    width, height = size
    diagonal = int(math.hypot(width, height)) + spacing * 2
    left = (diagonal - width) // 2
    top = (diagonal - height) // 2
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    font = load_font(font_size, font_path)

    # Measure the text once so each tile canvas is sized correctly.
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = probe.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tile_size = int(math.hypot(tw, th)) + 24
    reach = tile_size * math.sqrt(2) / 2 + 3          # no rotation of the tile extends further than this from its centre
    fast = _fast_rotate_matches_pillow()

    row = 0
    for y in range(0, diagonal, spacing):
        offset_x = (spacing // 2) if row % 2 else 0
        for x in range(-spacing, diagonal + spacing, spacing):
            dx = rng.uniform(-jitter_pos, jitter_pos) * spacing
            dy = rng.uniform(-jitter_pos, jitter_pos) * spacing
            tile_angle = angle + rng.uniform(-jitter_angle, jitter_angle)
            tile_opacity = max(0, min(255, opacity + rng.randint(-jitter_opacity, jitter_opacity)))

            cx, cy = x + offset_x + dx - left, y + dy - top             # the tile's centre, in the kept window
            if cx + reach <= 0 or cx - reach >= width or cy + reach <= 0 or cy - reach >= height:
                continue

            tile = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
            tdraw = ImageDraw.Draw(tile)
            tdraw.text(
                ((tile_size - tw) // 2 - bbox[0], (tile_size - th) // 2 - bbox[1]),
                text,
                font=font,
                fill=(255, 255, 255, tile_opacity),
            )
            if fast and tile_angle % 90:                                  # (rotate() has exact fast paths at 0/90/180/270)
                ink = tile.getbbox()
                if ink is None:
                    continue                                              # nothing drawn (opacity 0): nothing to composite
                patch, (ox, oy), (nw, nh) = _rotate_ink(tile, tile_angle, ink)
                if patch is None:
                    continue
            else:
                patch, (ox, oy) = tile.rotate(tile_angle, expand=True, resample=Image.BICUBIC), (0, 0)
                nw, nh = patch.size

            px = int(x + offset_x + dx - nw / 2) - left
            py = int(y + dy - nh / 2) - top
            layer.alpha_composite(patch, (px + ox, py + oy))
        row += 1

    return layer


def create_watermark_layer(
    size,
    text,
    font_size=36,
    opacity=90,
    angle=30,
    spacing=250,
    font_path=None,
    seed=None,
    jitter_pos=0.35,
    jitter_opacity=40,
    jitter_angle=8,
    sensitivity_map=None,
    adaptive_strength=0.6,
    infill_spacing_divisor=2.0,
):
    """Build the watermark layer for one image/frame - a plain jittered grid
    (see _build_grid_layer), optionally with a second, denser grid layered
    on top wherever `sensitivity_map` (see adaptive.py) says removal is
    likely to be hard to hide cleanly (faces, high-detail regions).

    The infill grid is masked by `sensitivity_map * adaptive_strength` and
    alpha-composited over the base grid, using its own derived seed (not
    the same seed reused - an identical pattern stamped twice would look
    like one bolder grid at the same jitter, not two independent ones).
    Outside the mask the infill layer's alpha is ~0, so the result is
    pixel-for-pixel identical to the non-adaptive path there.

    `sensitivity_map`, if given, must be an (height, width) float array in
    0..1 matching `size`. When None (the default), this is exactly the old
    single-grid behavior.
    """
    base_layer = _build_grid_layer(
        size, text, font_size, opacity, angle, spacing, font_path, seed,
        jitter_pos, jitter_opacity, jitter_angle,
    )
    if sensitivity_map is None or adaptive_strength <= 0:
        return base_layer

    width, height = size
    mask = np.clip(sensitivity_map, 0, 1).astype(np.float32)
    if mask.shape != (height, width):
        raise ValueError(
            f"sensitivity_map shape {mask.shape} does not match image size "
            f"(height={height}, width={width}) - build it from an array of "
            "this same image/frame."
        )
    mask *= float(np.clip(adaptive_strength, 0, 1))

    infill_spacing = int(max(24, spacing / max(1.0, infill_spacing_divisor)))
    infill_seed = derive_seed(seed, "adaptive-infill")
    infill_layer = _build_grid_layer(
        size, text, font_size, opacity, angle, infill_spacing, font_path, infill_seed,
        jitter_pos, jitter_opacity, jitter_angle,
    )

    # Only the alpha channel is scaled by the mask, so only it is widened to float (the RGB bytes stay as they are: a
    # float32 copy of the whole layer was 4x its size, ~190 MB at 12 MP).
    infill_arr = np.array(infill_layer)                    # copy, not a view
    infill_arr[..., 3] = np.clip(infill_arr[..., 3].astype(np.float32) * mask, 0, 255).astype(np.uint8)
    infill_layer = Image.fromarray(infill_arr, "RGBA")

    return Image.alpha_composite(base_layer, infill_layer)
