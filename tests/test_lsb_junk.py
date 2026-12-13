"""The LSB reader (wmcore/invisible.py _find_payload) must answer "nothing here" for a picture that was never stamped.

Before, it reported a payload - usually one character, or NUL bytes - on 56 of 120 never-stamped test pictures (47%):
the low bit of a real picture is nothing like random (smooth, clipped and black regions are long runs of one value,
and a run of zeros followed by a few bits is a tiny length header), and when no second copy confirmed a candidate the
decoder still returned the first one it had seen. A picture rotated by 2 degrees (black wedges in the corners) was the
worst case, 22 of 24. Two rules fix it, and both are pinned here: a candidate must be printable text (the same
_printable_payload check the spread decoder uses), and it needs a bit-for-bit identical copy next to it - header and
payload - with no single-copy fallback. The numbers are in bench/results/LSB-JUNK-NOTES.md.

A third rule closes what those two left: a SHORT payload has to repeat more than twice. A visible grid of repeated text
laid over a black or clipped area gives rows like "31 zeros, 1, 00100010" at the grid's 40-pixel period - the header of a
one-byte payload and the character '"', twice in a row - so a picture that was never stamped read as '"' (a 24 MP
picture, and 1 of 72 darkened photos carrying only the visible grid). The reader now asks for enough identical
consecutive copies to cover LSB_MIN_RUN_BITS bits: two for an ID, so nothing changes there, four for "@me", six for one
character, but never more than a row of a genuine mark (or a small picture) can hold.
"""

import io

import numpy as np
import pytest
from PIL import Image, ImageFilter

import wmapp
import wmcore
from wmcore.invisible import LSB_MIN_RUN_BITS, _copies_needed, _find_payload


def _bits(text):
    return np.array(wmcore.text_to_bits(text), dtype=np.uint8)


def _smooth_picture(seed, w=640, h=480, sigma=6):
    """Low-frequency colour noise plus a trace of grain: smooth areas, the way a sky or a wall is."""
    rng = np.random.default_rng(seed)
    im = Image.fromarray(np.clip(128 + 40 * rng.normal(0, 1, (h, w, 3)), 0, 255).astype(np.uint8), "RGB")
    b = np.asarray(im.filter(ImageFilter.GaussianBlur(sigma)), dtype=np.float64)
    b = (b - b.min()) / (b.max() - b.min()) * 255 + rng.normal(0, 0.8, b.shape)
    return Image.fromarray(np.clip(b, 0, 255).astype(np.uint8), "RGB")


def _jpeg(im, q=90):
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=q)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def _red_lsb(im):
    return np.asarray(im.convert("RGB"), dtype=np.uint8)[..., 0].reshape(-1) & 1


def _stamp(im, text):
    return wmcore.embed_invisible(im.convert("RGBA"), text).convert("RGB")


# --- a picture that was never stamped ------------------------------------------------------------------------

@pytest.mark.parametrize("seed", range(8))
def test_a_never_stamped_picture_rotated_two_degrees_reads_nothing(seed):
    # The black wedges a rotation leaves are zero runs. The old reader found a payload in 20 of 20 such pictures.
    rotated = _smooth_picture(seed).rotate(2, resample=Image.BILINEAR)
    assert _find_payload(_red_lsb(rotated)) is None
    assert _find_payload(_red_lsb(_jpeg(rotated))) is None


@pytest.mark.parametrize("seed", range(4))
def test_the_public_api_does_not_say_found_for_it(tmp_path, seed):
    path = tmp_path / "rotated.png"
    _smooth_picture(seed).rotate(2, resample=Image.BILINEAR).save(path)
    for mode in ("lsb", "auto"):
        res = wmapp.extract(str(path), mode=mode, use_ledger=False)
        assert res.found is False and res.text is None and res.scheme is None, mode


def test_a_stamped_picture_whose_mark_a_rotation_destroyed_reads_nothing_rather_than_junk():
    stamped = _stamp(_smooth_picture(3), "@yourhandle")
    assert _find_payload(_red_lsb(stamped)) == "@yourhandle"
    assert _find_payload(_red_lsb(stamped.rotate(2, resample=Image.BILINEAR))) is None


