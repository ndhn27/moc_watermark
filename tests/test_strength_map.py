"""The per-block strength map of embed_spread_spectrum (wmcore/spread.py): the hidden mark is written loud where the
image can hide it and quiet or not at all where it cannot, instead of the same +-alpha in every block.

Before this the mark was a fixed 8x8 pattern of RMS ~0.5*alpha gray levels in every block: measured on 9 images at
alpha=12, PSNR 32.6-33.6 dB, RMS 5.3-6.0, max |delta| 13, and on a flat sky it showed as a woven texture
(bench/results/VISIBILITY-NOTES.md). The numbers pinned here are the ones that were measured then, with margin.
"""

import io

import numpy as np
import pytest
from PIL import Image

import wmcore
from wmcore import spread, wmid

KEY = 20261111
ALPHA = wmcore.DEFAULT_SS_ALPHA


def _sky_over_texture(w=640, h=480, seed=1):
    """Top half: smooth gradient with a trace of noise (a sky). Bottom half: strong texture (foliage, rubble)."""
    rng = np.random.default_rng(seed)
    yy = np.linspace(0, 1, h)[:, None] * np.ones((1, w))
    img = np.stack([100 + 60 * yy, 150 + 50 * yy, 220 - 20 * yy], -1) + rng.normal(0, 0.7, (h, w, 3))
    img[h // 2:] = 110 + rng.normal(0, 30, (h - h // 2, w, 3))
    return Image.fromarray(np.clip(img, 0, 255).astype(np.uint8), "RGB")


def _embed(img, text, **kw):
    return wmcore.embed_spread_spectrum(img.convert("RGBA"), text, KEY, **kw).convert("RGB")


def _delta(a, b):
    return np.asarray(b, dtype=np.float64) - np.asarray(a, dtype=np.float64)


def _jpeg(img, q):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=q)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


# --- strength follows what the image can hide ---------------------------------------------------------------

