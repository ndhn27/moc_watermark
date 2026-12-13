"""Invisible backup mark v2: block-DCT spread-spectrum, in the frequency
domain rather than raw pixel LSBs (see invisible.py). One payload bit is
spread across several mid-frequency DCT coefficients of every 8x8 pixel
block - the same block grid JPEG itself uses - so it survives ordinary JPEG
recompression and a block-aligned crop far better than a pixel-LSB mark
does (Cox et al., "Secure Spread Spectrum Watermarking for Multimedia",
1997, adapted here for a multi-byte payload rather than one presence bit).

Four design choices worth flagging:

- Where the bits of a watermark ID sit (see the "lattice" section above _payload_sign_grid): block (r, c) carries bit
  (ID_LATTICE_SLOPE * r + c) mod 112, a fixed lattice that does not depend on the picture's size, so that a crop only
  rotates the 112 bits. Before it, bit i sat in block number i of the raster (row-major) - the same lattice with a
  slope of (width in blocks) mod 112, which only the ORIGINAL width knew; marks stamped that way are still read.
  Free-text payloads (any length) keep the raster layout.
- Every block uses the SAME fixed +-1 spreading sequence (derived once from
  `key`), not one derived per block from its row/column. A per-block
  sequence needs the block's absolute position in the *original* image to
  decode, which a crop breaks (an earlier version did this and silently
  failed to decode any cropped image). A single fixed sequence has no such
  dependency, at the cost of being more amenable to averaging by a
  motivated adversary than a randomized one.
- Decoding is soft, not hard-then-matched: find_spread_spectrum_payload()
  sums the raw per-block correlation across every repeat of a candidate
  period *before* making any bit decision ("processing gain" - summing R
  noisy observations improves effective SNR by roughly sqrt(R)), which is
  what makes recompression survival realistic even though a single
  repeat's raw bit error rate can be well into double digits.
- The strength is per block, not global. The same pattern at the same
  amplitude in every block is a fixed 8x8 texture of ~0.5*alpha gray levels
  RMS that nothing hides on a smooth region (a sky, a wall, a gradient), so
  each block gets what the picture can mask there, saturated blocks get
  nothing, and `alpha` is only the ceiling. The decoder is untouched: it sums
  raw correlations, so a quiet block simply votes quietly. See the constants
  above SS_REF_ENERGY, and bench/results/VISIBILITY-NOTES.md for the numbers.

`key` - called --ss-seed everywhere above this layer, which keeps the old parameter name - plays the same role
--seed plays for the visible grid's jitter: pass the same value to decode later, and vary it per file so files don't
share an identical, averageable pattern. It is NOT a secret key and gives no access control, for two reasons:

- It selects among at most 65,536 patterns. The sequence is only 16 signs (one per embedding coefficient), so the
  32-bit value is hashed down to one of 2^16: 200,000 consecutive values give 62,409 distinct sequences.
- Every block shares that one sequence and decoding sums correlations across repeats, so a wrong value does not read
  as noise: it reads the mark whenever its sequence overlaps the real one with the right sign (inner product > 0;
  = 0 happens for C(16,8)/2^16 = 19.6% of pairs, and < 0 flips the bits, which an ID's check characters reject). That
  puts a uniformly random wrong seed at about (1 - 19.6%) / 2 = 40.2% for an ID once the picture has enough repeats -
  more where much of it is clipped to black or white, which distorts the written pattern so that some orthogonal
  sequences read it too (49% on a retina photograph). Measured on four real photos x 1,200 random wrong seeds, intact lossless copy: 15-27% at 0.2-0.3 MP
  (2,000-4,000 blocks) and 38-41% at ~1 MP (8,000-17,000 blocks); about 1 time in 4 for a text payload. After JPEG 75 or a
  0.8 resize it is still about 27-29% on average over nine real pictures (bench/results/SEED-NOTES.md). (Extract's
  crop re-alignment search, wmcore/resync.py, retries on shifted block grids and so reads the ID with a wrong seed
  more often still - bench/results/CROP-NOTES.md section 5.) So the mark can be read, copied or removed by anyone,
  without the seed, and a successful read does not show the reader had the right one.
"""

import functools
import math

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image

from . import wmid
from .primitives import PayloadError, rgba_keeping_alpha, text_to_bits

SS_BLOCK = 8

_SS_ZIGZAG = sorted(
    ((r, c) for r in range(SS_BLOCK) for c in range(SS_BLOCK)),
    key=lambda rc: rc[0] + rc[1],
)
# Mid-band coefficients only: skip the DC term and lowest frequencies
# (perturbing those visibly shifts local brightness/color), and skip the
# highest frequencies too (exactly what JPEG quantizes hardest).
SS_COEFF_POSITIONS = _SS_ZIGZAG[10:26]
_SS_ROWS = np.array([p[0] for p in SS_COEFF_POSITIONS])
_SS_COLS = np.array([p[1] for p in SS_COEFF_POSITIONS])

DEFAULT_SS_ALPHA = 12.0

# Video gets its own, higher default. Measured (bench/results/P4-NOTES.md): embedding a frame with the
# SAME embed_spread_spectrum() at the image default (12.0), then re-encoding with real libx264 at CRF 23
# (x264's OWN default quality, not an aggressive attack) only decoded ~65-70% of frames back. Raising
# alpha to 18.0 closed that to 100% in the same test; 20.0 here for a bit of headroom. Video gives many
# decode attempts (one per frame) where a still image gives one, so this isn't trying to survive heavy
# recompression (CRF 32+) on its own - see P4-NOTES.md §4 on why per-frame % isn't the number that matters
# for video the way it is for a still image.
DEFAULT_SS_ALPHA_VIDEO = 20.0