@pytest.mark.parametrize("pattern", ["rows", "cols", "checker", "gradient", "dots"])
def test_periodic_never_stamped_patterns_read_nothing(pattern):
    h, w = 200, 320
    yy, xx = np.mgrid[0:h, 0:w]
    plane = {"rows": (yy % 2), "cols": (xx % 2), "checker": ((xx + yy) % 2), "gradient": (xx // 3) % 2,
             "dots": ((xx % 40 == 7) & (yy % 2 == 0)).astype(int)}[pattern]
    arr = np.zeros((h, w, 3), np.uint8)
    arr[..., 0] = 100 + plane
    assert _find_payload(_red_lsb(Image.fromarray(arr, "RGB"))) is None


# --- the two rules, on constructed bit streams ---------------------------------------------------------------

def test_a_control_character_payload_is_not_reported_even_when_it_repeats():
    # NUL and DEL are what zero runs and clipped regions decode to. Two identical copies satisfy the second rule, so
    # this is the printable check on its own.
    for text in ("\x00", "\x7f", "\x00\x00\x00", "a\x1bb"):
        copy = _bits(text)
        assert _find_payload(np.concatenate([np.zeros(50, np.uint8), copy, copy, copy, np.zeros(50, np.uint8)])) is None, text


def test_tab_newline_and_carriage_return_are_still_text():
    text = "line one\tcolumn\r\nline two"
    copy = _bits(text)
    assert _find_payload(np.concatenate([np.ones(7, np.uint8), copy, copy, copy])) == text


def test_a_lone_uncorroborated_copy_is_not_a_payload():
    # What the old reader returned for "found": a well-formed header and payload that nothing else repeats.
    lone = np.concatenate([np.zeros(300, np.uint8), _bits("a"), np.zeros(300, np.uint8)])
    assert _find_payload(lone) is None
    noisy = np.random.default_rng(0).integers(0, 2, 5000).astype(np.uint8)
    noisy[1000:1000 + len(_bits("@me"))] = _bits("@me")
    assert _find_payload(noisy) is None


def test_two_identical_copies_are_what_it_takes_for_an_id_sized_payload():
    copy = _bits("K7M2-QX9TA")                      # 112 bits: LSB_MIN_RUN_BITS / 112 = 2
    pad = np.random.default_rng(1).integers(0, 2, 200).astype(np.uint8)
    assert _find_payload(np.concatenate([pad, copy, copy, pad])) == "K7M2-QX9TA"
    assert _find_payload(np.concatenate([pad, copy, copy, pad]), row_width=6000) == "K7M2-QX9TA"


def test_the_number_of_copies_asked_for_follows_the_payload_length():
    big, wide = 10 ** 7, 6000
    assert LSB_MIN_RUN_BITS == 224
    assert _copies_needed(112, big, wide) == 2      # an ID: unchanged
    assert _copies_needed(192, big, wide) == 2      # longer payloads: the two the embed always required
    assert _copies_needed(56, big, wide) == 4       # "@me"
    assert _copies_needed(40, big, wide) == 6       # one character
    assert _copies_needed(40, big, 200) == 4        # a narrow crop: a genuine row of 200 bits holds >= 4 complete copies
    assert _copies_needed(40, big, 100) == 2        # ...and never less than the minimum
    assert _copies_needed(40, 120, None) == 2       # a tiny picture holds 3 copies at most; the embed only promises 2
    assert _copies_needed(40, 400, None) == 6       # no width known: the stream counts as one row


def test_two_copies_of_a_short_pattern_are_not_a_payload_on_a_wide_picture():
    # The structure seen on a real picture: zeros, then header-of-a-one-byte-payload + '"' twice (what a periodic visible
    # grid over a black area writes into the red channel's low bit), then zeros again.
    copy = _bits('"')
    zeros = np.zeros(100_000, np.uint8)
    for copies in (2, 3, 5):
        stream = np.concatenate([zeros, np.tile(copy, copies), zeros])
        assert _find_payload(stream, row_width=6000) is None, copies
    assert _find_payload(np.concatenate([zeros, np.tile(copy, 6), zeros]), row_width=6000) == '"'


def test_the_same_structure_in_a_picture_is_not_reported_by_the_public_reader(tmp_path):
    def picture(copies):
        arr = np.full((300, 800, 3), 90, np.uint8)
        arr[..., 0] = 0                                          # a flat black red channel, as in the 24 MP picture
        row = np.tile(_bits('"'), copies)
        arr[120, 1:1 + len(row), 0] = row                         # one row of the picture carries the copies
        path = tmp_path / f"p{copies}.png"
        Image.fromarray(arr, "RGB").save(path)
        return str(path)

    assert wmcore.invisible.extract_invisible(picture(2)) is None
    assert wmcore.invisible.extract_invisible(picture(5)) is None
    assert wmcore.invisible.extract_invisible(picture(6)) == '"'


@pytest.mark.parametrize("text, width", [("a", 140), ("a", 260), ("a", 700), ("@me", 140), ("@me", 260), ("@me", 700),
                                        ("K7M2-QX9TA", 260), ("K7M2-QX9TA", 356), ("K7M2-QX9TA", 700)])
def test_a_narrow_crop_of_a_real_mark_is_still_read_whatever_the_payload_length(tmp_path, text, width):
    # The count asked for shrinks with the row width (a row of an unmodified mark always holds that many complete
    # copies), so cropping to a narrow strip does not cost the short payloads their readability: measured with the
    # old and the new reader on widths 140-700 and 20 crop offsets each, they read exactly the same crops (an ID needs
    # about 3 periods = 260+ px in both).
    stamped = np.asarray(_stamp(_smooth_picture(9, w=1200, h=300), text), dtype=np.uint8)
    for left in (0, 7, 31):
        path = tmp_path / f"c{left}.png"
        Image.fromarray(stamped[:, left:left + width], "RGB").save(path)
        assert wmcore.invisible.extract_invisible(str(path)) == text, (text, width, left)


def test_a_neighbour_with_the_right_payload_but_a_broken_header_does_not_corroborate():
    # The old rule compared only the neighbour's payload - 8 matching bits for a one-character payload, which is
    # how single characters were still reported as "confirmed". The whole copy has to match.
    copy = _bits("a")
    broken = copy.copy()
    broken[3] ^= 1                      # one bit of the 32-bit length header
    pad = np.zeros(200, np.uint8)
    assert _find_payload(np.concatenate([pad, copy, broken, pad])) is None
    assert _find_payload(np.concatenate([pad, broken, copy, pad])) is None


# --- a real mark is still read -------------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["@", "@me", "@yourhandle", "K7M2-QX9TA", "Bản quyền © Kiobh 2026", "một\ttab\nvà dòng mới"])
def test_stamped_pictures_read_back_whole_and_through_the_crops_that_kept_two_copies(text):
    stamped = _stamp(_smooth_picture(5), text)
    arr = np.asarray(stamped, dtype=np.uint8)
    assert _find_payload(_red_lsb(stamped)) == text
    assert _find_payload(_red_lsb(Image.fromarray(arr[10:], "RGB"))) == text            # top rows cropped
    assert _find_payload(_red_lsb(Image.fromarray(arr[: arr.shape[0] // 5], "RGB"))) == text   # bottom 80% cropped
    painted = arr.copy()
    painted[:10] = 10                                                                    # top-left copy destroyed
    assert _find_payload(_red_lsb(Image.fromarray(painted, "RGB"))) == text


def test_a_crop_that_changes_the_width_still_reads_on_a_wide_picture():
    # Rows stay intact copies of the sequence, so two adjacent copies inside a row are enough.
    wide = _smooth_picture(6, w=1600, h=120)
    arr = np.asarray(_stamp(wide, "@yourhandle"), dtype=np.uint8)[:, 7:]
    assert _find_payload(_red_lsb(Image.fromarray(arr, "RGB"))) == "@yourhandle"


def test_fewer_than_two_copies_is_the_documented_limit_and_the_embed_refuses_it():
    # The reader needs two copies, so an image with fewer is not stamped at all (test_invisible.py: the embed raises
    # ValueError) instead of being stamped and unreadable. 2.3 copies is stamped and read.
    text = "@yourhandle"
    period = 32 + 8 * len(text.encode())
    for copies, stamped in ((1.4, False), (2.3, True)):
        rows = int(period * copies) // 16
        flat = np.random.default_rng(2).integers(0, 256, (rows, 16, 3), dtype=np.uint8)
        if stamped:
            assert _find_payload(_red_lsb(_stamp(Image.fromarray(flat, "RGB"), text))) == text, copies
        else:
            with pytest.raises(ValueError, match="too small"):
                _stamp(Image.fromarray(flat, "RGB"), text)