def test_smooth_blocks_get_much_less_than_textured_blocks():
    img, wm = _sky_over_texture(), wmid.generate()
    st = wmcore.spread_spectrum_block_strengths(img.convert("RGBA"), wm, KEY, ALPHA)
    top, bottom = st[: st.shape[0] // 2], st[st.shape[0] // 2 + 1:]
    assert top.max() <= 0.45 * ALPHA, "a smooth sky must not get close to the full strength"
    assert top.min() >= wmcore.spread.SS_FLOOR_FRACTION * ALPHA - 1e-9, "...but it keeps a floor (lossless copies read)"
    assert bottom.mean() >= 0.95 * ALPHA, "heavy texture takes the full alpha"
    assert st.max() <= ALPHA + 1e-9, "alpha is a ceiling: no block is louder than it"


def test_a_smooth_sky_is_far_quieter_than_the_old_uniform_mark():
    img, wm = _sky_over_texture(), wmid.generate()
    sky = (slice(0, 200), slice(None))              # well inside the smooth half
    new = _delta(img, _embed(img, wm))[sky]
    old = _delta(img, _embed(img, wm, adaptive=False))[sky]
    assert np.sqrt(np.mean(old ** 2)) > 5.0         # the complaint: ~0.5*alpha = 6 gray levels of pattern
    assert np.sqrt(np.mean(new ** 2)) < 2.0         # now ~1.2-1.6
    assert np.abs(new).max() < 0.5 * np.abs(old).max()


def test_adaptive_false_is_the_old_uniform_mark():
    img = Image.new("RGB", (256, 256), (120, 125, 130))
    d = _delta(img, _embed(img, "@me", adaptive=False))[..., 0]          # luma delta is the same in R, G and B
    assert np.sqrt(np.mean(d ** 2)) == pytest.approx(0.5 * ALPHA, rel=0.05)
    blocks = d.reshape(32, 8, 32, 8).transpose(0, 2, 1, 3)
    assert np.allclose(np.sqrt(np.mean(blocks ** 2, axis=(2, 3))), 0.5 * ALPHA, rtol=0.1), "every block equally loud"


# --- saturation ---------------------------------------------------------------------------------------------

def test_saturated_white_and_black_blocks_are_left_alone():
    img = _sky_over_texture()
    a = np.asarray(img).copy()
    a[16:208, 16:208] = 255                          # a blown-out patch
    a[250:442, 400:600] = 0                          # a crushed one
    img = Image.fromarray(a, "RGB")
    wm = wmid.generate()
    st = wmcore.spread_spectrum_block_strengths(img.convert("RGBA"), wm, KEY, ALPHA)
    assert (st[3:25, 3:25] == 0).all() and (st[32:54, 51:74] == 0).all()
    d = _delta(img, _embed(img, wm))
    assert np.abs(d[24:200, 24:200]).max() == 0 and np.abs(d[258:434, 408:592]).max() == 0
    assert np.abs(d).max() > 0, "the rest of the picture is still marked"


def test_a_saturated_pixel_does_not_veto_a_textured_block():
    img = _sky_over_texture()
    a = np.asarray(img).copy()
    a[300:303, 300:303] = 255                         # a few specular highlights inside textured blocks
    st = wmcore.spread_spectrum_block_strengths(Image.fromarray(a, "RGB").convert("RGBA"), "@me", KEY, ALPHA)
    assert st[37:38, 37:38].min() > 0


def test_mostly_white_picture_still_gets_enough_carriers_to_be_read():
    # A sticker flattened onto white: only ~10% of the blocks are not saturated, far fewer than a payload needs.
    # Skipping every saturated block would leave nothing to read, so just enough of them come back.
    a = np.full((360, 480, 3), 255, np.uint8)
    rng = np.random.default_rng(5)
    a[100:200, 140:340] = np.clip(120 + rng.normal(0, 30, (100, 200, 3)), 0, 255)
    img, wm = Image.fromarray(a, "RGB"), wmid.generate()
    st = wmcore.spread_spectrum_block_strengths(img.convert("RGBA"), wm, KEY, ALPHA)
    n_bits = len(wmcore.text_to_bits(wm))
    assert (st > 0).sum() >= spread.SS_MIN_VOTES_PER_BIT * n_bits
    assert (st > 0).sum() < st.size, "...and only as many as that, not every white block"
    corrs = wmcore.spread_spectrum_block_correlations(_embed(img, wm), KEY)
    assert wmcore.find_spread_spectrum_id(corrs) == wm


def test_a_picture_with_plenty_of_carriers_gets_no_rescue():
    img, wm = _sky_over_texture(), wmid.generate()
    a = np.asarray(img).copy()
    a[:, :80] = 255                                   # a white margin, 1/8 of the blocks
    st = wmcore.spread_spectrum_block_strengths(Image.fromarray(a, "RGB").convert("RGBA"), wm, KEY, ALPHA)
    assert (st[:, :9] == 0).all()


# --- it still reads -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("q", [None, 85, 60, 50])
def test_an_adaptive_mark_reads_back_through_jpeg(q):
    img, wm = _sky_over_texture(), wmid.generate()
    out = _embed(img, wm)
    out = out if q is None else _jpeg(out, q)
    assert wmcore.find_spread_spectrum_id(wmcore.spread_spectrum_block_correlations(out, KEY)) == wm


def test_a_text_payload_reads_back_through_jpeg_75():
    img = _sky_over_texture()
    out = _jpeg(_embed(img, "@yourhandle"), 75)
    assert wmcore.find_spread_spectrum_payload(wmcore.spread_spectrum_block_correlations(out, KEY)) == "@yourhandle"


def test_the_ceiling_is_alpha_so_a_larger_alpha_is_louder_and_a_smaller_one_quieter():
    img, wm = _sky_over_texture(), wmid.generate()
    rms = lambda a: np.sqrt(np.mean(_delta(img, _embed(img, wm, alpha=a)) ** 2))
    assert rms(8.0) < rms(12.0) < rms(20.0)


# --- the decoder's soft length-header stage -----------------------------------------------------------------

def _noisy_text_corrs(text, repeats, sigma, seed, offset=0):
    bits = np.array(wmcore.text_to_bits(text), dtype=float) * 2 - 1
    rng = np.random.default_rng(seed)
    full = np.tile(bits, repeats)
    return (full + rng.normal(0, sigma, full.size))[offset:]


@pytest.mark.parametrize("offset", [0, 17, 61])
def test_soft_header_stage_reads_a_text_payload_whose_headers_are_all_broken(offset):
    # ~30% raw bit errors: no single repeat's 32-bit header is intact (0.7**32 ~ 1e-5), 40 summed repeats are fine.
    text = "@yourhandle"
    corrs = _noisy_text_corrs(text, 40, 1.0 / 0.5244, seed=3, offset=offset)
    assert wmcore.find_spread_spectrum_payload(corrs, soft_header=False) is None
    assert wmcore.find_spread_spectrum_payload(corrs) == text


def test_the_hard_bootstrap_still_wins_when_it_has_something_to_read():
    text = "@yourhandle"
    corrs = _noisy_text_corrs(text, 30, 0.3, seed=4)
    assert wmcore.find_spread_spectrum_payload(corrs, soft_header=False) == text
    assert wmcore.find_spread_spectrum_payload(corrs) == text


@pytest.mark.parametrize("n", [1500, 6000, 40000])
def test_soft_header_stage_does_not_invent_a_payload_from_noise(n):
    rng = np.random.default_rng(n)
    hits = [wmcore.find_spread_spectrum_payload(rng.normal(0, 20, n)) for _ in range(25)]
    assert hits == [None] * 25


def test_soft_header_stage_does_not_read_a_payload_into_a_periodic_unmarked_pattern():
    # Never-stamped but strongly periodic correlations (a tiled texture): the case the printable check exists for.
    rng = np.random.default_rng(8)
    for period in (56, 120, 264, 1000):
        tile = rng.normal(0, 1, period)
        corrs = np.tile(tile, 3000 // period + 1)[:3000] * 50 + rng.normal(0, 5, 3000)
        assert wmcore.find_spread_spectrum_payload(corrs) is None, period
