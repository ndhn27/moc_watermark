"""--adaptive's face detector: the bundled YuNet model, the Haar fallback, and what happens with neither.

Background: OpenCV 5 removed cv2.CascadeClassifier, which --adaptive used to need, so with OpenCV 5 installed every
--adaptive run died with AttributeError. The detector is now YuNet (cv2.FaceDetectorYN, present in 4.x and 5.x) with a
model file that ships in cli/wmcore/models/; a detector that cannot be used degrades to the detail-only map and says
so (face_detector_note(), and a warning from wmapp.prepare()).

Most tests here do not depend on the OpenCV version: they remove what they need to see missing (monkeypatch.delattr of
cv2.CascadeClassifier, or patching the loaders) instead of waiting for an OpenCV 5 to be installed. The tests that
need the bundled model to actually run skip, with the reason, when this OpenCV cannot run it.

tests/data/face_256.jpg is NASA's astronaut portrait (public domain; skimage.data.astronaut), scaled to 256x256.
"""

import os
import types

import cv2
import numpy as np
import pytest
from PIL import Image

import wmapp
import wmcore
from wmcore import adaptive

FACE = os.path.join(os.path.dirname(__file__), "data", "face_256.jpg")


@pytest.fixture(autouse=True)
def fresh_detector_cache():
    adaptive._detector_cache.clear()
    yield
    adaptive._detector_cache.clear()


@pytest.fixture
def face_rgb():
    return np.asarray(Image.open(FACE).convert("RGB"))


@pytest.fixture
def yunet_runs():
    """The bundled model, loaded; skips when this OpenCV cannot run it."""
    detect, why = adaptive._load_yunet(adaptive.BUNDLED_YUNET, adaptive._BUNDLED_YUNET_SHA256)
    if detect is None:
        pytest.skip(f"the bundled YuNet model cannot run on OpenCV {cv2.__version__}: {why}")
    return detect


def _detail_only(rgb):
    """The sensitivity map with face detection switched off (a detector that never finds anything)."""
    adaptive._detector_cache[None] = (lambda gray, rgb_: (), None)
    try:
        return wmcore.compute_sensitivity_map(rgb)
    finally:
        adaptive._detector_cache.clear()


def _no_detector(monkeypatch):
    monkeypatch.setattr(adaptive, "_load_yunet", lambda *a, **k: (None, "yunet boom"))
    monkeypatch.setattr(adaptive, "_load_haar", lambda *a, **k: (None, "haar boom"))


def test_the_bundled_model_is_present_and_unmodified():
    assert os.path.isfile(adaptive.BUNDLED_YUNET)
    assert adaptive._file_sha256(adaptive.BUNDLED_YUNET) == adaptive._BUNDLED_YUNET_SHA256
    assert os.path.isfile(os.path.join(os.path.dirname(adaptive.BUNDLED_YUNET), "LICENSE-YuNet.txt"))   # MIT: keep the notice with it


