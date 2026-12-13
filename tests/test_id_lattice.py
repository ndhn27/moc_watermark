"""The lattice layout of a watermark ID (wmcore/spread.py, "Where the bits of a watermark ID sit"): block (r, c) carries bit
(ID_LATTICE_SLOPE * r + c) mod 112, whatever the picture's size, so a crop that keeps whole blocks only rotates the 112 bits.

What this file pins: the layout itself; the coverage property the slope was chosen for; that the PLAIN decoder (no resync, no
key search) reads left/right/top/bottom crops - including at picture widths the raster layout lost the mark at; and that pictures
stamped the old way (raster order over the original width, layouts.py) are still read."""

import math

import numpy as np
import pytest
from PIL import Image

import wmcore
from layouts import raster_layout
from wmcore import resync, spread, wmid
from wmcore.primitives import text_to_bits

KEY = 424242
P = spread.ID_PERIOD_BITS
S = spread.ID_LATTICE_SLOPE


def _photo(w, h, seed=3):
    """A photo-like picture (a gradient, blocky texture and noise): the mark reads on it as on a real one."""
    rng = np.random.default_rng(seed)
    xx, yy = np.meshgrid(np.linspace(0, 255, w), np.linspace(0, 255, h))
    tex = np.kron(rng.normal(0, 14, (-(-h // 8), -(-w // 8), 1)), np.ones((8, 8, 1)))[:h, :w]
    arr = np.clip(np.stack([xx, yy, (xx + yy) / 2], -1) + tex + rng.normal(0, 6, (h, w, 3)), 0, 255)
    return Image.fromarray(arr.astype(np.uint8))


def _stamp(w, h, seed=3, layout="lattice", key=KEY):
    wm = wmid.generate()
    img = _photo(w, h, seed).convert("RGBA")
    if layout == "raster":
        with raster_layout():
            marked = wmcore.embed_spread_spectrum(img, wm, key)
    else:
        marked = wmcore.embed_spread_spectrum(img, wm, key)
    return marked.convert("RGB"), wm


def _plain(img, key=KEY):
    return spread.find_spread_spectrum_id(spread.spread_spectrum_block_correlations(img, key))


# --- the layout ---------------------------------------------------------------------------------------------------------

def test_an_id_sits_on_the_lattice_whatever_the_size_of_the_picture():
    wm = wmid.generate()
    bits = np.array(text_to_bits(wm))
    for bh, bw in [(60, 80), (37, 211), (500, 3)]:
        sign = spread._payload_sign_grid(wm, bh, bw)
        r, c = np.indices((bh, bw))
        assert np.array_equal(sign > 0, bits[(S * r + c) % P] > 0)


def test_other_payloads_keep_the_raster_layout():
    for text in ["hello", "@someone", "a longer free text that is not an ID at all"]:
        bits = text_to_bits(text)
        sign = spread._payload_sign_grid(text, 30, 40)
        assert np.array_equal(sign.ravel() > 0, np.array((bits * 40)[:1200]) > 0)
    lenient = "k3m9-qxr2t"                      # 10 characters that wmid.parse() would accept, but not the canonical form
    assert len(text_to_bits(lenient)) == P and wmid.parse(lenient) != lenient
    assert np.array_equal(spread._payload_sign_grid(lenient, 30, 40), spread._payload_sign_grid(lenient, 30, 40, lattice=False))


def test_the_slope_is_coprime_with_the_period_and_every_big_enough_rectangle_holds_all_bits():
    assert math.gcd(S, P) == 1
    full = (1 << P) - 1
    rot = lambda m, k: ((m << (k % P)) | (m >> (P - k % P))) & full if k % P else m
    worst_failing = 0                           # the largest area of a rectangle (<= 112 x 112 blocks) that misses a bit
    for w in range(1, P + 1):
        row, acc = (1 << w) - 1, 0
        for h in range(1, P + 1):
            acc |= rot(row, S * (h - 1))
            if acc != full:
                worst_failing = max(worst_failing, h * w)
    # (a rectangle longer than 112 blocks in either direction holds every bit because the slope is coprime with 112)
    assert worst_failing + 1 == spread.ID_LATTICE_MIN_BLOCKS


def test_a_picture_too_small_for_the_lattice_falls_back_to_the_raster_that_still_fits():
    # 2 rows of 56 blocks: 112 blocks, so the raster holds every bit once, but 41 * r + c over 2 rows misses most of them.
    assert not spread._id_lattice_covers(2, 56) and spread._id_lattice_covers(2, 112) and spread._id_lattice_covers(112, 2)
    wm = wmid.generate()
    assert np.array_equal(spread._payload_sign_grid(wm, 2, 56), spread._payload_sign_grid(wm, 2, 56, lattice=False))
    assert np.array_equal(spread._payload_sign_grid(wm, 2, 112) > 0,
                          np.array(text_to_bits(wm))[(S * np.arange(2)[:, None] + np.arange(112)[None, :]) % P] > 0)


# --- reading: the plain decoder, no resync ------------------------------------------------------------------------------

@pytest.mark.parametrize("w", [448, 896, 1344, 1280, 1080])
def test_the_plain_decoder_reads_left_and_right_trims_at_any_width(w):
    # 448 / 896 px are 56 / 112 blocks: widths the raster layout lost the mark at under any left/right trim (gcd with 112).
    marked, wm = _stamp(w, 480, seed=w)
    for box in [(8, 0, w, 480), (64, 0, w, 480), (264, 0, w, 480), (0, 0, w - 8, 480), (0, 0, w - 64, 480),
                (40, 16, w - 56, 480), (0, 72, w, 480 - 24)]:
        assert _plain(marked.crop(box)) == wm, (w, box)


def test_a_narrow_strip_and_a_small_window_are_read_when_they_hold_enough_blocks():
    marked, wm = _stamp(1280, 960, seed=8)
    # 2 block-columns x 120 rows, and a 17 x 12 block window (204 blocks = ID_LATTICE_MIN_BLOCKS): every bit is present
    assert _plain(marked.crop((400, 0, 416, 960))) == wm
    assert _plain(marked.crop((400, 80, 400 + 136, 80 + 96))) == wm


def test_the_phase_of_a_crop_is_the_slope_times_its_rows_plus_its_columns():
    marked, wm = _stamp(640, 480)
    for r0, c0 in [(0, 0), (5, 9), (11, 0), (0, 70), (13, 60)]:
        crop = marked.crop((8 * c0, 8 * r0, 640, 480))
        corrs = spread.spread_spectrum_block_correlations(crop, KEY)
        text, phase, _confidence = spread.find_id_in_lattice_grid(corrs.reshape(-1, corrs.blocks_wide))
        assert (text, phase) == (wm, (S * r0 + c0) % P)


def test_the_blocks_wide_a_correlation_array_remembers_does_not_outlive_its_shape():
    marked, _ = _stamp(640, 480)
    corrs = spread.spread_spectrum_block_correlations(marked, KEY)
    assert corrs.blocks_wide == 80 and (corrs * 2).blocks_wide == 80
    assert corrs[5:].blocks_wide is None and corrs.reshape(60, 80).blocks_wide is None and corrs.sum() is not None
    assert spread._ss_correlations_from_coeffs(spread._band_coefficients(np.asarray(marked.convert("L"), float)), KEY).blocks_wide == 80
    assert [c.blocks_wide for _k, c in spread.spread_spectrum_block_correlations_multi(marked, [1, 2, 3])] == [80, 80, 80]


def test_a_bare_array_has_no_rows_so_only_the_raster_layout_is_read_from_it():
    lattice, wm = _stamp(640, 480)
    assert _plain(lattice) == wm
    assert spread.find_spread_spectrum_id(np.asarray(spread.spread_spectrum_block_correlations(lattice, KEY))) is None
    raster, wm2 = _stamp(640, 480, layout="raster")
    assert spread.find_spread_spectrum_id(np.asarray(spread.spread_spectrum_block_correlations(raster, KEY))) == wm2


# --- pictures stamped before the lattice layout -------------------------------------------------------------------------

def test_a_raster_stamped_picture_is_still_read_by_the_plain_decoder_and_by_resync():
    marked, wm = _stamp(640, 480, layout="raster")
    assert _plain(marked) == wm
    assert _plain(marked.crop((0, 40, 640, 480))) == wm                       # a top trim always worked
    assert _plain(marked.crop((40, 0, 640, 480))) != wm                       # a left trim did not...
    match = resync.find_spread_spectrum_id_resync(marked.crop((40, 0, 640, 480)), KEY)
    assert match.text == wm and match.stride == (640 // 8) % P               # ...and resync reads it with the old stride search
    assert resync.find_spread_spectrum_id_resync(marked.crop((37, 23, 590, 450)), KEY).text == wm


def test_the_old_stride_and_phase_search_reads_a_lattice_picture_too():
    # The lattice is the raster layout with the slope fixed at ID_LATTICE_SLOPE: an older reader, that searches all slopes, finds it.
    marked, wm = _stamp(640, 480)
    grid = resync.grid_at(resync.correlation_map(resync.luma(marked.crop((40, 16, 640, 480))), KEY), 0, 0)
    real = spread.read_id_from_table
    spread.read_id_from_table = lambda table: None                              # take the lattice reader away
    try:
        text, stride, phase, _ = resync.find_id_in_grid(grid)
    finally:
        spread.read_id_from_table = real
    assert (text, stride) == (wm, S) and phase == (S * 2 + 5) % P


@pytest.mark.parametrize("layout", ["lattice", "raster"])
def test_a_picture_without_a_mark_reads_nothing_under_either_layout(layout):
    plain = _photo(640, 480, seed=layout == "raster")
    assert _plain(plain) is None and resync.find_spread_spectrum_id_resync(plain, KEY).text is None
