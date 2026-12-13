"""The input's ICC colour profile travels to the output. A Display P3 photo saved without it is shown as sRGB: the
pixel values are untouched but read in the wrong space, so every saturated colour comes out muted.

Before this, JPEG and WebP outputs always lost the profile (Pillow's writers only take it as an argument) and PNG / TIFF
lost it whenever a hidden mark was written (the picture then went through Image.fromarray, which carries no info).
"""

import io
import struct

import numpy as np
import pytest
from PIL import Image, ImageCms

import wmapp
import wmcore


def _s15(x):
    return struct.pack(">i", int(round(x * 65536)))


def _xyz(x, y, z):
    return b"XYZ " + b"\0" * 4 + _s15(x) + _s15(y) + _s15(z)


def display_p3():
    """A minimal ICC v2 matrix/TRC profile for Display P3 (D65 primaries adapted to D50, sRGB transfer curve)."""
    eotf = lambda v: np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    curv = b"curv" + b"\0" * 4 + struct.pack(">I", 1024) + np.round(eotf(np.linspace(0, 1, 1024)) * 65535).astype(">u2").tobytes()
    name = b"Display P3 (test)\0"
    desc = b"desc" + b"\0" * 4 + struct.pack(">I", len(name)) + name + b"\0" * 4 + struct.pack(">I", 0) + b"\0" * 70
    tags = [(b"desc", desc), (b"cprt", b"text" + b"\0" * 4 + b"public domain test profile\0"),
            (b"wtpt", _xyz(0.9642, 1.0, 0.8249)), (b"rXYZ", _xyz(0.5151, 0.2412, -0.0011)),
            (b"gXYZ", _xyz(0.2920, 0.6922, 0.0419)), (b"bXYZ", _xyz(0.1571, 0.0666, 0.7841)),
            (b"rTRC", curv), (b"gTRC", curv), (b"bTRC", curv)]
    table, body, off = b"", b"", 128 + 4 + 12 * len(tags)
    for sig, data in tags:
        table += sig + struct.pack(">II", off + len(body), len(data))
        body += data + b"\0" * ((-len(data)) % 4)
    header = (struct.pack(">I", 128 + 4 + len(table) + len(body)) + b"\0" * 4 + struct.pack(">I", 0x02400000)
              + b"mntr" + b"RGB " + b"XYZ " + struct.pack(">6H", 2026, 11, 13, 0, 0, 0) + b"acsp"
              + b"\0" * 28 + _s15(0.9642) + _s15(1.0) + _s15(0.8249)).ljust(128, b"\0")
    return header + struct.pack(">I", len(tags)) + table + body


P3 = display_p3()


def _photo(path, profile=P3, mode="RGB", size=(320, 240)):
    rng = np.random.default_rng(5)
    yy, xx = np.mgrid[0:size[1], 0:size[0]].astype(np.float32)
    arr = np.stack([xx / size[0] * 255, yy / size[1] * 255, (1 - xx / size[0]) * 200 + 30], -1) + rng.normal(0, 3, (size[1], size[0], 3))
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB").convert(mode)
    img.save(path, **({"icc_profile": profile} if profile else {}))
    return str(path)


def _profile_of(path):
    with Image.open(path) as img:
        return img.info.get("icc_profile")


def test_the_test_profile_is_a_real_one():
    prof = ImageCms.ImageCmsProfile(io.BytesIO(P3))
    assert ImageCms.getProfileDescription(prof).strip() == "Display P3 (test)"
    assert wmcore.icc_color_space(P3) == "RGB"


@pytest.mark.parametrize("ext", [".png", ".jpg", ".webp", ".tif"])
@pytest.mark.parametrize("kw", [
    {}, dict(invisible=True, invisible_mode="lsb"), dict(invisible=True, invisible_mode="spread", ss_seed=7),
    dict(stamp_id=True),
], ids=["plain", "lsb", "spread", "id"])
def test_the_output_carries_the_inputs_profile_unchanged(tmp_path, ext, kw):
    src, out = _photo(tmp_path / f"in{ext}"), str(tmp_path / f"out{ext}")
    wmapp.watermark(src, out, text="x", ledger=str(tmp_path / "l.sqlite3"), **kw)
    assert _profile_of(out) == P3


def test_the_pixels_are_not_converted_only_labelled(tmp_path):
    """Away from the visible grid the output pixels are the input's, so with the profile kept a colour-managed viewer
    shows the same colours; with it dropped, the P3 values are read as sRGB."""
    src, out = _photo(tmp_path / "in.png"), str(tmp_path / "out.png")
    wmapp.watermark(src, out, text="x")
    a, b = np.asarray(Image.open(src).convert("RGB"), np.int16), np.asarray(Image.open(out).convert("RGB"), np.int16)
    assert np.median(np.abs(a - b)) <= 1


@pytest.mark.parametrize("space", [b"GRAY", b"CMYK"])
def test_a_profile_for_another_colour_space_is_left_out_with_a_note(tmp_path, space):
    wrong = P3[:16] + space + P3[20:]                       # same bytes, header claims it is not an RGB profile
    src, out = _photo(tmp_path / "in.png", profile=wrong), str(tmp_path / "out.jpg")
    result = wmapp.watermark(src, out, text="x")
    assert _profile_of(out) is None
    (note,) = [n for n in result.notes if n.code == "icc_dropped"]
    assert space.decode().strip() in note.message and note.level == "info"


def test_no_profile_in_means_no_profile_and_no_note_out(tmp_path):
    src, out = _photo(tmp_path / "in.jpg", profile=None), str(tmp_path / "out.jpg")
    result = wmapp.watermark(src, out, text="x")
    assert _profile_of(out) is None and not [n for n in result.notes if n.code == "icc_dropped"]


def test_save_with_metadata_takes_the_profile_as_an_argument_and_falls_back_to_the_image_info(tmp_path):
    img = Image.new("RGB", (32, 32), (200, 30, 30))
    wmcore.save_with_metadata(img, str(tmp_path / "a.jpg"), icc_profile=P3)
    assert _profile_of(str(tmp_path / "a.jpg")) == P3
    img.info["icc_profile"] = P3                            # an image that still carries it, e.g. straight from open()
    wmcore.save_with_metadata(img, str(tmp_path / "b.webp"))
    assert _profile_of(str(tmp_path / "b.webp")) == P3
    wmcore.save_with_metadata(img, str(tmp_path / "c.bmp"))  # BMP cannot hold one: no error, no profile
    assert _profile_of(str(tmp_path / "c.bmp")) is None