# --- Perceptual strength map (see _block_strengths) ---------------------------------------------------------
# Before this, every 8x8 block got the SAME +-alpha added to all 16 coefficients. That is a fixed 8x8 pattern of
# RMS ~0.5*alpha gray levels in EVERY block: measured on 9 images, alpha=12 -> PSNR 32.6-33.6 dB, RMS 5.3-6.0,
# max |delta| 13, and on a flat sky the pattern shows as a woven texture. `alpha` is now the CEILING (the strength
# a busy block gets); each block's own strength is scaled by how much the host image can hide there, and blocks
# that cannot take the mark without clipping are left alone. `adaptive=False` gives the old uniform behaviour.
#
#   strength_b = clip(alpha * (E_b / SS_REF_ENERGY) ** SS_GAMMA, floor, alpha)               texture masking
#                (floor = min(SS_FLOOR_FRACTION * alpha, SS_FLOOR_MAX))
#   strength_b = min(strength_b, clip_limit_b)                                              white/black saturation
#   strength_b = 0 if strength_b < SS_MIN_STRENGTH                                          not worth writing
#
# E_b is the host block's own RMS in the 16 coefficients the mark lives in: the quantity the mark has to
# out-shout to be read, and (being the same band) the best local estimate of how well it is masked.
SS_REF_ENERGY = 12.0       # host band RMS at which a block gets the full alpha
SS_GAMMA = 0.7             # 1.0 = constant per-block signal/host ratio; <1 flattens the curve
SS_FLOOR_FRACTION = 0.20   # a smooth, unclipped block still gets this fraction of alpha (lossless copies still read)
SS_FLOOR_MAX = 3.0         # ...but never more than this, however high alpha is (lossy video kills smooth-block marks anyway)
SS_CLIP_PIXELS = 16        # of 64 pixels per block that may clip (a quarter) before the block counts as saturated
SS_MIN_STRENGTH = 1.5      # below this (gray levels per coefficient) the block is skipped outright
SS_MIN_VOTES_PER_BIT = 8   # fewer carrier blocks than this per payload bit and saturated blocks are brought back
SS_RESCUE_FRACTION = 0.5   # ...at this fraction of alpha, written the old way (clipped); only as many as are needed


def _dct_basis_matrix(n=SS_BLOCK):
    """Orthonormal n x n type-II DCT basis matrix C: for an n x n pixel
    block B, the 2D DCT is C @ B @ C.T and the inverse is C.T @ D @ C. Built
    as an explicit matrix so every block in an image can be transformed in
    one vectorized `einsum` call (see _image_to_ss_blocks).
    """
    k = np.arange(n).reshape(-1, 1)
    i = np.arange(n).reshape(1, -1)
    c = np.sqrt(2.0 / n) * np.cos(np.pi / n * (i + 0.5) * k)
    c[0, :] *= 1.0 / np.sqrt(2.0)
    return c


_SS_C = _dct_basis_matrix()
_SS_CT = _SS_C.T

# The embedder only ever reads and writes 16 of a block's 64 DCT coefficients (SS_COEFF_POSITIONS), and a DCT is linear,
# so it never needs the other 48, nor a transform of the whole image:
#   - the 16 coefficients the strength map looks at are a (64 -> 16) projection of the block's pixels: _SS_BASIS;
#   - "DCT the block, add strength * sign * pn at those 16 positions, inverse DCT" is the same as adding
#     strength * sign times one fixed 8x8 pixel pattern (_pattern_unit) to the block.
# That is what lets embed_spread_spectrum() work a strip of block rows at a time in float32 instead of holding the whole
# picture as float64 DCT blocks (~140 bytes per pixel before; a 24 MP photo did not fit in 4 GB).
_SS_BASIS = (_SS_C[_SS_ROWS][:, :, None] * _SS_C[_SS_COLS][:, None, :]).reshape(
    len(SS_COEFF_POSITIONS), SS_BLOCK * SS_BLOCK)
_SS_BASIS32_T = np.ascontiguousarray(_SS_BASIS.T, dtype=np.float32)       # (64, 16)
_SS_LUMA32 = np.array([0.299, 0.587, 0.114], dtype=np.float32)             # the same BT.601 luma as _rgb_to_y

# Pixels per strip of block rows: the temporary arrays of one strip (float32 luma, its block-major copy, the clip-limit
# work arrays) stay at a few MB however large the picture is, and the result is bit-for-bit the same whatever the
# strip size (tests/test_spread_memory.py). Only a per-block (bh x bw) map is kept for the whole image, 1/64 of its
# pixel count.
_SS_STRIP_PIXELS = 1 << 18


