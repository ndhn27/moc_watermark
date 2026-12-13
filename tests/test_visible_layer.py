"""The visible grid layer builder (wmcore/visible.py): it must give the SAME pixels as the straightforward version
(a tile at a time on a diagonal x diagonal canvas, each tile rotated whole), while allocating only the kept window and
rotating only the ink of the tiles that can show.

Before: a 12 MP layer took 3.4 s (91% of it rotating tiles, 528 of them, 58% outside the picture) and a 5500 x 5500 canvas
(121 MB, where 4000 x 3000 needs 48 MB). After: 0.8 s, window-sized canvas.
"""

import math
import random

import numpy as np
import pytest
from PIL import Image, ImageDraw

import wmcore
from wmcore import visible
from wmcore.primitives import load_font


def _reference_layer(size, text, font_size, opacity, angle, spacing, seed, jitter_pos, jitter_opacity, jitter_angle):
    """The builder as it was: the whole diagonal x diagonal canvas, every tile rotated whole, then the middle cropped."""
    rng = random.Random(seed)
    width, height = size
    diagonal = int(math.hypot(width, height)) + spacing * 2
    layer = Image.new("RGBA", (diagonal, diagonal), (0, 0, 0, 0))
    font = load_font(font_size, None)
    probe = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = probe.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tile_size = int(math.hypot(tw, th)) + 24
    row = 0
    for y in range(0, diagonal, spacing):
        offset_x = (spacing // 2) if row % 2 else 0
        for x in range(-spacing, diagonal + spacing, spacing):
            dx = rng.uniform(-jitter_pos, jitter_pos) * spacing
            dy = rng.uniform(-jitter_pos, jitter_pos) * spacing
            tile_angle = angle + rng.uniform(-jitter_angle, jitter_angle)
            tile_opacity = max(0, min(255, opacity + rng.randint(-jitter_opacity, jitter_opacity)))
            tile = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
            ImageDraw.Draw(tile).text(((tile_size - tw) // 2 - bbox[0], (tile_size - th) // 2 - bbox[1]), text, font=font,
                                      fill=(255, 255, 255, tile_opacity))
            tile = tile.rotate(tile_angle, expand=True, resample=Image.BICUBIC)
            layer.alpha_composite(tile, (int(x + offset_x + dx - tile.width / 2), int(y + dy - tile.height / 2)))
        row += 1
    left, top = (diagonal - width) // 2, (diagonal - height) // 2
    return layer.crop((left, top, left + width, top + height))


def _new_layer(size, text="@yourhandle", font_size=36, opacity=90, angle=30, spacing=250, seed=7,
               jitter_pos=0.35, jitter_opacity=40, jitter_angle=8):
    return visible._build_grid_layer(size, text, font_size, opacity, angle, spacing, None, seed,
                                     jitter_pos, jitter_opacity, jitter_angle)


CONFIGS = [
    dict(),                                                           # the CLI defaults
    dict(angle=0, jitter_angle=0),                                    # rotate() has exact fast paths here
    dict(angle=90, jitter_angle=0),
    dict(angle=-30, jitter_angle=20, opacity=10, jitter_opacity=40),  # opacity reaches 0 on some tiles
    dict(font_size=60, spacing=140, jitter_pos=0.5),
    dict(opacity=0, jitter_opacity=0),                                # nothing visible at all
]


@pytest.mark.parametrize("size", [(400, 300), (211, 333), (97, 61)])
@pytest.mark.parametrize("cfg", CONFIGS, ids=lambda c: ",".join(f"{k}={v}" for k, v in c.items()) or "defaults")
def test_the_layer_is_pixel_identical_to_the_straightforward_builder(size, cfg):
    args = dict(size=size, text="@yourhandle", font_size=cfg.get("font_size", 36), opacity=cfg.get("opacity", 90),
                angle=cfg.get("angle", 30), spacing=cfg.get("spacing", 250), seed=11, jitter_pos=cfg.get("jitter_pos", 0.35),
                jitter_opacity=cfg.get("jitter_opacity", 40), jitter_angle=cfg.get("jitter_angle", 8))
    assert np.array_equal(np.asarray(_new_layer(**args)), np.asarray(_reference_layer(**args)))


def test_the_adaptive_layer_is_unchanged_too():
    rng = np.random.default_rng(3)
    h, w = 240, 320
    sens = np.clip(rng.random((h, w)).astype(np.float32) * 1.3 - 0.1, 0, 1)
    got = np.asarray(wmcore.create_watermark_layer((w, h), "@yourhandle", seed=5, sensitivity_map=sens, adaptive_strength=0.6))

    base = _reference_layer((w, h), "@yourhandle", 36, 90, 30, 250, 5, 0.35, 40, 8)
    infill = _reference_layer((w, h), "@yourhandle", 36, 90, 30, 125, wmcore.derive_seed(5, "adaptive-infill"), 0.35, 40, 8)
    arr = np.array(infill, dtype=np.float32)                          # the old float32 copy of everything
    arr[..., 3] *= np.clip(sens, 0, 1) * 0.6
    want = np.asarray(Image.alpha_composite(base, Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGBA")))
    assert np.array_equal(got, want)


def test_no_canvas_bigger_than_the_layer_is_allocated(monkeypatch):
    sizes = []
    real_new = Image.new
    monkeypatch.setattr(visible.Image, "new", lambda mode, size, *a, **k: (sizes.append(size), real_new(mode, size, *a, **k))[1])
    _new_layer((900, 600))
    assert max(w * h for w, h in sizes) == 900 * 600                  # (the diagonal canvas was 1600 x 1600 here)


def test_tiles_that_cannot_show_are_not_rendered(monkeypatch):
    calls = []
    real = visible._rotate_ink
    monkeypatch.setattr(visible, "_rotate_ink", lambda *a, **k: (calls.append(1), real(*a, **k))[1])
    size, spacing = (960, 640), 250
    _new_layer(size, spacing=spacing)
    diagonal = int(math.hypot(*size)) + spacing * 2
    tiles = len(range(0, diagonal, spacing)) * len(range(-spacing, diagonal + spacing, spacing))
    assert 0 < len(calls) < 0.5 * tiles


def test_rotating_only_the_ink_equals_rotating_the_whole_tile():
    rng = random.Random(1)
    assert visible._fast_rotate_matches_pillow()
    for _ in range(60):
        tile = Image.new("RGBA", (rng.randint(40, 140), rng.randint(40, 140)), (0, 0, 0, 0))
        w, h = tile.size
        x0, y0 = rng.randint(2, w // 2), rng.randint(2, h // 2)
        ImageDraw.Draw(tile).rectangle((x0, y0, x0 + rng.randint(3, w // 2), y0 + rng.randint(3, h // 2)),
                                       fill=(255, 255, 255, rng.randint(1, 255)))
        angle = rng.uniform(-180, 180)
        full = tile.rotate(angle, expand=True, resample=Image.BICUBIC)
        patch, (ox, oy), size = visible._rotate_ink(tile, angle, tile.getbbox())
        mine = Image.new("RGBA", size, (0, 0, 0, 0))
        mine.paste(patch, (ox, oy))
        assert full.size == size and full.tobytes() == mine.tobytes(), angle


def test_a_pillow_whose_rotate_differs_gets_the_plain_rotate_not_different_pixels(monkeypatch):
    # If the self-check fails (a future Pillow changing rotate()'s arithmetic) the builder must fall back, and give the same pixels.
    want = np.asarray(_new_layer((300, 200), seed=4))
    monkeypatch.setattr(visible, "_fast_rotate_ok", False)
    assert np.array_equal(np.asarray(_new_layer((300, 200), seed=4)), want)
