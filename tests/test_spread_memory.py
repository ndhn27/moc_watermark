"""embed_spread_spectrum() works a strip of block rows at a time in float32 and never holds the picture as float64 DCT
blocks. Before that it needed ~140 bytes per pixel: a 12 MP photo peaked at 1.8 GB and a 24 MP one did not fit in 4 GB.

The rewrite is meant to be the same maths, not a new mark, so what is pinned here is: the same pixels as the whole-image
float64 DCT version it replaced (within one gray level on a handful of pixels, float32 rounding), the same result
whatever the strip size, and a memory ceiling that the old version missed by a factor of ~5.
"""

import tracemalloc

import numpy as np
import pytest
from PIL import Image

import wmcore
from wmcore import spread

KEY = 20261113
ALPHA = wmcore.DEFAULT_SS_ALPHA


def _photo_like(w, h, seed=1):
    """Smooth gradient + a textured lower half + a blown-out white corner: busy, flat and saturated blocks all present."""
    rng = np.random.default_rng(seed)
    yy = np.linspace(0, 1, h)[:, None] * np.ones((1, w))
    img = np.stack([90 + 80 * yy, 140 + 50 * yy, 200 - 40 * yy], -1) + rng.normal(0, 0.8, (h, w, 3))
    img[h // 2:] = 110 + rng.normal(0, 30, (h - h // 2, w, 3))
    img[: h // 5, : w // 3] = 255
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def _mostly_white(w=320, h=240):
    """So few usable blocks that the strength map has to bring saturated ones back (the one whole-image step)."""
    a = np.full((h, w, 3), 255, np.uint8)
    a[100:140, 60:140] = np.random.default_rng(4).integers(60, 200, (40, 80, 3))
    return Image.fromarray(a, "RGB")


def _reference_dct(img, text, key):
    """The whole-image float64 version this replaced, as an oracle: DCT every 8x8 block, return the coefficients and the
    luma/chroma planes. (Only the pieces the tests compare against; the strength logic is not duplicated here.)"""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float64)
    y, cb, cr = spread._rgb_to_y(rgb)
    blocks, bh, bw = spread._image_to_ss_blocks(y)
    dct = np.einsum("ij,abjk,kl->abil", spread._SS_C, blocks, spread._SS_CT)
    return dct, y, cb, cr, bh, bw


def _reference_embed(img, text, key, strength):
    dct, y, cb, cr, bh, bw = _reference_dct(img, text, key)
    pn = spread._ss_pn_vector(key, len(spread.SS_COEFF_POSITIONS))
    sign = spread._payload_sign_grid(text, bh, bw)
    dct[:, :, spread._SS_ROWS, spread._SS_COLS] += (strength * sign)[..., None] * pn[None, None, :]
    y_mod = spread._ss_blocks_to_image(np.einsum("ij,abjk,kl->abil", spread._SS_CT, dct, spread._SS_C))
    y_full = y.copy()
    y_full[: bh * spread.SS_BLOCK, : bw * spread.SS_BLOCK] = y_mod
    return np.clip(spread._ycbcr_to_rgb(y_full, cb, cr) + 0.5, 0, 255).astype(np.uint8)


CASES = {
    "photo-like": _photo_like(640, 480),
    "odd-size (leftover rows and columns)": _photo_like(203, 157, seed=2),
    "mostly-white (rescue path)": _mostly_white(),
}


@pytest.mark.parametrize("name", list(CASES))
@pytest.mark.parametrize("adaptive", [True, False], ids=["adaptive", "flat-alpha"])
def test_the_strip_write_is_the_whole_image_dct_write(name, adaptive):
    img, text = CASES[name].convert("RGBA"), "@me"
    strength = spread.spread_spectrum_block_strengths(img, text, KEY, ALPHA) if adaptive else ALPHA
    got = np.asarray(wmcore.embed_spread_spectrum(img, text, KEY, ALPHA, adaptive=adaptive).convert("RGB"))
    want = _reference_embed(img, text, KEY, strength)
    diff = np.abs(got.astype(np.int16) - want.astype(np.int16))
    assert diff.max() <= 1, "float32 may move a rounding boundary by one gray level, never more"
    assert (diff > 0).mean() < 2e-3, "...and only on a handful of values"
    assert np.asarray(got).shape == np.asarray(CASES[name]).shape


def test_the_band_energy_the_strength_map_uses_matches_the_full_dct():
    img = CASES["odd-size (leftover rows and columns)"]
    dct, _, _, _, bh, bw = _reference_dct(img, "@me", KEY)
    want = np.sqrt(np.mean(dct[:, :, spread._SS_ROWS, spread._SS_COLS] ** 2, axis=-1))
    got = spread._strip_band_energy(np.asarray(img)[: bh * spread.SS_BLOCK], bh, bw)       # a strip is whole block rows
    np.testing.assert_allclose(got, want, rtol=1e-4, atol=1e-3)


@pytest.mark.parametrize("name", ["photo-like", "mostly-white (rescue path)"])
def test_the_result_does_not_depend_on_how_the_picture_is_cut_into_strips(name, monkeypatch):
    img = CASES[name].convert("RGBA")
    bw = img.width // spread.SS_BLOCK
    results = []
    for strip_px in (spread.SS_BLOCK * spread.SS_BLOCK * bw,          # one block row per strip
                     7 * spread.SS_BLOCK * spread.SS_BLOCK * bw,      # several rows, the last one short
                     1 << 30):                                         # the whole picture as a single strip
        monkeypatch.setattr(spread, "_SS_STRIP_PIXELS", strip_px)
        results.append((spread.spread_spectrum_block_strengths(img, "@me", KEY, ALPHA),
                        np.asarray(wmcore.embed_spread_spectrum(img, "@me", KEY, ALPHA).convert("RGB"))))
    for strengths, pixels in results[1:]:
        np.testing.assert_array_equal(strengths, results[0][0])       # incl. the global rescue of saturated blocks
        np.testing.assert_array_equal(pixels, results[0][1])


def test_transparency_is_carried_over_unchanged():
    base = _photo_like(160, 120).convert("RGBA")
    alpha = np.tile(np.linspace(0, 255, 160).astype(np.uint8), (120, 1))
    base.putalpha(Image.fromarray(alpha, "L"))
    out = wmcore.embed_spread_spectrum(base, "@me", KEY, ALPHA)
    np.testing.assert_array_equal(np.asarray(out.getchannel("A")), alpha)


def test_a_marked_picture_reads_back_the_same_through_the_strip_path():
    img = _photo_like(640, 480).convert("RGBA")
    out = wmcore.embed_spread_spectrum(img, "@me", KEY, ALPHA).convert("RGB")
    assert wmcore.spread.find_spread_spectrum_payload(wmcore.spread_spectrum_block_correlations(out, KEY)) == "@me"


def test_embedding_memory_is_a_few_dozen_bytes_per_pixel_not_a_hundred_and_forty():
    w, h = 2000, 1500                                                  # 3 MP: the float64 version peaked near 140 B/px here
    img = _photo_like(w, h).convert("RGBA")
    tracemalloc.start()
    try:
        wmcore.embed_spread_spectrum(img, "@me", KEY, ALPHA)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak / (w * h) < 60, f"peak {peak / (w * h):.0f} bytes per pixel (numpy allocations; PIL's own buffers are not counted)"


# ---------------------------------------------------------------------------------------------------------------
# Reading the mark: the same strip-wise treatment (no float64 RGB / luma / DCT of the whole picture; 56 B/px -> ~10)
# ---------------------------------------------------------------------------------------------------------------

def _reference_correlations(img, key):
    """The whole-image float64 reader this replaced, as an oracle: RGB -> float64, luma, full 8x8 DCT of every block,
    then the 16 band coefficients times the key's sequence."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float64)
    y, _, _ = spread._rgb_to_y(rgb)
    blocks, bh, bw = spread._image_to_ss_blocks(y)
    dct = np.einsum("ij,abjk,kl->abil", spread._SS_C, blocks, spread._SS_CT)
    pn = spread._ss_pn_vector(key, len(spread.SS_COEFF_POSITIONS))
    return (dct[:, :, spread._SS_ROWS, spread._SS_COLS] * pn[None, None, :]).sum(axis=-1).reshape(-1)


READ_CASES = {**CASES, "tiny (less than one block row)": _photo_like(20, 7, seed=3)}


@pytest.mark.parametrize("name", list(READ_CASES))
def test_the_block_correlations_are_the_whole_image_dct_ones(name):
    img = READ_CASES[name]
    want = _reference_correlations(img, KEY)
    got = spread.spread_spectrum_block_correlations(img, KEY)
    assert got.shape == want.shape and got.dtype == np.float64
    scale = max(float(np.abs(want).max()), 1.0) if want.size else 1.0
    np.testing.assert_allclose(got, want, rtol=1e-9, atol=1e-9 * scale)


def test_one_pass_over_many_keys_matches_one_key_at_a_time():
    img = CASES["odd-size (leftover rows and columns)"]
    keys = [KEY, KEY + 1, 7, 123456789]
    for key, corrs in spread.spread_spectrum_block_correlations_multi(img, keys, chunk=3):
        np.testing.assert_allclose(corrs, _reference_correlations(img, key), rtol=1e-9, atol=1e-6)
        assert corrs.flags["C_CONTIGUOUS"]


def test_the_luma_plane_built_in_strips_is_bit_identical_to_the_float64_one():
    img = CASES["odd-size (leftover rows and columns)"]
    rgb = np.asarray(img, dtype=np.float64)
    want = spread._rgb_to_y(rgb)[0]
    np.testing.assert_array_equal(spread._luma_plane(img), want)
    np.testing.assert_array_equal(spread._luma_plane(img, np.float32), want.astype(np.float32))
    np.testing.assert_array_equal(spread._luma_plane(np.asarray(img)), want)      # an array works as well as a PIL image


def test_reading_does_not_depend_on_how_the_picture_is_cut_into_strips(monkeypatch):
    img = CASES["photo-like"]
    bw = img.width // spread.SS_BLOCK
    results = []
    for strip_px in (spread.SS_BLOCK ** 2 * bw, 5 * spread.SS_BLOCK ** 2 * bw, 1 << 30):
        monkeypatch.setattr(spread, "_SS_STRIP_PIXELS", strip_px)
        results.append(spread.spread_spectrum_block_correlations(img, KEY))
    for other in results[1:]:
        np.testing.assert_allclose(other, results[0], rtol=1e-12, atol=1e-9)


@pytest.mark.parametrize("orientation", ["none", "h", "v", "hv"])
def test_a_mirrored_copy_is_read_from_a_view_of_the_8bit_picture(orientation):
    from wmcore import orient, wmid
    img = _photo_like(640, 480).convert("RGBA")
    wm = wmid.generate()
    marked = np.asarray(wmcore.embed_spread_spectrum(img, wm, KEY, ALPHA).convert("RGB"))
    mirrored = Image.fromarray(np.ascontiguousarray(orient.unflip(marked, orientation)), "RGB")   # unflip is its own inverse
    match = orient.find_spread_spectrum_id_oriented(mirrored, KEY)
    assert (match.text, match.orientation) == (wm, orientation)


def test_reading_memory_is_a_few_bytes_per_pixel_not_fifty_six():
    w, h = 2000, 1500
    img = wmcore.embed_spread_spectrum(_photo_like(w, h).convert("RGBA"), "@me", KEY, ALPHA).convert("RGB")
    tracemalloc.start()
    try:
        spread.spread_spectrum_block_correlations(img, KEY)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak / (w * h) < 25, f"peak {peak / (w * h):.0f} bytes per pixel (numpy allocations only)"


# --- the LSB reader: candidate headers are decoded a block of offsets at a time -----------------------------------

def test_the_lsb_scan_gives_the_same_answer_at_any_block_size(monkeypatch):
    from wmcore import invisible
    rng = np.random.default_rng(8)
    for text in ("K7M2-QX9TA", "@me", "Bản quyền © Kiobh"):
        copy = np.array(wmcore.text_to_bits(text), dtype=np.uint8)
        for lead in (0, 1, 31, 32, 33, 97):
            stream = np.concatenate([rng.integers(0, 2, lead).astype(np.uint8), np.tile(copy, 12), np.zeros(40, np.uint8)])
            answers = set()
            for block in (invisible._LSB_SCAN_BLOCK, 97, 64, 33):
                monkeypatch.setattr(invisible, "_LSB_SCAN_BLOCK", block)
                answers.add(invisible._find_payload(stream))
            assert answers == {text}, (text, lead, answers)
    monkeypatch.setattr(invisible, "_LSB_SCAN_BLOCK", 33)
    assert invisible._find_payload(rng.integers(0, 2, 2000).astype(np.uint8)) is None        # nothing there: nothing


@pytest.mark.parametrize("mode", ["RGB", "RGBA", "L", "LA", "P"])
def test_the_lsb_reader_takes_the_red_channel_of_the_rgb_version_in_every_mode(tmp_path, mode):
    """extract_invisible() now reads one channel instead of converting the whole picture to RGB first; for the modes it
    cannot take a channel from directly it still converts, so the stream is the same as the RGB version's red LSBs."""
    from wmcore import invisible
    stamped = wmcore.embed_invisible(_photo_like(320, 240).convert("RGBA"), "K7M2-QX9TA").convert("RGB")
    img = stamped.convert(mode)
    path = tmp_path / "x.png"
    img.save(path)
    reference_bits = np.asarray(Image.open(path).convert("RGB"), dtype=np.uint8)[..., 0].reshape(-1) & 1
    assert invisible.extract_invisible(str(path)) == invisible._find_payload(reference_bits, row_width=320)
    if mode in ("RGB", "RGBA"):
        assert invisible.extract_invisible(str(path)) == "K7M2-QX9TA"
