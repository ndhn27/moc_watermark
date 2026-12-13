"""Round-trip tests for the LSB invisible watermark: wmcore.embed_invisible()
paired with extract_invisible.py's extract_invisible(). This is exactly the
kind of thing that's tedious to check by eye (open the image, run the
extractor, read the printed string) but trivial to pin down as an
automated assertion. embed_invisible must save losslessly (PNG) - JPEG
recompression is documented to destroy the payload, so that's not
something to assert against an encoder here, just a known property.
"""

import numpy as np
import pytest
from PIL import Image

import wmapp
import wmcore
from extract_invisible import extract_invisible  # cli/ is on sys.path via conftest.py
from wmapp.ledger import Ledger
from wmcore import wmid


def _solid_rgba_image(width=64, height=64, rgb=(120, 130, 140)):
    return Image.new("RGBA", (width, height), rgb + (255,))


def test_roundtrip_ascii():
    img = _solid_rgba_image()
    stamped = wmcore.embed_invisible(img, "@yourhandle")
    stamped.save("/tmp/_wm_test_ascii.png")  # must be lossless (PNG) to survive
    assert extract_invisible("/tmp/_wm_test_ascii.png") == "@yourhandle"


def test_roundtrip_unicode():
    # Vietnamese text exercises the utf-8 encode/decode path, not just ascii.
    text = "Bản quyền © Kiobh 2026"
    img = _solid_rgba_image()
    stamped = wmcore.embed_invisible(img, text)
    stamped.save("/tmp/_wm_test_unicode.png")
    assert extract_invisible("/tmp/_wm_test_unicode.png") == text


def test_roundtrip_empty_string():
    img = _solid_rgba_image()
    stamped = wmcore.embed_invisible(img, "")
    stamped.save("/tmp/_wm_test_empty.png")
    # length header is 0, so extract_invisible's `length <= 0` guard returns
    # None rather than an empty string - document that behavior explicitly.
    assert extract_invisible("/tmp/_wm_test_empty.png") is None


def test_extract_on_unstamped_image_returns_none():
    # A flat image whose red-channel value has LSB 0 (100 = 0b01100100) means
    # every "length" bit read back is 0 -> decoded length is 0 -> None,
    # deterministically (as opposed to a noisy image, where a stray header
    # could rarely happen to decode as some garbage-but-valid utf-8 string).
    img = _solid_rgba_image(rgb=(100, 100, 100))
    img.save("/tmp/_wm_test_unstamped.png")
    assert extract_invisible("/tmp/_wm_test_unstamped.png") is None


def test_extract_on_random_noise_does_not_false_positive():
    # A large, genuinely random image (not stamped at all) is the realistic
    # adversarial case for the corroboration check: with enough pixels,
    # short spurious "valid UTF-8" decodes at a single offset do happen by
    # chance, so a correct implementation must not accept one on sight -
    # see _find_payload()'s corroboration step in extract_invisible.py.
    rng = np.random.default_rng(0)
    arr = rng.integers(0, 256, size=(512, 512, 3), dtype=np.uint8)
    Image.fromarray(arr, "RGB").save("/tmp/_wm_test_noise.png")
    assert extract_invisible("/tmp/_wm_test_noise.png") is None


def test_survives_top_left_corner_painted_over():
    # This is the whole point of tiling the payload across the image
    # (see wmcore.embed_invisible's docstring): a repeat should still be
    # readable even if the copy at the very start of the image (the
    # top-left corner, offset 0 in raster order) is destroyed. Regression
    # test for the extractor only ever having looked at offset 0.
    img = _solid_rgba_image(width=64, height=64)
    stamped = wmcore.embed_invisible(img, "@yourhandle")
    arr = np.array(stamped.convert("RGB"))
    arr[0:10, :] = (10, 10, 10)  # paint over the first ~10 rows (kills the offset-0 copy)
    Image.fromarray(arr, "RGB").save("/tmp/_wm_test_corner_painted.png")
    assert extract_invisible("/tmp/_wm_test_corner_painted.png") == "@yourhandle"


def test_survives_top_rows_cropped():
    # Same idea as the paint-over case, but via an actual crop (removing
    # rows, keeping full width) rather than overwriting pixels in place.
    img = _solid_rgba_image(width=64, height=64)
    stamped = wmcore.embed_invisible(img, "@yourhandle")
    arr = np.array(stamped.convert("RGB"))
    cropped = arr[10:, :]  # drop the top 10 rows entirely
    Image.fromarray(cropped, "RGB").save("/tmp/_wm_test_rows_cropped.png")
    assert extract_invisible("/tmp/_wm_test_rows_cropped.png") == "@yourhandle"


