"""Invisible backup mark: LSB payload in the red channel (embed here, and the
read-back for it - plus the file-path read-back wrappers for the spread-spectrum
mark - which used to live in cli/extract_invisible.py and moved down so the
application layer (wmapp) and that CLI can both import them without a cycle;
extract_invisible.py still re-exports every name). Fast and needs no
key, but any recompression or resize destroys it - it lives in the
least-significant bit of raw pixel values, exactly the noise a lossy
encoder is designed to throw away. See spread.py for a mark that survives
JPEG recompression.
"""

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image

from .imageio import load_image
from .orient import ORIENTATIONS, find_spread_spectrum_payload_or_id_oriented, unflip
from .primitives import PayloadError, rgba_keeping_alpha, text_to_bits
from .rescale import DEFAULT_RESCALE_BUDGET_SECONDS, SS_RESCALE_RANGE, find_spread_spectrum_payload_rescaled
from .spread import (
    _printable_payload, find_spread_spectrum_id, find_spread_spectrum_payload_or_id, spread_spectrum_block_correlations,
    spread_spectrum_block_correlations_multi,
)


# The LSB reader (_find_payload below) only reports a payload it finds repeated back-to-back, so an image has to hold at
# least two full copies of (32-bit header + payload) for the mark to be readable at all.
LSB_MIN_COPIES = 2

# ...and a SHORT payload has to repeat more than that. A pattern of 40-56 bits (a one-to-three-character text) is
# cheap enough for structure to produce it twice in a row: a visible grid of repeated text laid over a flat black or
# clipped area gives rows like "31 zeros, 1, 00100010" at a 40-pixel period, which read as the payload '"' (found on a
# 24 MP picture, and on 1 of 72 darkened photos with a visible grid; test_lsb_junk.py). Chance and structure make
# two copies of 40 bits far likelier than two of 112, so the reader asks for enough identical consecutive copies to
# cover LSB_MIN_RUN_BITS bits: 2 for an ID (112 bits, so nothing changes for it), 4 for "@me", 6 for one character.
# The real mark is written as n // period copies back-to-back, so it always has them.
LSB_MIN_RUN_BITS = 224