def _strip_block_rows(bw):
    """How many block rows make one strip for an image `bw` blocks wide (at least one)."""
    return max(1, _SS_STRIP_PIXELS // (bw * SS_BLOCK * SS_BLOCK))


def _fmix32(h):
    """32-bit integer hash finalizer (MurmurHash3's fmix32 mixing step) -
    good avalanche behavior from plain arithmetic, which is all a spreading-
    sequence generator needs (this is not a cryptographic primitive). All
    arithmetic is uint32 and wraps on overflow by design.
    """
    h = h.astype(np.uint32)
    h ^= h >> np.uint32(16)
    h *= np.uint32(0x85EBCA6B)
    h ^= h >> np.uint32(13)
    h *= np.uint32(0xC2B2AE35)
    h ^= h >> np.uint32(16)
    return h


def _ss_pn_vector(key, n):
    """The one fixed +-1 spreading sequence (length n) used in every block,
    derived from `key` alone (see the module docstring for why one shared
    sequence rather than a per-block one).
    """
    idx = np.arange(n, dtype=np.uint32)
    key_u = np.full(n, np.uint32(int(key) & 0xFFFFFFFF), dtype=np.uint32)
    with np.errstate(over="ignore"):
        h = _fmix32(key_u ^ _fmix32(idx * np.uint32(2654435761)))
    return np.where((h & np.uint32(1)) == 0, 1.0, -1.0)


def _rgb_to_y(rgb_float):
    """ITU-R BT.601 luma from an HxWx3 float array (0..255 range). Only Y is
    used for embedding/decoding - chroma is typically subsampled by JPEG,
    so a mark living there would be even more fragile than one in Y.
    """
    r, g, b = rgb_float[..., 0], rgb_float[..., 1], rgb_float[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = -0.168736 * r - 0.331264 * g + 0.5 * b + 128
    cr = 0.5 * r - 0.418688 * g - 0.081312 * b + 128
    return y, cb, cr


def _ycbcr_to_rgb(y, cb, cr):
    r = y + 1.402 * (cr - 128)
    g = y - 0.344136 * (cb - 128) - 0.714136 * (cr - 128)
    b = y + 1.772 * (cb - 128)
    return np.stack([r, g, b], axis=-1)


def _image_to_ss_blocks(y):
    """Split a 2D luma array into non-overlapping SS_BLOCK x SS_BLOCK tiles,
    dropping leftover rows/cols that don't fill a full block (mirroring how
    JPEG itself handles non-multiple-of-8 dimensions). Returns
    (blocks, block_rows, block_cols).
    """
    h, w = y.shape
    bh, bw = h // SS_BLOCK, w // SS_BLOCK
    trimmed = y[: bh * SS_BLOCK, : bw * SS_BLOCK]
    blocks = trimmed.reshape(bh, SS_BLOCK, bw, SS_BLOCK).transpose(0, 2, 1, 3)
    return blocks, bh, bw


def _ss_blocks_to_image(blocks):
    bh, bw = blocks.shape[:2]
    return blocks.transpose(0, 2, 1, 3).reshape(bh * SS_BLOCK, bw * SS_BLOCK)


def _pattern_unit(pn):
    """The 8x8 pixel pattern that +1 of strength writes into a block whose bit is +1: the inverse DCT of `pn`
    placed on the 16 embedding positions. A bit of -1 writes its negative."""
    d = np.zeros((SS_BLOCK, SS_BLOCK))
    d[_SS_ROWS, _SS_COLS] = pn
    return _SS_CT @ d @ _SS_C


def _clip_limited_strength(rgb, bh, bw, pn, sign, allowed_clipped):
    """Largest strength each block can take before more than `allowed_clipped` of its 64 pixels would clip.

    The mark is written to luma only, and Y -> RGB adds the same delta to R, G and B, so a pixel has
    `255 - max(R, G, B)` of headroom upward and `min(R, G, B)` downward (a saturated red pixel has none
    upward even though its luma is low). Per pixel, the strength at which the pattern first reaches that
    headroom is headroom / |pattern|, in the direction this block's bit pushes that pixel. The block's limit is
    the (allowed_clipped+1)-th smallest of those: a stray hot pixel in a textured block must not veto it, a
    blown-out or crushed region has dozens of them. Clipping is what turns a zero-mean pattern into a visible
    mean shift and halves the correlation, so a block that would clip is better left unmarked.
    """
    hh, ww = bh * SS_BLOCK, bw * SS_BLOCK
    region = rgb[:hh, :ww]
    up, _, _ = _image_to_ss_blocks((255.0 - region.max(axis=-1)).astype(np.float32))
    down, _, _ = _image_to_ss_blocks(region.min(axis=-1).astype(np.float32))
    pat = _pattern_unit(pn)
    safe = np.maximum(np.abs(pat), 1e-6).astype(np.float32)
    pushes_up = pat > 0
    lim_plus = np.where(pushes_up, up, down) / safe       # blocks whose bit is +1
    lim_minus = np.where(pushes_up, down, up) / safe      # blocks whose bit is -1
    lim = np.where((sign > 0)[..., None, None], lim_plus, lim_minus)
    lim = np.where(np.abs(pat) < 1e-6, np.float32(np.inf), lim).reshape(bh, bw, SS_BLOCK * SS_BLOCK)
    k = int(min(max(allowed_clipped, 0), SS_BLOCK * SS_BLOCK - 1))
    return np.partition(lim, k, axis=-1)[..., k].astype(np.float64)


def _strip_band_energy(strip, rows, bw):
    """RMS of the 16 embedding-band DCT coefficients of every block in `strip` (uint8 RGB, exactly `rows` block rows
    high and at least `bw` blocks wide; leftover columns are ignored): the "how much can this block hide" signal of the strength map. float32 luma, then one
    (64 x 16) matrix product per block instead of the full 8x8 DCT of every block."""
    luma = strip[:, : bw * SS_BLOCK].astype(np.float32) @ _SS_LUMA32                  # (rows*8, bw*8)
    blocks = luma.reshape(rows, SS_BLOCK, bw, SS_BLOCK).transpose(0, 2, 1, 3).reshape(rows, bw, SS_BLOCK * SS_BLOCK)
    coeffs = blocks @ _SS_BASIS32_T                                                    # (rows, bw, 16)
    return np.sqrt(np.mean(coeffs * coeffs, axis=-1, dtype=np.float64))


def _block_strengths(rgb, pn, sign, alpha, ref_energy, gamma, floor_fraction, clip_pixels, min_strength,
                    n_bits=0, min_votes_per_bit=SS_MIN_VOTES_PER_BIT, rescue_fraction=SS_RESCUE_FRACTION):
    """Per-block embedding strength (bh, bw): texture masking, then saturation, then the skip threshold. See the
    constants above SS_REF_ENERGY for the formula; the decoder does not need any of this (it sums raw
    correlations, so a block's strength only changes how loudly it votes).

    `rgb` is the uint8 HxWx3 picture. The per-block inputs (band energy, clip limit) are measured one strip of block
    rows at a time, so no float copy of the whole picture exists; only the (bh, bw) maps are kept, and the one step
    that needs the whole image at once - bringing saturated blocks back when too few carry the mark - runs on them."""
    bh, bw = sign.shape
    energy = np.empty((bh, bw))
    limit = np.empty((bh, bw))
    rows = _strip_block_rows(bw)
    for r0 in range(0, bh, rows):
        r1 = min(r0 + rows, bh)
        strip = rgb[r0 * SS_BLOCK: r1 * SS_BLOCK, : bw * SS_BLOCK]
        energy[r0:r1] = _strip_band_energy(strip, r1 - r0, bw)
        limit[r0:r1] = _clip_limited_strength(strip, r1 - r0, bw, pn, sign[r0:r1], clip_pixels)
    floor = min(floor_fraction * alpha, SS_FLOOR_MAX)
    masked = np.clip(alpha * (energy / max(ref_energy, 1e-9)) ** gamma, floor, alpha)
    strength = np.minimum(masked, limit)
    carriers = strength >= min_strength
    strength = np.where(carriers, strength, 0.0)

    # A mostly white or black picture (a sticker flattened onto white, a screenshot with big black bars) can leave
    # too few blocks to read the payload back: each bit needs enough votes, and skipping every saturated block
    # would leave it with a handful. Then - and only then - just enough saturated blocks, the ones with the most
    # headroom, come back at rescue_fraction * alpha, written the old way (the pattern clips, half of it survives).
    deficit = int(min_votes_per_bit * n_bits) - int(carriers.sum())
    if n_bits and deficit > 0:
        skipped = np.flatnonzero(~carriers.reshape(-1))
        if skipped.size:
            best = skipped[np.argsort(-limit.reshape(-1)[skipped], kind="stable")[:deficit]]
            flat = strength.reshape(-1)
            flat[best] = np.maximum(masked.reshape(-1)[best], alpha * rescue_fraction)
    return strength


# --- Where the bits of a watermark ID sit: the lattice layout ---------------------------------------------------------
#
# An ID is ID_PERIOD_BITS = 112 bits written over and over, one bit per 8x8 block. Block (r, c) of the picture carries
#
#     bit (ID_LATTICE_SLOPE * r + c) mod 112
#
# whatever the picture's size. Cutting the picture at block (R0, C0) then only rotates the 112 bits, by
# phi = (ID_LATTICE_SLOPE * R0 + C0) mod 112, and a reader finds phi by trying 112 rotations (find_id_in_lattice_grid) -
# no matter which edges were trimmed or how wide the original was.
#
# Before this the bits ran in RASTER order: block number r * bw0 + c, bw0 being the picture's width in blocks WHEN STAMPED.
# That is the same lattice with a slope of bw0 mod 112 - a parameter only the original width knew. A left/right trim
# changed the width and so the slope: the plain reader (which takes the copy's own width for it) read nothing, and
# resync.py had to search all 112 slopes x 112 rotations; widths that share a factor with 112 (56 blocks = 448 px, 112 =
# 896 px, ...) also left some columns carrying only some of the bits, so a trim there lost bits for good. A fixed slope
# removes all three. Marks stamped the old way are still read (the readers try the lattice first, then the raster).
#
# The slope is 41, chosen on two grounds (bench/results/LATTICE-NOTES.md has the measurements):
#  - it is coprime with 112, so every column and every row holds ALL 112 bits, and every rectangle of at least 204 blocks
#    holds all of them (exhaustive over rectangles up to 112 x 112 blocks; bigger ones hold them trivially). tests/test_id_lattice.py
#    checks both. A slope of 1 would need a 57 x 57 square.
#  - it does not resonate with the periodic hosts the raster layout also struggled on. The slope decides which blocks share a
#    bit, and a host whose own pattern repeats every few blocks (a circuit board, a tiled texture, a spreadsheet) adds a bias to
#    each bit that is a sum along lines of that slope: for a few slopes (9, 17, 47, 65, ...) the bias is large enough that an ID
#    stamped on a dense periodic picture is not read at all (0 to 25% on the circuit-board host, against 100% for most). 41
#    reads on the circuit-board host in all four orientations, as well as the raster layout did at the same width, and better than
#    it on strongly tiled hosts. 31, which has the smallest coverage threshold (188 blocks), reads a transposed circuit board
#    29% of the time, which is why it is not used.
#  - its known blind spot is shared by every slope coprime with 112 (they are all odd, so a bit's parity is (r + c) mod 2): a host with a
#    16-px period in both directions (a fine weave) biases the bits, and the lattice then reads about 70% of crop + resize + JPEG copies of it
#    at any width, where the raster layout reads 100% at even widths in blocks and about 60% at odd ones. Even slopes cure that host and lose
#    16-px vertical stripes instead (bench/results/LATTICE-NOTES.md, 5b), so there is no slope without a blind spot.
# THE SLOPE IS PART OF THE FORMAT: a picture stamped with one slope cannot be read with another, so it must never be changed
# for new stamps without keeping the old one as another hypothesis (as the raster layout is kept below).
ID_PERIOD_BITS = 32 + 8 * wmid.WM_ID_LENGTH      # an ID is a 4-byte length header + WM_ID_LENGTH ASCII characters: 112 bits
ID_LATTICE_SLOPE = 41
ID_LATTICE_MIN_BLOCKS = 204                      # every rectangle of this many blocks or more holds all ID_PERIOD_BITS bits


def id_lattice_bins(bh, bw):
    """(bh, bw) int array: which of the 112 bits (the lattice "bin") sits in block (r, c) of a picture's block grid."""
    rows = (ID_LATTICE_SLOPE * (np.arange(bh, dtype=np.int32) % ID_PERIOD_BITS))[:, None]
    cols = (np.arange(bw, dtype=np.int32) % ID_PERIOD_BITS)[None, :]
    return (rows + cols) % ID_PERIOD_BITS


@functools.lru_cache(maxsize=None)
def _id_lattice_covers(bh, bw):
    """True if a picture of bh x bw blocks holds all 112 bits of the lattice (the pattern repeats every 112 blocks in
    both directions, so a grid bigger than 112 either way is judged on its first 112)."""
    return len(np.unique(id_lattice_bins(min(bh, ID_PERIOD_BITS), min(bw, ID_PERIOD_BITS)))) == ID_PERIOD_BITS


def _is_id_payload(text, bits):
    """Whether `text` is a canonical watermark ID: the only payload written on the lattice (the decoders accept
    nothing but a canonical ID there, so a lenient spelling of an ID is a plain text payload, as before)."""
    return len(bits) == ID_PERIOD_BITS and wmid.parse(text) == text


def _payload_sign_grid(text, bh, bw, lattice=True):
    """The (bh, bw) grid of +-1 payload signs: block (r, c) carries one bit of `text`.

    A watermark ID goes on the lattice (see above) - unless the picture is too small for the lattice to hold all
    112 bits (fewer than 204 blocks in an awkward shape, e.g. 2 rows of 56), where the raster still does as long as it
    has 112 blocks. Any other payload goes in raster order, as it always did. `lattice=False` forces the raster for an
    ID too: how pictures were stamped before the lattice existed (tests and benchmarks use it to make such a picture).
    """
    bits = text_to_bits(text)
    if lattice and _is_id_payload(text, bits) and _id_lattice_covers(bh, bw):
        tiled = np.array(bits, dtype=np.float64)[id_lattice_bins(bh, bw)]
    else:
        n_blocks = bh * bw
        reps = max(1, n_blocks // len(bits))
        tiled = np.array((bits * (reps + 1))[:n_blocks], dtype=np.float64).reshape(bh, bw)
    return np.where(tiled > 0, 1.0, -1.0)


def spread_spectrum_block_strengths(base_rgba, text, key, alpha=DEFAULT_SS_ALPHA, *, ref_energy=SS_REF_ENERGY,
                                    gamma=SS_GAMMA, floor_fraction=SS_FLOOR_FRACTION, clip_pixels=SS_CLIP_PIXELS,
                                    min_strength=SS_MIN_STRENGTH, min_votes_per_bit=SS_MIN_VOTES_PER_BIT,
                                    rescue_fraction=SS_RESCUE_FRACTION):
    """The (bh, bw) strength map embed_spread_spectrum() would use for this image and payload (0 = block skipped).
    Split out so callers and tests can see where the mark goes without embedding it."""
    width, height = base_rgba.size
    bh, bw = height // SS_BLOCK, width // SS_BLOCK
    rgb = np.asarray(base_rgba.convert("RGB"))
    pn = _ss_pn_vector(key, len(SS_COEFF_POSITIONS))
    sign = _payload_sign_grid(text, bh, bw)
    return _block_strengths(rgb, pn, sign, alpha, ref_energy, gamma, floor_fraction, clip_pixels,
                            min_strength, len(text_to_bits(text)), min_votes_per_bit, rescue_fraction)


def embed_spread_spectrum(base_rgba, text, key, alpha=DEFAULT_SS_ALPHA, adaptive=True, *, ref_energy=SS_REF_ENERGY,
                          gamma=SS_GAMMA, floor_fraction=SS_FLOOR_FRACTION, clip_pixels=SS_CLIP_PIXELS,
                          min_strength=SS_MIN_STRENGTH, min_votes_per_bit=SS_MIN_VOTES_PER_BIT,
                          rescue_fraction=SS_RESCUE_FRACTION):
    """Embed `text` as a block-DCT spread-spectrum mark in the luma channel.
    `key` must be reused unchanged when decoding (see module docstring).
    Unlike embed_invisible(), this survives ordinary JPEG recompression and
    a block-aligned crop, at the cost of needing a reasonably sized image
    and being slower to embed/decode.

    `alpha` is the strength in the busiest blocks. With `adaptive=True` (the default) every other block gets
    less, in proportion to how much the image can hide there, and blocks that are saturated white/black are
    skipped (see the constants above SS_REF_ENERGY). `adaptive=False` writes the same +-alpha into every block,
    the behaviour before the strength map existed. Decoding is identical either way.

    Raises PayloadError (a ValueError) if the image doesn't have enough 8x8 blocks to embed
    even a single copy of the payload.
    """
    width, height = base_rgba.size
    bh, bw = height // SS_BLOCK, width // SS_BLOCK
    n_blocks = bh * bw

    bits = text_to_bits(text)
    if not bits:
        return base_rgba
    if n_blocks < len(bits):
        raise PayloadError(
            f"Image too small for a spread-spectrum payload of this length: "
            f"only {n_blocks} usable 8x8 blocks ({bh * SS_BLOCK}x{bw * SS_BLOCK}px) "
            f"but {len(bits)} bits are needed. Use a larger image or shorter text."
        )
    rgb = np.asarray(base_rgba.convert("RGB"))                      # uint8: no float copy of the picture is made
    sign = _payload_sign_grid(text, bh, bw)
    pn = _ss_pn_vector(key, len(SS_COEFF_POSITIONS))
    if adaptive:
        strength = _block_strengths(rgb, pn, sign, alpha, ref_energy, gamma, floor_fraction,
                                    clip_pixels, min_strength, len(bits), min_votes_per_bit, rescue_fraction)
    else:
        strength = alpha                       # one scalar: the same +-alpha in every block

    # Write the mark. Adding strength * sign * pn to the 16 band coefficients is adding strength * sign times the
    # fixed pixel pattern _pattern_unit(pn) to the block's luma (the DCT is linear), and a luma change is the same
    # change in R, G and B (Y -> RGB adds it to all three; see _clip_limited_strength). So: round the per-pixel
    # change to whole gray levels and add it to the 8-bit picture, one strip of block rows at a time.
    signed = strength * sign
    pattern = _pattern_unit(pn).astype(np.float32)
    out = np.array(rgb)                                              # the one full-size working copy (uint8)
    rows = _strip_block_rows(bw)
    for r0 in range(0, bh, rows):
        r1 = min(r0 + rows, bh)
        delta = signed[r0:r1].astype(np.float32)[:, :, None, None] * pattern             # (rows, bw, 8, 8)
        steps = np.floor(delta + np.float32(0.5)).astype(np.int16)
        steps = steps.transpose(0, 2, 1, 3).reshape((r1 - r0) * SS_BLOCK, bw * SS_BLOCK)
        region = out[r0 * SS_BLOCK: r1 * SS_BLOCK, : bw * SS_BLOCK]
        region[...] = np.clip(region + steps[..., None], 0, 255).astype(np.uint8)
    return rgba_keeping_alpha(Image.fromarray(out, "RGB"), base_rgba)


def _as_picture(rgb_image):
    """`rgb_image` as an HxWx3 array in its own dtype (uint8 for a PIL image): unlike np.asarray(..., dtype=np.float64)
    this does not make a float copy of the whole picture, 8 bytes per channel value where the picture needs 1."""
    if hasattr(rgb_image, "convert"):
        # convert() on a picture that is already RGB still makes a full copy; skip it
        rgb_image = rgb_image if getattr(rgb_image, "mode", None) == "RGB" else rgb_image.convert("RGB")
    return np.asarray(rgb_image)


def _luma_rows(source, start, stop):
    """Rows [start, stop) of the luma plane of `source` as float64: `source` is a 2-D luma array (sliced as it is) or an
    HxWx3 picture (BT.601 luma of just those rows, the same expression, so the same values bit for bit, as
    _rgb_to_y() gives on a float64 copy of the whole picture)."""
    if source.ndim == 2:
        return source[start:stop]
    rgb = source[start:stop].astype(np.float64)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def _luma_plane(rgb_image, dtype=np.float64):
    """The whole luma plane of a PIL image or HxWx3 array (float64 by default: bit-identical to _rgb_to_y(...)[0]; with
    dtype=np.float32 exactly that, rounded to float32), built a few rows at a time: the 8-bit picture stays 8-bit, and
    no Cb / Cr planes or float64 RGB copy (40 bytes per pixel between them) exist. For the readers that need the plane
    itself, to resize it."""
    rgb = _as_picture(rgb_image)
    h, w = rgb.shape[:2]
    y = np.empty((h, w), dtype=dtype)
    step = max(1, _SS_STRIP_PIXELS // max(w, 1))
    for r0 in range(0, h, step):
        y[r0:r0 + step] = _luma_rows(rgb, r0, min(r0 + step, h))
    return y


class BlockArray(np.ndarray):
    """Per-block values in raster order (what the readers below work on) that remember how many blocks make a ROW of the
    picture they came from: `blocks_wide`. The lattice layout of an ID (see above) is a function of (row, column), so a
    reader handed the flat array needs the row length to find the rows again - this carries it, so every existing call
    chain (spread_spectrum_block_correlations -> find_spread_spectrum_id, and the mirror and resize searches) works
    unchanged. It is kept through anything that leaves the shape alone and dropped by anything that changes it (a slice,
    a reshape, a sum), so it can never describe an array it does not fit; None then, and the readers fall back to
    the raster layout alone."""

    blocks_wide = None

    def __array_finalize__(self, obj):
        wide = getattr(obj, "blocks_wide", None)
        self.blocks_wide = wide if wide is not None and getattr(obj, "shape", None) == self.shape else None


def _as_blocks(array, blocks_wide):
    out = array.view(BlockArray)
    out.blocks_wide = blocks_wide
    return out


def _band_coefficients(source):
    """The 16 embedding-band DCT coefficients of every 8x8 block, shape (bh * bw, 16), raster order of blocks: all the
    reader ever looks at (a BlockArray: it knows the picture's width in blocks). `source` is a 2-D luma array or an HxWx3 picture (luma is then made a strip at a time).
    Each block's coefficients are a (64 -> 16) projection of its pixels (_SS_BASIS), done a strip of block rows at a
    time, so the cost in memory is the strip, not 64 float64 coefficients for every block of the picture (what the
    full DCT of the whole image used to hold - 56 bytes per pixel with the RGB and luma planes)."""
    h, w = source.shape[:2]
    bh, bw = h // SS_BLOCK, w // SS_BLOCK
    out = _as_blocks(np.empty((bh * bw, len(SS_COEFF_POSITIONS))), bw)
    if bh == 0 or bw == 0:
        return out
    rows = _strip_block_rows(bw)
    for r0 in range(0, bh, rows):
        r1 = min(r0 + rows, bh)
        luma = _luma_rows(source, r0 * SS_BLOCK, r1 * SS_BLOCK)[:, : bw * SS_BLOCK]
        blocks = luma.reshape(r1 - r0, SS_BLOCK, bw, SS_BLOCK).transpose(0, 2, 1, 3).reshape(
            (r1 - r0) * bw, SS_BLOCK * SS_BLOCK)
        out[r0 * bw: r1 * bw] = blocks @ _SS_BASIS.T
    return out


def spread_spectrum_block_correlations(rgb_image, key):
    """The raw per-block correlation against `key`'s spreading sequence, one
    float per 8x8 block in raster order (a BlockArray, which also knows the picture's width in blocks) - the "soft" signal
    find_spread_spectrum_payload() combines across repeats before making
    any hard bit decision. Split out so callers/tests can inspect the raw
    signal directly.
    """
    return _ss_correlations_from_coeffs(_band_coefficients(_as_picture(rgb_image)), key)


def _ss_correlations_from_coeffs(coeffs, key):
    pn = _ss_pn_vector(key, len(SS_COEFF_POSITIONS))
    return _as_blocks(np.ascontiguousarray(coeffs @ pn), getattr(coeffs, "blocks_wide", None))


def _ss_correlations_from_luma(y, key):
    """spread_spectrum_block_correlations() minus the RGB->luma step, so
    rescale.py can resample luma once and reuse this directly."""
    return _ss_correlations_from_coeffs(_band_coefficients(y), key)


def spread_spectrum_block_correlations_multi(rgb_image, keys, chunk=32):
    """spread_spectrum_block_correlations() for many keys at once, as a generator of
    (key, corrs) in the order given. The expensive part - RGB->luma and the 16 band coefficients of every
    block - doesn't depend on the key, and neither does the +-1 spreading sequence's
    shape (one fixed sequence per key, applied to every block), so the per-key work is
    a single 16-element dot product per block: computed for `chunk` keys per matrix
    multiply (bounded memory on a big image) after one shared pass over the picture. The
    coefficients are (blocks x 16), 2 bytes per pixel, so a whole ledger's keys can be scanned
    without the picture being held as float64 DCT blocks.
    """
    coeffs = _band_coefficients(_as_picture(rgb_image))
    keys = list(keys)
    for start in range(0, len(keys), chunk):
        group = keys[start:start + chunk]
        pn = np.stack([_ss_pn_vector(k, len(SS_COEFF_POSITIONS)) for k in group], axis=1)
        corr = coeffs @ pn
        for j, key in enumerate(group):
            yield key, _as_blocks(np.ascontiguousarray(corr[:, j]), getattr(coeffs, "blocks_wide", None))


def _printable_payload(text):
    """True if every character is printable, or one of the three control
    characters real text payloads legitimately use for layout (tab,
    newline, CR). Also used by rescale.py's resize search; kept here since
    find_spread_spectrum_payload() below is the other, more fundamental,
    place a decoded payload needs this check.
    """
    return all(ch.isprintable() or ch in "\t\n\r" for ch in text)


def _decode_candidate(corrs, phase, period, max_length, exact_length=None):
    """Fold every repeat of `period` blocks starting at block `phase`, threshold, and accept the result only if it
    is a well-formed payload: a plausible length header, valid UTF-8, printable. Returns (repeats, text) or None.
    With `exact_length` the header must also say exactly that length (the soft search below hypothesised it)."""
    n = len(corrs)
    num_repeats = (n - phase) // period
    if num_repeats < 1:
        return None
    usable = phase + num_repeats * period
    combined = corrs[phase:usable].reshape(num_repeats, period).sum(axis=0)
    combined_bits = (combined > 0).astype(np.uint8)

    decoded_length = int(np.packbits(combined_bits[:32]).view(">u4")[0])
    if not (0 < decoded_length <= max_length) or 32 + decoded_length * 8 > period:
        return None
    if exact_length is not None and decoded_length != exact_length:
        return None
    payload_bits = combined_bits[32 : 32 + decoded_length * 8]
    try:
        text = np.packbits(payload_bits).tobytes().decode("utf-8")
    except UnicodeDecodeError:
        return None
    if not _printable_payload(text):
        return None
    return num_repeats, text


# Soft length-header search (find_spread_spectrum_payload's second stage). Text payloads up to this many bytes are
# looked for by hypothesising the length; longer ones only through the hard-bit bootstrap.
SOFT_HEADER_MIN_LENGTH = 3     # 1-2 character payloads are too easily matched by chance to be worth hypothesising
SOFT_HEADER_MAX_LENGTH = 255
SOFT_HEADER_MIN_Z = 3.0        # matched-filter score, in noise standard deviations, below which a hypothesis is dropped
SOFT_HEADER_PER_PERIOD = 3     # best phases tried per hypothesised length


def _soft_header_candidates(corrs, max_length):
    """(z, phase, period, length) hypotheses, best first: for each payload length L, fold the correlations at the
    period that length implies (32 header bits + 8L payload bits) and slide the 32 known header bits of L along it
    as a matched filter. Phase 0's fold serves every phase (a rotation of it, edge repeats aside); the exact fold
    is redone by _decode_candidate for whatever is kept."""
    n = len(corrs)
    found = []
    for length in range(SOFT_HEADER_MIN_LENGTH, min(max_length, SOFT_HEADER_MAX_LENGTH) + 1):
        period = 32 + 8 * length
        reps = n // period
        if reps < 2:
            break
        fold = corrs[: reps * period].reshape(reps, period).sum(axis=0)
        sigma = 1.4826 * np.median(np.abs(fold - np.median(fold))) + 1e-12
        header = np.array([1.0 if (length >> (31 - i)) & 1 else -1.0 for i in range(32)])
        ext = np.concatenate([fold, fold[:31]])
        z = (sliding_window_view(ext, 32) @ header) / (sigma * np.sqrt(32.0))
        for phase in np.argsort(-z)[:SOFT_HEADER_PER_PERIOD]:
            if z[phase] >= SOFT_HEADER_MIN_Z:
                found.append((float(z[phase]), int(phase), period, length))
    found.sort(reverse=True)
    return found


def find_spread_spectrum_payload(corrs, max_length=10000, soft_header=True):
    """Decode a payload from per-block correlation values, combining every
    repeat of a candidate period before thresholding (see module docstring
    on why this matters - a single repeat can have a double-digit percent
    raw bit error rate and still decode cleanly once enough repeats are
    summed).

    Candidate (offset, period) pairs are bootstrapped the same way
    extract_invisible.py's LSB decoder finds candidates: every 32-bit window
    of the hard-thresholded correlations is tried as a length header.
    Whichever candidate combines the most repeats, decodes as valid UTF-8,
    AND is printable text (see _printable_payload - allows tab/newline/CR)
    wins, on the theory that the genuine mark has far more repeats
    available to combine than a spurious one found by chance.

    That bootstrap needs one repeat's 32 header bits to survive hard-thresholding bit-exact, which is far stricter
    than what limits recovery (the sum over many repeats can be clean while no single repeat is). It gets harder
    the more blocks carry little or nothing - every block the strength map left weak or skipped, and every smooth
    block a JPEG flattened, reads as a coin flip - so when it finds nothing, a second stage looks for the header
    softly: see _soft_header_candidates. It only runs when the first stage found nothing, so every payload the
    first stage reads is read exactly as before; and it only accepts a candidate whose folded header says exactly
    the length that was hypothesised, on top of the same UTF-8/printable checks. `soft_header=False` turns the
    second stage off (the decoder as it was before it existed - for tests and A/B measurements).

    The printable check matters even here, not just in the rescale search:
    measured on 10 hand-made periodic (never-stamped) test images, this
    plain, unresized decode alone accepted control-byte runs (NUL, repeated
    0x55, ...) as "found" on 8/90 trials before this check was added, all
    valid UTF-8 but nothing a real text payload would ever contain (see
    bench/results/P2-NOTES.md §6.6 and bench/experiments/
    plain_decode_printable.py). A real payload with legitimate control
    characters (\\t \\n \\r) still round-trips - checked in the same script
    and in tests/test_spread_spectrum.py.
    """
    corrs = np.asarray(corrs, dtype=np.float64)
    n = len(corrs)
    if n < 32:
        return None

    hard_bits = (corrs > 0).astype(np.uint32)
    windows = sliding_window_view(hard_bits, 32)
    weights = (1 << np.arange(31, -1, -1)).astype(np.uint32)
    lengths = windows @ weights
    candidate_offsets = np.flatnonzero((lengths > 0) & (lengths <= max_length))

    best = None  # (num_repeats_combined, text)
    tried_periods = set()
    for offset in candidate_offsets:
        offset = int(offset)
        length = int(lengths[offset])
        period = 32 + length * 8
        if period in tried_periods or period > n:
            continue
        tried_periods.add(period)

        got = _decode_candidate(corrs, offset % period, period, max_length)
        if got is not None and (best is None or got[0] > best[0]):
            best = got

    if best is not None or not soft_header:
        return best[1] if best else None

    for _, phase, period, length in _soft_header_candidates(corrs, max_length):
        got = _decode_candidate(corrs, phase, period, max_length, exact_length=length)
        if got is not None:
            return got[1]
    return None


# A --id payload has a fixed shape - 4-byte length header + WM_ID_LENGTH ASCII characters (wmid.py) - so its period on
# the wire is known in advance: ID_PERIOD_BITS, defined with the lattice layout above.

_ID_ALPHABET_OK = np.zeros(256, dtype=bool)
_ID_ALPHABET_OK[np.frombuffer(wmid.ALPHABET.encode("ascii"), dtype=np.uint8)] = True
# _ID_PAYLOAD_BINS[phi, i]: the lattice bin that holds payload bit i (after the 32 header bits) when the picture was cut at a
# phase of phi - the reading side of "phi rotates the 112 bits".
_ID_PAYLOAD_BINS = (np.arange(32, ID_PERIOD_BITS)[None, :] - np.arange(ID_PERIOD_BITS)[:, None]) % ID_PERIOD_BITS
_ID_TABLE_BINS = id_lattice_bins(ID_PERIOD_BITS, ID_PERIOD_BITS).ravel()      # the lattice bin of each cell of fold_blocks()


def fold_blocks(grid):
    """G[rho, m] = sum of grid[r, c] over r = rho, c = m (mod 112): a whole (bh, bw) block grid reduced to a 112 x 112
    table. Both ID layouts depend on a block's row and column only modulo 112, so everything a reader needs from the
    grid - however large - is in this table (resync.py also searches the raster layout on it)."""
    bh, bw = grid.shape
    period = ID_PERIOD_BITS
    hp, wp = -(-bh // period) * period, -(-bw // period) * period
    pad = np.zeros((hp, wp), dtype=np.float64)
    pad[:bh, :bw] = grid
    return pad.reshape(hp // period, period, wp // period, period).sum(axis=(0, 2))


def read_id_from_table(table):
    """(id, phase, confidence) of the most confident canonical, check-valid ID a folded block grid (fold_blocks) holds on the
    lattice, trying all 112 rotations of it - or None. `phase` is phi above: 0 for an uncropped picture,
    (ID_LATTICE_SLOPE * R0 + C0) mod 112 for one cut at block (R0, C0). `confidence` is the total correlation mass
    behind the 80 payload bits (what picks between candidate reads elsewhere). The accept rule is the one
    find_spread_spectrum_id() has always had - an ID with valid check characters, whose chance on noise is ~2**-40 per
    rotation - so 112 rotations are as safe against a false read as the 112 phases of the raster reader were."""
    bins = np.bincount(_ID_TABLE_BINS, weights=table.ravel(), minlength=ID_PERIOD_BITS)
    b = bins[_ID_PAYLOAD_BINS]                                                   # (112 phi, 80 payload bits)
    by = np.packbits(b > 0, axis=1)                                              # (112, 10 bytes)
    best = None
    for phi in np.flatnonzero(_ID_ALPHABET_OK[by].all(axis=1)):
        text = by[phi].tobytes().decode("ascii")
        if wmid.parse(text) != text:                  # canonical form only (parse() is lenient on purpose)
            continue
        confidence = float(np.abs(b[phi]).sum())
        if best is None or confidence > best[2]:
            best = (text, int(phi), confidence)
    return best


def find_id_in_lattice_grid(grid):
    """read_id_from_table() for a (bh, bw) grid of block correlations: (id, phase, confidence) or None (also for a grid of
    fewer blocks than one ID has bits)."""
    if grid.size < ID_PERIOD_BITS:
        return None
    return read_id_from_table(fold_blocks(grid))


def find_spread_spectrum_id(corrs):
    """Decode a watermark ID (wmid.py) from per-block correlations, using the
    fact that an ID's period is known: 112 bits, always.

    find_spread_spectrum_payload() has to discover the period, and it does so
    by hoping that at least one single repeat of the 32-bit length header
    survives *bit-exact* in the hard-thresholded raw correlations. That is a
    much stricter condition than the one that actually limits recovery: with a
    raw bit error rate of 20%, all 32 header bits of one repeat are right with
    probability 0.8**32 (~0.08%), yet the sum over dozens of repeats can still
    be perfectly clean. The bench calls this "signal intact, decoder loses
    sync" (bench/results/P1-NOTES.md) - combined BER 0.000 and no payload.

    Here nothing needs to be discovered. For each of the 112 possible phases
    (where in the raster the period starts - a top crop or an offset shifts
    it), sum every repeat, hard-threshold the 80 payload bits, and accept a
    phase only if those bytes are a *canonical, check-valid ID* - the same
    strict shape extract already demands. The header bits are deliberately
    not used: a bit error there would only cost a decode the payload alone
    can still make. A random 80-bit string is a valid ID with probability
    ~2**-40 (each byte must land in the 32-character alphabet: 2**-30, then
    10 check bits), so over 112 phases a false accept on a mark-free image is
    ~1e-10 - unlike find_spread_spectrum_payload(), whose accept rule is only
    "valid UTF-8".

    A picture stamped with the lattice layout (see above) is read first, when `corrs` knows how many blocks make a row of
    the picture (a BlockArray: what spread_spectrum_block_correlations() returns): 112 rotations of the lattice, which
    reads ANY crop that keeps whole blocks, left, right, top or bottom. The raster phases below are the layout of
    pictures stamped before it, and what the readers fall back to for a bare array.

    Returns the ID (canonical form) or None. Only usable when the payload IS
    an ID; on any other payload it simply returns None.
    """
    blocks_wide = getattr(corrs, "blocks_wide", None)
    corrs = np.asarray(corrs, dtype=np.float64)
    n = len(corrs)
    period = ID_PERIOD_BITS
    if n < period:
        return None
    if blocks_wide and n % blocks_wide == 0:
        hit = find_id_in_lattice_grid(corrs.reshape(-1, blocks_wide))
        if hit is not None:
            return hit[0]

    best = None  # (confidence, id)
    for phase in range(period):
        repeats = (n - phase) // period
        if repeats < 1:
            continue
        combined = corrs[phase:phase + repeats * period].reshape(repeats, period).sum(axis=0)
        payload = combined[32:]
        try:
            text = np.packbits((payload > 0).astype(np.uint8)).tobytes().decode("ascii")
        except UnicodeDecodeError:
            continue
        if wmid.parse(text) != text:          # canonical form only (parse() is lenient on purpose)
            continue
        confidence = float(np.abs(payload).sum())
        if best is None or confidence > best[0]:
            best = (confidence, text)
    return best[1] if best else None


def find_spread_spectrum_payload_or_id(corrs, max_length=10000):
    """What a reader that doesn't know what it is looking for should call: a watermark ID if the
    correlations hold one, otherwise whatever find_spread_spectrum_payload() finds.

    The ID decoder goes first because its accept rule is far stricter (a check-valid, canonical ID, versus
    "valid UTF-8"), and a payload that is not an ID always falls through to the legacy decoder unchanged - so
    text payloads read back exactly as before, and an ID that the legacy decoder would have missed, or garbled,
    is now read. Measured: bench/results/P2-NOTES.md.
    """
    wm_id = find_spread_spectrum_id(corrs)
    return wm_id if wm_id is not None else find_spread_spectrum_payload(corrs, max_length=max_length)