# --- an image too small for the payload is refused, not written with the payload cut off ---------------------------
# Before: a 10x10 image given a 112-bit ID was saved without a word, the ledger recorded the "lsb" layer as carrying the ID,
# and reading it back found nothing. embed_spread_spectrum() already raised ValueError there; now this does too.
# The floor is two full copies (wmcore.invisible.LSB_MIN_COPIES): the reader only reports a payload it finds twice.

def _noise_rgba(w, h, seed=0):
    arr = np.random.default_rng(seed).integers(0, 256, (h, w, 3), dtype=np.uint8)
    return Image.fromarray(arr, "RGB").convert("RGBA")


def _read(img):
    from wmcore.invisible import _find_payload
    return _find_payload(np.asarray(img.convert("RGB"), dtype=np.uint8)[..., 0].reshape(-1) & 1)


def test_a_10x10_image_cannot_carry_a_112_bit_id():
    with pytest.raises(ValueError, match="too small"):
        wmcore.embed_invisible(_noise_rgba(10, 10), wmid.generate())


def test_the_error_says_how_many_pixels_there_are_and_how_many_are_needed():
    with pytest.raises(ValueError) as e:
        wmcore.embed_invisible(_noise_rgba(10, 10), wmid.generate())
    assert "100 pixels (10x10px)" in str(e.value) and "224 are needed" in str(e.value)


@pytest.mark.parametrize("text", ["@", "@me", "@yourhandle", "K7M2-QX9TA", "Bản quyền © Kiobh 2026"])
def test_the_floor_is_exactly_two_copies(text):
    need = wmcore.invisible.LSB_MIN_COPIES * len(wmcore.text_to_bits(text))
    assert wmcore.invisible.LSB_MIN_COPIES == 2
    with pytest.raises(ValueError):
        wmcore.embed_invisible(_noise_rgba(1, need - 1), text)
    assert _read(wmcore.embed_invisible(_noise_rgba(1, need), text)) == text      # exactly two copies: read back


def test_an_embed_never_succeeds_without_being_readable():
    # The contract in one loop: for every size, either the embed refuses or the payload reads back whole.
    for text in ("@me", wmid.generate()):
        refused = readable = 0
        for w in range(1, 25):
            for h in range(1, 25):
                try:
                    out = wmcore.embed_invisible(_noise_rgba(w, h, seed=w * 100 + h), text)
                except ValueError:
                    refused += 1
                    continue
                assert _read(out) == text, (text, w, h)
                readable += 1
        assert refused and readable


def test_lsb_and_spread_refuse_a_too_small_image_the_same_way():
    img = _noise_rgba(10, 10)
    with pytest.raises(ValueError):
        wmcore.embed_invisible(img, wmid.generate())
    with pytest.raises(ValueError):
        wmcore.embed_spread_spectrum(img, wmid.generate(), 5)


def test_an_empty_text_is_still_a_no_op_on_a_tiny_image():
    wmcore.embed_invisible(_noise_rgba(3, 3), "")           # as before: nothing to refuse, nothing to read back


def test_a_payload_the_reader_would_not_return_is_refused_rather_than_written():
    for text in ("a\x00b", "\x7f", "esc\x1b[0m"):
        with pytest.raises(ValueError, match="control characters"):
            wmcore.embed_invisible(_noise_rgba(64, 64), text)
    assert _read(wmcore.embed_invisible(_noise_rgba(64, 64), "một\ttab\nvà dòng")) == "một\ttab\nvà dòng"


def _stamp_file(tmp_path, w, h, mode="lsb"):
    src, out, led = tmp_path / "in.png", tmp_path / "out.png", str(tmp_path / "led.sqlite3")
    Image.fromarray(np.random.default_rng(1).integers(0, 256, (h, w, 3), dtype=np.uint8), "RGB").save(src)
    return src, out, led, dict(text="@me", stamp_id=True, invisible=True, invisible_mode=mode, ss_seed=5, ledger=led, seed=1)


def test_a_too_small_image_stamped_with_an_id_fails_and_the_ledger_does_not_claim_the_lsb_layer(tmp_path):
    src, out, led, opts = _stamp_file(tmp_path, 10, 10)
    with pytest.raises(ValueError, match="too small"):
        wmapp.watermark(str(src), str(out), **opts)
    assert not out.exists()
    (row,) = Ledger(led).recent()
    assert row["status"] == "failed" and not row["layers"]


def test_the_smallest_image_that_fits_is_stamped_recorded_and_read_back(tmp_path):
    src, out, led, opts = _stamp_file(tmp_path, 16, 14)         # 224 pixels = two copies of a 112-bit ID
    res = wmapp.watermark(str(src), str(out), **opts)
    assert "lsb" in res.id_layers
    got = wmapp.extract(str(out), mode="lsb", ledger=led, use_ledger=False)
    assert got.found and got.text == res.wm_id