def embed_invisible(base_rgba, text):
    """Spread `text` across the low bits of the R channel, repeated to fill
    the image (so it survives a crop that keeps a reasonably large region).
    Lossless output only (save as PNG) - JPEG recompression destroys this.

    Raises PayloadError (a ValueError) if the image has fewer pixels than LSB_MIN_COPIES full
    copies of the payload need (2 x (32 + 8 x len(text.encode())) pixels: 224
    for a 10-character ID). Before, a smaller image was silently written with
    the payload cut off - no error, and the mark read back as nothing - the
    way embed_spread_spectrum() already refuses an image too small for its
    payload. Also raises ValueError for a text the reader would not return
    (a control character other than tab, newline or carriage return - see
    _decode_at) - also PayloadError. An empty `text` is written as a zero-length header, as
    before (it reads back as nothing by design) and is not checked.
    """
    arr = np.asarray(base_rgba.convert("RGB"), dtype=np.uint8).copy()
    flat = arr[..., 0].reshape(-1)  # red channel, flattened
    bits = text_to_bits(text)
    if not bits:
        return base_rgba
    if not _printable_payload(text):
        raise PayloadError(
            "An LSB payload may not contain control characters other than tab, newline and carriage return: "
            "the reader does not return a text that has any, so the mark would be written and never read back."
        )
    if text and len(flat) < LSB_MIN_COPIES * len(bits):
        height, width = arr.shape[:2]
        raise PayloadError(
            f"Image too small for an LSB payload of this length: "
            f"only {len(flat)} pixels ({width}x{height}px) but {LSB_MIN_COPIES * len(bits)} are needed "
            f"({LSB_MIN_COPIES} copies of {len(bits)} bits: the reader reports a payload only when it finds it twice). "
            f"Use a larger image or shorter text."
        )
    reps = max(1, len(flat) // len(bits))
    tiled_bits = (bits * (reps + 1))[: len(flat)]
    bit_arr = np.array(tiled_bits, dtype=np.uint8)
    flat[:] = (flat & 0xFE) | bit_arr
    arr[..., 0] = flat.reshape(arr[..., 0].shape)
    return rgba_keeping_alpha(Image.fromarray(arr, "RGB"), base_rgba)


# Upper bound on a plausible decoded payload length (bytes), used only to
# cut down which 32-bit windows are worth trying as a header - not a limit
# on what embed_invisible() can write. Generous on purpose: raising it
# finds longer payloads at the cost of a few more (cheap, self-rejecting)
# candidates to check.
MAX_PLAUSIBLE_LENGTH = 10_000


def _decode_at(bits, offset, length, n):
    """Decode `length` payload bytes starting 32 bits after `offset`, or
    None if that range doesn't fit, isn't valid UTF-8, or isn't printable
    text (spread.py's _printable_payload: tab/newline/CR allowed, no other
    control character). Without the last check, the long runs of 0 or 1 in
    the red channel's low bit that any smooth, clipped or black region has
    (a black corner after a rotation, say) decode as a header of a few bytes
    followed by NUL bytes: valid UTF-8, and reported as a payload."""
    start = offset + 32
    end = start + length * 8
    if end > n:
        return None
    payload_bits = np.asarray(bits[start:end], dtype=np.uint8)
    byte_vals = np.packbits(payload_bits)
    try:
        text = byte_vals.tobytes().decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if _printable_payload(text) else None


_LSB_SCAN_BLOCK = 1 << 20        # offsets decoded per block by _find_payload (a few MB of temporaries per block)


def _copies_needed(period, n, row_width=None):
    """How many identical back-to-back copies of a `period`-bit header+payload the reader asks for in a stream of `n`
    bits whose rows are `row_width` bits wide (the whole stream if unknown): enough to cover LSB_MIN_RUN_BITS, but never
    more than a genuine mark can offer. A row of an unmodified mark holds at least row_width // period - 1 complete
    copies whatever their alignment (a crop to a narrower width breaks the run at every row end), and a small picture
    holds only n // period of them - which is what embed_invisible() already requires to be at least 2."""
    row = row_width if row_width else n
    return max(LSB_MIN_COPIES, min(-(-LSB_MIN_RUN_BITS // period), row // period - 1, n // period))


def _find_payload(bits, max_length=MAX_PLAUSIBLE_LENGTH, row_width=None):
    """Scan the flattened LSB bit-stream for a valid header+payload at ANY
    offset, not just position 0.

    embed_invisible() repeats (32-bit length header + payload bits)
    back-to-back for as many full copies as fit in the image, so a crop or
    paint-over that destroys the copy at offset 0 (the top-left corner)
    still leaves later copies intact elsewhere - as long as something
    actually looks for them. This does, by treating every offset as a
    candidate header start rather than assuming the first one is the
    only one worth trying.

    Vectorized so it stays fast on real image sizes: every 32-bit window
    is decoded as a big-endian length in one pass, and offsets whose
    "length" isn't plausible are discarded immediately.

    A raw "does 32 bits + a plausible length decode as UTF-8" test is too
    weak on its own - across a multi-megapixel image, ordinary pixel noise
    throws up occasional short byte sequences that happen to be valid
    UTF-8 by chance (single ASCII-range bytes especially), and the low bit of
    a real picture is far from random: smooth, clipped or black regions (a
    black corner after a 2-degree rotation) are long runs of one value, and a
    run of zeros followed by a few bits *is* a small length header. Measured
    on 120 never-stamped pictures, the old rule "accept the first plausible
    window if nothing better turns up" reported a payload on 56 of them.

    Because the real mark repeats with a fixed period (32 + length*8 bits),
    a genuine copy is accepted only when the copies around it are
    bit-for-bit the same (header and payload, so 40+ matching bits even for a
    one-character payload) - something unstamped pixels essentially never do -
    and enough of them in a row: _copies_needed() asks for two for an ID and
    more for a shorter payload, because a pattern that short can be produced
    twice by a visible grid laid over a flat black area.
    There is no fallback to a single uncorroborated candidate: a lone
    header-and-payload that nothing repeats is indistinguishable from chance,
    and answering "found" for it was a wrong answer more often than a right
    one. The price is that an image with fewer than two full copies of the
    payload (under 2 x (32 + 8 x bytes) pixels, e.g. 224 for a 10-character
    ID) cannot carry it - embed_invisible() refuses it - and a crop that
    leaves fewer than the needed adjacent copies is no longer read.
    `row_width` (the picture's width in pixels, when known) lets the count asked
    for shrink to what a narrow crop can still hold.
    Candidates must also be printable text (see _decode_at).
    """
    n = len(bits)
    if n < 32:
        return None

    bits_u8 = np.asarray(bits, dtype=np.uint8)
    weights = (1 << np.arange(31, -1, -1)).astype(np.uint32)

    # The 32-bit window at every offset is decoded a block of offsets at a time (the same offsets in the same order,
    # so the same first accepted candidate), so no uint32 copy of the whole bit stream and no full-size array of
    # decoded lengths exists: ~18 bytes per pixel became a few MB on a 12 MP picture.
    for start in range(0, n - 31, _LSB_SCAN_BLOCK):
        block = bits_u8[start:min(start + _LSB_SCAN_BLOCK + 31, n)].astype(np.uint32)
        lengths = sliding_window_view(block, 32) @ weights  # decoded 32-bit length at every offset of the block
        for rel in np.flatnonzero((lengths > 0) & (lengths <= max_length)):
            offset = start + int(rel)
            length = int(lengths[rel])
            text = _decode_at(bits, offset, length, n)
            if text is None:
                continue

            period = 32 + length * 8
            needed = _copies_needed(period, n, row_width)
            this_copy = bits_u8[offset:offset + period]
            run, pos = 1, offset + period
            while run < needed and pos + period <= n and np.array_equal(this_copy, bits_u8[pos:pos + period]):
                run += 1                                    # identical copies after this one...
                pos += period
            pos = offset - period
            while run < needed and pos >= 0 and np.array_equal(this_copy, bits_u8[pos:pos + period]):
                run += 1                                    # ...and before it
                pos -= period
            if run >= needed:
                return text  # enough identical copies in a row confirm this is the real mark

    return None


def extract_invisible(path, max_length=MAX_PLAUSIBLE_LENGTH):
    img = load_image(path)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")                        # palette, gray, CMYK...: the red channel of the RGB version
    red = np.asarray(img.getchannel("R"), dtype=np.uint8)   # one channel only: no RGB copy of the whole picture
    bits = red.reshape(-1) & 1
    return _find_payload(bits, max_length=max_length, row_width=red.shape[1])


def extract_spread_spectrum(path, key, max_length=MAX_PLAUSIBLE_LENGTH):
    """Read back a block-DCT spread-spectrum payload embedded by
    watermark.py --invisible --invisible-mode spread --ss-seed SEED. `key`
    is that seed (this layer's parameters kept their old name): the value
    used at embed time reads the mark for sure, but it is not a secret and a
    different one can read it too (see the module-level comment above
    wmcore.embed_spread_spectrum()). Works on a JPEG just as well as a PNG - that's
    the whole point of this mode over the default LSB one.
    """
    img = load_image(path).convert("RGB")
    corrs = spread_spectrum_block_correlations(img, key)
    return find_spread_spectrum_payload_or_id(corrs, max_length=max_length)


def iter_spread_spectrum_payloads(path, keys, max_length=MAX_PLAUSIBLE_LENGTH):
    """extract_spread_spectrum() for a list of candidate keys, lazily: yields (key, text_or_None)
    per key in order, sharing one DCT of the image between all of them (see
    spread_spectrum_block_correlations_multi), so a caller can stop at the first hit. A key
    that isn't the right one usually decodes to None, but - see the module comment above
    embed_spread_spectrum() - not always: the caller decides what counts as a real payload
    (wmapp.extract accepts only a well-formed watermark ID).
    """
    img = load_image(path).convert("RGB")
    for key, corrs in spread_spectrum_block_correlations_multi(img, keys):
        yield key, find_spread_spectrum_payload_or_id(corrs, max_length=max_length)


def extract_spread_spectrum_oriented(path, key, max_length=MAX_PLAUSIBLE_LENGTH, orientations=ORIENTATIONS):
    """extract_spread_spectrum() that also looks at a MIRRORED copy (left-right, top-bottom, both): returns an
    orient.OrientedMatch(text, orientation), `orientation` being what was done to the image ("none", "h",
    "v", "hv"). A watermark ID is read in any orientation; a free-text payload only unmirrored, exactly as
    extract_spread_spectrum() reads it - see wmcore/orient.py's docstring for why and for what was measured.
    `orientations` limits which are tried (e.g. only the mirrored ones: ("h", "v", "hv")).
    """
    img = load_image(path).convert("RGB")
    return find_spread_spectrum_payload_or_id_oriented(img, key, max_length=max_length, orientations=orientations)


def iter_spread_spectrum_payloads_oriented(path, keys, max_length=MAX_PLAUSIBLE_LENGTH, orientations=ORIENTATIONS):
    """iter_spread_spectrum_payloads() with mirroring: yields (key, text_or_None, orientation), one pass per
    orientation over all `keys` (the unmirrored pass first and exactly as before, then one ID-only pass per
    mirroring). Each pass shares one DCT between its keys and the next pass's DCT is only computed if the caller
    keeps iterating, so an unmirrored image found on the first pass costs nothing extra. Like the unoriented
    iterator, what counts as a real payload is the caller's call (wmapp.extract accepts only a watermark ID).
    """
    img = load_image(path).convert("RGB")
    keys = list(keys)
    for orientation in orientations:
        if orientation == "none":
            source = img
            def read(corrs):
                return find_spread_spectrum_payload_or_id(corrs, max_length=max_length)
        else:
            source = np.ascontiguousarray(unflip(np.asarray(img, dtype=np.uint8), orientation))
            read = find_spread_spectrum_id
        for key, corrs in spread_spectrum_block_correlations_multi(source, keys):
            yield key, read(corrs), orientation


def extract_spread_spectrum_rescaled(path, key, max_length=MAX_PLAUSIBLE_LENGTH,
                                     scale_range=SS_RESCALE_RANGE,
                                     max_seconds=DEFAULT_RESCALE_BUDGET_SECONDS, decoder=None):
    """extract_spread_spectrum() plus a search for a resize applied after
    embedding. Returns a wmcore.RescaleMatch: `factor` is the decode-time
    resize that recovered the payload (1.0 = none needed), `confidence` is a
    [0, 1] heuristic index (NOT a calibrated probability - see the "RESULT
    CONFIDENCE" section of wmcore/rescale.py's module docstring), and
    `budget_exhausted` tells a clean "not found" apart from "ran out of budget
    before finishing" (see `max_seconds`). Slower than the plain decode
    (typically a few seconds per megapixel-class image when the image was
    resized; more when nothing is found, up to `max_seconds`); see the
    comment block above find_spread_spectrum_payload_rescaled() in
    wmcore/rescale.py for how it works and what it can't recover.

    `decoder(corrs) -> text | None` chooses how a payload is read at every
    width the search tries. Default: an ID if the correlations hold one, else
    the text decoder (find_spread_spectrum_payload_or_id) - the same reader as
    extract_spread_spectrum(), so text payloads behave as before and IDs are
    also read where the text decoder alone loses them (bench/results/
    P2-NOTES.md, "Inside --rescale"). Pass wmcore.find_spread_spectrum_id to
    read IDs only.
    """
    img = load_image(path).convert("RGB")
    if decoder is None:
        def decoder(corrs):
            return find_spread_spectrum_payload_or_id(corrs, max_length=max_length)
    return find_spread_spectrum_payload_rescaled(
        img, key, scale_range=scale_range, max_length=max_length, max_seconds=max_seconds, decoder=decoder
    )