def test_the_bundled_detector_finds_the_face_and_boosts_it(face_rgb, yunet_runs):
    assert wmcore.face_detector_note() is None
    h, w = face_rgb.shape[:2]
    small = cv2.resize(face_rgb, (w // 4, h // 4), interpolation=cv2.INTER_AREA)
    faces = yunet_runs(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), small)
    assert len(faces) == 1
    x, y, fw, fh = faces[0]
    assert 10 <= x + fw / 2 <= 54 and 5 <= y + fh / 2 <= 40            # a portrait: the face is in the upper middle

    with_faces = wmcore.compute_sensitivity_map(face_rgb)
    without = _detail_only(face_rgb)
    cx, cy = 4 * (x + fw // 2), 4 * (y + fh // 2)
    assert with_faces[cy, cx] > 0.95                                   # the face is fully flagged...
    assert with_faces[cy, cx] > without[cy, cx] + 0.2                  # ...which the detail signal alone does not do here


def test_a_picture_with_no_face_gets_the_detail_only_map(yunet_runs):
    flat = np.full((200, 300, 3), 128, np.uint8)
    assert np.array_equal(wmcore.compute_sensitivity_map(flat), _detail_only(flat))


def test_without_cv2_cascadeclassifier_the_default_detector_still_works(monkeypatch, face_rgb, yunet_runs):
    # What OpenCV 5 looks like to this code.
    monkeypatch.delattr(cv2, "CascadeClassifier", raising=False)
    assert wmcore.face_detector_note() is None
    assert wmcore.compute_sensitivity_map(face_rgb).max() > 0.95


def test_without_cv2_cascadeclassifier_a_custom_xml_degrades_with_a_note(monkeypatch, face_rgb):
    monkeypatch.delattr(cv2, "CascadeClassifier", raising=False)
    note = wmcore.face_detector_note("/some/cascade.xml")
    assert "/some/cascade.xml" in note and "CascadeClassifier" in note and "local-detail" in note
    out = wmcore.compute_sensitivity_map(face_rgb, face_cascade_path="/some/cascade.xml")
    assert np.array_equal(out, _detail_only(face_rgb))                  # no crash, and exactly the detail-only map


def test_no_detector_at_all_is_a_note_and_the_detail_only_map(monkeypatch, face_rgb):
    _no_detector(monkeypatch)
    note = wmcore.face_detector_note()
    assert "yunet boom" in note and "haar boom" in note and "local-detail" in note
    assert np.array_equal(wmcore.compute_sensitivity_map(face_rgb), _detail_only(face_rgb))


@pytest.mark.skipif(not hasattr(cv2, "CascadeClassifier"), reason="needs an OpenCV that still has the Haar cascade")
def test_when_yunet_cannot_be_used_the_haar_cascade_takes_over_with_a_note(monkeypatch, face_rgb):
    monkeypatch.setattr(adaptive, "_load_yunet", lambda *a, **k: (None, "yunet boom"))
    note = wmcore.face_detector_note()
    assert "yunet boom" in note and "Haar" in note
    # Haar needs a face of at least 20 px AFTER the 4x downscale: at 256 px this one is too small for it (YuNet finds it),
    # so look for the face in a 1024 px version of the same picture.
    big = cv2.resize(face_rgb, (1024, 1024), interpolation=cv2.INTER_CUBIC)
    assert wmcore.compute_sensitivity_map(big).max() > 0.95


def test_a_custom_onnx_path_is_loaded_as_a_yunet_model(face_rgb, yunet_runs):
    assert wmcore.face_detector_note(adaptive.BUNDLED_YUNET) is None
    assert wmcore.compute_sensitivity_map(face_rgb, face_cascade_path=adaptive.BUNDLED_YUNET).max() > 0.95
    note = wmcore.face_detector_note("/nowhere/model.onnx")
    assert "/nowhere/model.onnx" in note and "not found" in note


def test_a_model_that_fails_its_checksum_is_not_used(tmp_path):
    data = bytearray(open(adaptive.BUNDLED_YUNET, "rb").read())
    data[1000] ^= 0xFF
    bad = tmp_path / "bad.onnx"
    bad.write_bytes(bytes(data))
    detect, why = adaptive._load_yunet(str(bad), adaptive._BUNDLED_YUNET_SHA256)
    assert detect is None and "checksum" in why


def test_a_file_that_is_not_a_model_is_a_reason_and_not_a_crash(tmp_path):
    junk = tmp_path / "junk.onnx"
    junk.write_text("this is not an ONNX file")
    detect, why = adaptive._load_yunet(str(junk))
    assert detect is None and why
    assert "could not be used" in wmcore.face_detector_note(str(junk))


def test_the_tracker_runs_on_a_video_without_any_face_detector(monkeypatch, face_rgb):
    _no_detector(monkeypatch)
    tracker = wmcore.AdaptiveTracker(redetect_every_frames=2)
    shifted = np.roll(face_rgb, 6, axis=1)
    maps = [tracker.update(f) for f in (face_rgb, shifted, face_rgb, shifted)]
    assert all(m.shape == face_rgb.shape[:2] for m in maps)


def test_prepare_warns_once_per_run_when_adaptive_has_no_face_detector(monkeypatch):
    _no_detector(monkeypatch)
    p = wmapp.prepare(text="x", adaptive=True)
    warnings = [n for n in p.notes if n.code == "adaptive_face_detector"]
    assert len(warnings) == 1 and warnings[0].level == "warning"
    assert "--adaptive" in warnings[0].message and "local-detail" in warnings[0].message


def test_prepare_does_not_warn_without_adaptive_or_with_a_working_detector(monkeypatch, yunet_runs):
    _no_detector(monkeypatch)
    assert not [n for n in wmapp.prepare(text="x").notes if n.code == "adaptive_face_detector"]   # adaptive is off
    monkeypatch.undo()
    adaptive._detector_cache.clear()
    assert not [n for n in wmapp.prepare(text="x", adaptive=True).notes if n.code == "adaptive_face_detector"]


def test_adaptive_stamping_survives_an_opencv_without_the_cascade_classifier(monkeypatch, tmp_path):
    """The reported failure, end to end: --adaptive (with a custom Haar cascade, the one thing that cannot work
    without CascadeClassifier) stamps the picture and warns instead of raising AttributeError."""
    monkeypatch.delattr(cv2, "CascadeClassifier", raising=False)
    out = str(tmp_path / "o.png")
    result = wmapp.watermark(FACE, out, text="x", adaptive=True, face_cascade="/some/cascade.xml")
    assert os.path.isfile(out)
    assert [n.code for n in result.notes].count("adaptive_face_detector") == 1


# --- a detector that glitches ---------------------------------------------------------------------------------------
# OpenCV 4.14's network sometimes returns a row of garbage (inf / 1e+20) in a fresh process while the CPU is busy (a race
# inside its thread pool: 6 of 1200 short stress runs, none with one thread). That used to crash the --adaptive run with
# OverflowError out of int(round(inf)); these tests feed the detector such rows without needing the race.

def _full_row(row, score=0.9):
    """A script entry as the network's 15 columns: a bare box gets the landmarks and score of a real detection (all five
    landmarks in the middle of the box, a score above the 0.7 threshold); a full row is used as it is."""
    if len(row) >= 15:
        return list(row)
    x, y, w, h = row[:4]
    return list(row) + [x + w / 2, y + h / 2] * 5 + [score]


class _FakeNet:
    """Stands in for cv2.FaceDetectorYN: the first call is _load_yunet's check on a blank image, then `script` is replayed
    (one entry per call; the last one repeats)."""

    def __init__(self, script):
        self.script, self.calls = list(script), 0

    def setInputSize(self, size):
        pass

    def detect(self, image):
        self.calls += 1
        if self.calls == 1:
            return 1, None
        rows = self.script[min(self.calls - 2, len(self.script) - 1)]
        return 1, None if rows is None else np.array([_full_row(r) for r in rows], np.float32)


def _fake_detector(monkeypatch, script):
    net = _FakeNet(script)
    monkeypatch.setattr(cv2, "FaceDetectorYN", types.SimpleNamespace(create=lambda *a, **k: net), raising=False)
    detect, why = adaptive._load_yunet(adaptive.BUNDLED_YUNET)
    assert detect is not None, why
    return detect, net


GOOD = [30.0, 20.0, 40.0, 50.0]
GARBAGE = [float("-inf"), -6.19e20, float("inf"), 0.0]


@pytest.mark.parametrize("box", [
    GARBAGE, [float("nan"), 5, 20, 20], [5, 5, float("inf"), 20], [5, 5, 0, 20], [5, 5, 20, -3],          # not numbers / no area
    [-6.19e20, 5, 1e21, 20], [5, 5, 500, 20], [5, 5, 20, 500],                                              # far bigger than the 100x80 picture
    [-80, 5, 20, 20], [5, -60, 20, 20], [150, 5, 20, 20], [5, 90, 20, 20],                                  # entirely outside it
])
def test_boxes_that_cannot_be_faces_are_not_kept(monkeypatch, box):
    detect, net = _fake_detector(monkeypatch, [[box]])
    assert detect(None, np.zeros((80, 100, 3), np.uint8)) == []
    assert net.calls == 1 + adaptive._YUNET_ATTEMPTS                    # asked again, then gave up on it


@pytest.mark.parametrize("box", [[30, 20, 40, 50], [-5, -4, 30, 30], [80, 60, 40, 40], [0.4, 0.4, 99.6, 79.6]])
def test_boxes_that_are_faces_even_if_they_stick_out_of_the_picture_are_kept(monkeypatch, box):
    detect, net = _fake_detector(monkeypatch, [[box]])
    assert detect(None, np.zeros((80, 100, 3), np.uint8)) == [tuple(int(round(v)) for v in box)]
    assert net.calls == 2                                               # (no second run: nothing to doubt)


REAL_ROW = [30.0, 20.0, 40.0, 50.0, 40.0, 35.0, 60.0, 35.0, 50.0, 45.0, 42.0, 60.0, 58.0, 60.0, 0.9]   # box, 5 landmarks, score
PICTURE = np.zeros((80, 100, 3), np.uint8)


def _changed(**columns):
    row = list(REAL_ROW)
    for name, value in columns.items():
        row[int(name[1:])] = value                                       # c14=... is column 14
    return row


@pytest.mark.parametrize("columns", [
    dict(c14=float("nan")), dict(c14=float("inf")), dict(c14=0.0), dict(c14=0.5), dict(c14=1.5), dict(c14=-1.0),      # the score
    dict(c4=float("nan")), dict(c5=float("inf")), dict(c6=1e20), dict(c13=-1e20),                                      # a landmark that is not a number / absurd
    dict(c8=200.0), dict(c7=100.0), dict(c4=10.0),                                                                     # a landmark far from its box
])
def test_a_row_with_a_good_box_but_a_score_or_landmark_the_network_cannot_give_is_not_kept(monkeypatch, columns):
    detect, net = _fake_detector(monkeypatch, [[_changed(**columns)]])
    assert detect(None, PICTURE) == []
    assert net.calls == 1 + adaptive._YUNET_ATTEMPTS


@pytest.mark.parametrize("columns", [
    dict(c14=1.0), dict(c14=0.7), dict(c14=0.95),                          # (0.7 reaches the check as float32 0.699999988)
    dict(c4=30.0 - 0.2 * 40), dict(c7=20.0 + 50 + 0.2 * 50),               # landmarks a little outside the box: not a glitch
])
def test_rows_a_real_network_could_give_are_kept(monkeypatch, columns):
    detect, net = _fake_detector(monkeypatch, [[_changed(**columns)]])
    assert detect(None, PICTURE) == [(30, 20, 40, 50)]
    assert net.calls == 2


@pytest.mark.parametrize("columns", [4, 10])
def test_a_row_that_is_not_the_full_fifteen_columns_is_judged_by_its_box_alone(columns):
    good, ok = adaptive._sane_boxes(np.array([REAL_ROW[:columns]], np.float32), 100, 80)
    assert (good, ok) == ([(30, 20, 40, 50)], True)
    assert adaptive._sane_boxes(np.array([[float("inf")] * columns], np.float32), 100, 80) == ([], False)


def test_a_signalling_nan_in_a_row_is_not_a_warning_either():
    import warnings
    row = np.array([0x7F800001] * 15, np.uint32).view(np.float32)[None, :]     # a signalling nan: the cast to float64 raises the flag
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert adaptive._sane_boxes(row, 100, 80) == ([], False)
        assert adaptive._sane_boxes(np.full((1, 15), 1e308), 100, 80) == ([], False)       # (finite, but 1e308 * 0.25 + 1e308 ...)


def test_garbage_rows_get_through_far_less_often_with_the_score_and_landmarks_checked():
    """Corrupt rows at random (a fixed seed) and count the ones judged sane. The same corrupted rows judged by their first four
    columns alone (what the check was before) are the comparison. Measured when this was written: random bit patterns in
    all 15 columns 0 of 200000 against 1.07%; a real row with a uniformly random box 4.3% against 24.9% (one real row here,
    so the figure differs a little from the 43 labelled detections it was measured on)."""
    rng = np.random.default_rng(7)
    n, width, height = 200_000, 160, 120

    def bits(shape):
        return rng.integers(0, 2 ** 32, size=shape, dtype=np.uint32).view(np.float32)

    def kept(rows, columns=15):
        return len(adaptive._sane_boxes(rows[:, :columns], width, height)[0])

    random_rows = bits((n, 15))
    assert kept(random_rows) <= n * 0.0001                                   # 0.01%
    assert kept(random_rows, 4) > n * 0.005                                  # (the comparison is meaningful: the box alone lets ~1% through)

    plausible = np.tile(np.array(REAL_ROW, np.float32), (n, 1))              # a real row, its box replaced by plausible numbers
    plausible[:, 0] = rng.uniform(-width, 2 * width, n)
    plausible[:, 1] = rng.uniform(-height, 2 * height, n)
    plausible[:, 2] = rng.uniform(0, width, n)
    plausible[:, 3] = rng.uniform(0, height, n)
    with_tail, box_only = kept(plausible), kept(plausible, 4)
    assert with_tail < 0.5 * box_only
    assert with_tail < 0.10 * n


def test_the_real_networks_rows_are_never_called_insane(face_rgb, yunet_runs):
    """No false alarms: every row the real network gives for the test portrait, at several scales, passes."""
    seen = 0
    for scale in (0.5, 1, 2):
        img = cv2.resize(cv2.cvtColor(face_rgb, cv2.COLOR_RGB2BGR), None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        for down in (1, 2, 4):
            h, w = img.shape[:2]
            small = cv2.resize(img, (max(1, w // down), max(1, h // down)), interpolation=cv2.INTER_AREA) if down > 1 else img
            net = cv2.FaceDetectorYN.create(adaptive.BUNDLED_YUNET, "", (small.shape[1], small.shape[0]),
                                            adaptive._YUNET_SCORE, adaptive._YUNET_NMS, adaptive._YUNET_TOP_K)
            _, rows = net.detect(small)
            if rows is None:
                continue
            boxes, all_sane = adaptive._sane_boxes(rows, small.shape[1], small.shape[0])
            assert all_sane and len(boxes) == len(rows), (scale, down, rows)
            seen += len(rows)
    assert seen >= 3                                                         # (it did find the face at some of the scales)


def test_a_glitched_run_is_repeated_and_the_second_answer_is_used(monkeypatch):
    detect, net = _fake_detector(monkeypatch, [[GARBAGE, GOOD], [GOOD]])
    assert detect(None, np.zeros((80, 100, 3), np.uint8)) == [(30, 20, 40, 50)]
    assert net.calls == 3


def test_when_every_run_glitches_the_sane_boxes_survive_and_nothing_crashes(monkeypatch):
    detect, _ = _fake_detector(monkeypatch, [[GARBAGE, GOOD, [float("nan")] * 4]])
    assert detect(None, np.zeros((80, 100, 3), np.uint8)) == [(30, 20, 40, 50)]


def test_no_faces_found_is_no_faces_and_no_second_run(monkeypatch):
    detect, net = _fake_detector(monkeypatch, [None])
    assert detect(None, np.zeros((80, 100, 3), np.uint8)) == ()
    assert net.calls == 2


def test_a_glitching_detector_gives_the_detail_only_map_not_a_crash(monkeypatch, face_rgb):
    detect, _ = _fake_detector(monkeypatch, [[GARBAGE]])
    adaptive._detector_cache[None] = (detect, None)
    with_glitch = wmcore.compute_sensitivity_map(face_rgb)
    assert np.array_equal(with_glitch, _detail_only(face_rgb))
