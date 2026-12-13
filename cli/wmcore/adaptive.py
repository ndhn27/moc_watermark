"""Content-adaptive placement: detect regions where a clean watermark-removal
inpaint is most likely to leave visible artifacts (faces, high-detail main
subjects) so visible.create_watermark_layer() can go denser/darker exactly
there.

For video, a single detection pass on frame 0 (the only option before
AdaptiveTracker below existed) goes stale the moment the subject or the
camera moves - see video.py's module docstring for the "detect once, reuse
forever" limitation this was built to replace.
"""

import hashlib
import os

import cv2
import numpy as np

# ---------------------------------------------------------------------------
# Face detection. The detector is YuNet (cv2.FaceDetectorYN, a small CNN) with the model file that ships in
# wmcore/models/: OpenCV 5 removed the Haar cv2.CascadeClassifier this module used to depend on, while
# FaceDetectorYN exists in 4.x and 5.x alike. Resolution order, per --face-cascade:
#   - a path ending in .onnx   -> that file, as a YuNet-format model
#   - any other path           -> that file, as a Haar cascade XML (needs an OpenCV that still has CascadeClassifier)
#   - nothing given            -> the bundled YuNet model; if it cannot be used, the Haar cascade that ships with
#                                 OpenCV 4.x; if neither can, NO face detector.
# Having no detector is never an error: the sensitivity map is then the local-detail signal alone. It is not silent
# either: face_detector_note() returns the reason, and wmapp.prepare() turns it into a warning once per run.
# ---------------------------------------------------------------------------

_MODELS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "models")
BUNDLED_YUNET = os.path.join(_MODELS_DIR, "face_detection_yunet_2026may.onnx")
_BUNDLED_YUNET_SHA256 = "ebafce4e3c118d6554634be5c27ab333b4c047a9a8c3faf1d7cf93101c22f0f0"
_YUNET_SCORE, _YUNET_NMS, _YUNET_TOP_K = 0.7, 0.3, 100
_YUNET_ROW = 15                                                  # a YuNet row: x, y, w, h, 5 x (landmark x, y), score
_YUNET_LANDMARK_SLACK = 0.25                                     # a landmark may lie this fraction of the box size outside the box
# (real rows: 0.000 for upright, tilted and covered faces, up to 0.225 for a face cut by the picture's edge - see _sane_boxes)
# net.detect() is run again (at most this many runs in all) when a box it returns cannot be a face box: see _sane_boxes.
_YUNET_ATTEMPTS = 3

_NO_DETECTOR_TAIL = "using the local-detail signal only, so faces get no extra boost"
_detector_cache = {}


def _file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _sane_boxes(faces, width, height):
    """-> (boxes, all_sane). `faces` is what FaceDetectorYN.detect() returned: one row per face, x, y, w, h, five landmarks
    (x, y pairs) and the score. A row is sane when its box is made of finite numbers, has an area, is not much bigger than
    the picture and touches it - and, when the row is the full 15 columns, when its score is one the network can report (at
    least the threshold it was built with, at most 1) and its five landmarks are no further outside the box than
    _YUNET_LANDMARK_SLACK of its size. (454 real detections of the labelled faces, at several scales, in OpenCV 4.9, 4.14
    and 5.1: scores 0.72-0.95, every landmark inside its box. Then 10824 real rows from 44 pictures in tilted, covered, degraded and
    edge-cut variants, OpenCV 4.14.0.94 and 5.0.0.93 alike: a landmark outside its box by 0.02 at most for everything but a face cut
    by the picture's edge, by 0.225 at most for those, none by more than 0.25; 0.1 would reject 0.6% of them and 6% of the faces
    cut 40% at the left edge - bench/experiments/yunet_check_calibration.py, bench/results/ADAPTIVE-DETECTOR-NOTES.md.)
    Why this is checked at all: OpenCV 4.14's network now and then returned a row of garbage (inf, 1e+20) in a fresh process
    while the CPU was busy - 6 of 1200 short runs in a stress test, none of 1200 with cv2.setNumThreads(1), so it looks like
    a race inside the DNN module's thread pool (it did not reproduce on a later machine: 0 of 4520). Unchecked, such a row
    crashed int(round(inf)), and a finite one would have flagged the whole picture as one face. The box alone is a weak test
    - random bit patterns in all 15 columns passed it 1.07% of the time, a real row with plausible numbers in its box columns
    25% - and with the score and landmarks 0.00% and 4.3% (tests/test_face_detector.py measures it, with the seed it uses)."""
    if len(faces) == 0:
        return [], True
    with np.errstate(invalid="ignore"):                         # (a signalling nan makes the cast itself raise the flag)
        rows = np.asarray(faces, dtype=np.float64)
    rows = rows.reshape(len(faces), -1)
    x, y, w, h = rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3]
    with np.errstate(invalid="ignore", over="ignore"):          # comparisons with nan are False, which is what we want
        sane = (np.isfinite(rows[:, :4]).all(axis=1) & (w > 0) & (h > 0) & (w <= 2 * width) & (h <= 2 * height)
                & (x + w > 0) & (y + h > 0) & (x < width) & (y < height))
        if rows.shape[1] >= _YUNET_ROW:
            lx, ly, score = rows[:, 4:14:2], rows[:, 5:14:2], rows[:, 14]
            sx, sy = _YUNET_LANDMARK_SLACK * w, _YUNET_LANDMARK_SLACK * h
            sane &= ((lx >= (x - sx)[:, None]) & (lx <= (x + w + sx)[:, None])
                     & (ly >= (y - sy)[:, None]) & (ly <= (y + h + sy)[:, None])).all(axis=1)
            sane &= (score >= _YUNET_SCORE - 1e-4) & (score <= 1 + 1e-4)      # (the net compares in float32: leave room)
    return [tuple(int(round(v)) for v in row) for row in rows[sane][:, :4]], bool(sane.all())


def _load_yunet(model_path, expected_sha256=None):
    """-> (detect, None) or (None, reason). detect(gray, rgb) -> list of (x, y, w, h) in the pixels of the
    image it is given. The detector is built once and checked on a blank image, so a model that loads but
    cannot run (an OpenCV that cannot read it) is reported here and not in the middle of a batch."""
    if not hasattr(cv2, "FaceDetectorYN"):
        return None, "this OpenCV has no cv2.FaceDetectorYN"
    if not os.path.isfile(model_path):
        return None, f"model file not found: {model_path}"
    try:
        if expected_sha256 and _file_sha256(model_path) != expected_sha256:
            return None, f"{model_path} does not match its expected checksum"
        # OpenCV 5 prints a harmless "Targets are not supported by the new graph engine" line when the
        # network is built; keep it from showing up as if it were a problem with the run.
        logging = getattr(getattr(cv2, "utils", None), "logging", None)
        old_level = logging.getLogLevel() if logging is not None else None
        try:
            if logging is not None:
                logging.setLogLevel(logging.LOG_LEVEL_ERROR)
            net = cv2.FaceDetectorYN.create(model_path, "", (64, 64), _YUNET_SCORE, _YUNET_NMS, _YUNET_TOP_K)
        finally:
            if logging is not None:
                logging.setLogLevel(old_level)
        net.setInputSize((64, 64))
        net.detect(np.zeros((64, 64, 3), np.uint8))
    except (cv2.error, OSError, ValueError, RuntimeError) as e:
        return None, f"{type(e).__name__}: {str(e).strip()[:100]}"

    def detect(gray, rgb):
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR) if rgb is not None else cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
        height, width = bgr.shape[:2]
        net.setInputSize((width, height))
        boxes = []
        for _attempt in range(_YUNET_ATTEMPTS):
            _, faces = net.detect(bgr)
            if faces is None:
                return ()
            boxes, all_sane = _sane_boxes(faces, width, height)
            if all_sane:
                break                                            # (a bad run is a glitch, not a property of the picture: run it again)
        return boxes                                             # after the last run: the sane boxes only

    return detect, None


def _load_haar(cascade_path=None):
    """-> (detect, None) or (None, reason), for a Haar cascade XML (the one OpenCV ships with when no path is given)."""
    if not hasattr(cv2, "CascadeClassifier"):
        return None, "this OpenCV has no cv2.CascadeClassifier, which OpenCV 5 removed"
    try:
        path = cascade_path or os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
        clf = cv2.CascadeClassifier(path)
    except (cv2.error, AttributeError, OSError) as e:
        return None, f"{type(e).__name__}: {str(e).strip()[:100]}"
    if clf.empty():
        return None, f"could not load a cascade from {path}"
    return (lambda gray, rgb: clf.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(20, 20))), None


def _resolve_face_detector(face_cascade_path=None):
    """-> (detect or None, note or None); cached per path. `note` says why the detector is not the intended one."""
    key = face_cascade_path or None
    if key not in _detector_cache:
        _detector_cache[key] = _resolve_uncached(key)
    return _detector_cache[key]


def _resolve_uncached(path):
    if path:
        if path.lower().endswith(".onnx"):
            detect, why = _load_yunet(path)
        else:
            detect, why = _load_haar(path)
        if detect is not None:
            return detect, None
        return None, f"--face-cascade {path} could not be used: {why}; {_NO_DETECTOR_TAIL}"
    detect, why_yunet = _load_yunet(BUNDLED_YUNET, _BUNDLED_YUNET_SHA256)
    if detect is not None:
        return detect, None
    detect, why_haar = _load_haar()
    if detect is not None:
        return detect, f"the bundled YuNet face detector could not be used ({why_yunet}); using OpenCV's Haar cascade instead"
    return None, (f"no face detector is available (YuNet: {why_yunet}; Haar: {why_haar}); {_NO_DETECTOR_TAIL}")


def face_detector_note(face_cascade_path=None):
    """None when faces will be detected the intended way (the bundled YuNet model, or the model given with
    --face-cascade); otherwise one sentence saying what happens instead. Python callers of compute_sensitivity_map()
    and AdaptiveTracker, which degrade to the detail-only map without a word, can use it to tell their user."""
    return _resolve_face_detector(face_cascade_path)[1]


def _sensitivity_from_small_gray(gray, face_cascade_path, detail_weight, face_pad, small_rgb=None):
    """The actual detection work, on an already-downscaled grayscale image
    (and, optionally, the same downscaled picture in colour: YuNet reads colour).
    Returns the combined, blurred map at `gray`'s own (small) resolution -
    NOT yet resized up to the source image size. Split out of
    compute_sensitivity_map() so AdaptiveTracker (below) can reuse it without
    paying for a second downscale of the full-resolution frame every time it
    re-detects.
    """
    small_h, small_w = gray.shape[:2]

    # --- signal 1: faces --------------------------------------------------
    face_mask = np.zeros((small_h, small_w), dtype=np.float32)
    detect, _note = _resolve_face_detector(face_cascade_path)
    faces = ()
    if detect is not None:
        try:
            faces = detect(gray, small_rgb)
        except (cv2.error, ValueError):
            faces = ()  # this one image could not be searched: detail-only for it
    for (fx, fy, fw, fh) in faces:
        pad_x, pad_y = int(fw * face_pad), int(fh * face_pad)
        x0, y0 = max(0, fx - pad_x), max(0, fy - pad_y)
        x1, y1 = min(small_w, fx + fw + pad_x), min(small_h, fy + fh + pad_y)
        face_mask[y0:y1, x0:x1] = 1.0

    # --- signal 2: local detail energy -------------------------------------
    lap = cv2.Laplacian(gray, cv2.CV_32F, ksize=3)
    detail = cv2.blur(np.abs(lap), (9, 9))
    # Robust-normalize against the 95th percentile so a handful of very sharp
    # pixels (a hard edge, jpeg blocking) doesn't wash out the whole scale.
    ceiling = np.percentile(detail, 95) or 1.0
    detail_norm = np.clip(detail / ceiling, 0, 1)

    combined = np.clip(np.maximum(face_mask, detail_norm * detail_weight), 0, 1)

    blur_ksize = max(3, (min(small_w, small_h) // 20) | 1)  # odd kernel size
    return cv2.GaussianBlur(combined, (blur_ksize, blur_ksize), 0)


def compute_sensitivity_map(rgb_uint8, face_cascade_path=None, detail_weight=0.5, downscale=4, face_pad=0.4):
    """Build an (height, width) float32 map in 0..1 marking where removal is
    hardest to hide invisibly: faces, and more generally any high-detail
    "main subject" area (as opposed to flat sky/wall/background-blur, which
    an inpainting model can regenerate almost invisibly).

    Two fast signals combined with max() so either alone is enough to flag
    a region: face detection (specific and strong wherever it fires) and
    local Laplacian detail energy (a general texture proxy that also catches
    patterned clothing, foreground objects, on-image text). Both run on a
    downscaled copy for speed (see _sensitivity_from_small_gray), then the
    combined map is resized back up so the boost fades in smoothly instead
    of showing a hard rectangular seam.
    """
    h, w = rgb_uint8.shape[:2]
    small_w, small_h = max(1, w // downscale), max(1, h // downscale)
    small = cv2.resize(rgb_uint8, (small_w, small_h), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)
    combined = _sensitivity_from_small_gray(gray, face_cascade_path, detail_weight, face_pad, small_rgb=small)
    full = cv2.resize(combined, (w, h), interpolation=cv2.INTER_LINEAR)
    return np.clip(full, 0, 1).astype(np.float32)


# ---------------------------------------------------------------------------
# Temporal tracking (video): carry a detected sensitivity map forward across
# frames instead of freezing it at whatever frame it was first computed on.
# ---------------------------------------------------------------------------

def _dense_flow(prev_gray_small, curr_gray_small):
    """Farneback dense optical flow between two same-shape grayscale images.
    Deliberately the plain algorithm built into opencv-python-headless (no
    opencv-contrib) - this project's one cv2 dependency (see requirements.txt)
    stays the base package, and a fancier tracker (CSRT/KCF/MOSSE) would pull
    in opencv-contrib-python just for this.
    """
    return cv2.calcOpticalFlowFarneback(
        prev_gray_small, curr_gray_small, None,
        pyr_scale=0.5, levels=3, winsize=15, iterations=3,
        poly_n=5, poly_sigma=1.2, flags=0,
    )


def _warp_with_flow(prev_map_small, flow):
    """Advance `prev_map_small` (indexed in the PREVIOUS frame's pixel grid)
    to an estimate indexed in the CURRENT frame's grid, using dense flow
    from _dense_flow(prev, curr) - i.e. flow[y, x] is how far the prev
    pixel at (x, y) moved to land in curr (cv2's own convention: prev(x, y)
    corresponds to curr(x + flow_x(x, y), y + flow_y(x, y))).

    cv2.remap does backward sampling - dst(x, y) = src(mapx(x, y), mapy(x,
    y)) - so producing the current-frame estimate means, for each output
    position, looking up where in prev that content came FROM, not where
    it's going. Under the (reasonable, for a pan or slow motion) assumption
    that flow varies slowly enough for its value at a destination pixel to
    stand in for its value at that pixel's true source, the source is
    approximately `output_position - flow(output_position)` - subtraction,
    not addition. Getting this backwards would sample twice as far as
    intended in the direction of motion instead of undoing it.

    Pixels flowing in from outside the frame (newly revealed background on
    a pan) fall back to BORDER_REPLICATE - an edge guess, not a hole."""
    small_h, small_w = prev_map_small.shape[:2]
    grid_x, grid_y = np.meshgrid(np.arange(small_w, dtype=np.float32), np.arange(small_h, dtype=np.float32))
    remap_x = grid_x - flow[..., 0]
    remap_y = grid_y - flow[..., 1]
    return cv2.remap(
        prev_map_small, remap_x, remap_y,
        interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE,
    )


class AdaptiveTracker:
    """Keeps a sensitivity map (see compute_sensitivity_map) current across
    an entire video instead of computing it once from the first frame and
    reusing that snapshot for every later frame regardless of what moves.

    Call update(frame_bgr) once per decoded frame, in order; it returns the
    current best (height, width) float32 map for that frame. Internally,
    each call does one of two things:

      - MOST frames: warp the last known map forward with dense optical flow
        between the previous and current (downscaled) grayscale frame. This
        is cheap enough to run every single frame in the main decode process
        (a handful of milliseconds on a small image) and is what lets the
        boosted region follow a moving subject or a panning/zooming camera
        instead of staying frozen wherever it was first detected.
      - Periodically (every `redetect_every_frames` frames), or whenever a
        scene cut is flagged, or on the very first call: re-run the actual
        face/detail detection (compute_sensitivity_map's math) and merge it
        with the flow-warped estimate via max() - the same "either signal is
        enough" combination compute_sensitivity_map already uses for its own
        two signals. This corrects the drift optical flow accumulates over
        time and picks up new subjects entering frame; flow alone would
        never notice a second face that walks in from off-camera.

    A scene cut (see `last_cut` and cut_threshold) skips the flow-warp
    entirely and detects fresh instead: flow computed across a hard content
    change describes noise, not motion, and warping the old map through it
    would drag stale detections into the new shot.

    This class only tracks a *sensitivity map* over time; it is deliberately
    unaware of the mark's own jitter-refresh segments (video.py's
    `frames_per_segment`) - those are a separate, coarser cadence for a
    different purpose (breaking up averaging-attack windows), driven by
    time, not content. video.py reads whatever `update()` last returned at
    each segment boundary to build that segment's mark/ink arrays; anything
    "temporal" video.py itself supports (like a scene cut also forcing an
    early segment boundary) is video.py's decision, not this class's.
    """

    def __init__(
        self,
        face_cascade_path=None,
        detail_weight=0.5,
        downscale=4,
        face_pad=0.4,
        redetect_every_frames=30,
        cut_threshold=0.12,
    ):
        self.face_cascade_path = face_cascade_path
        self.detail_weight = detail_weight
        self.downscale = max(1, int(downscale))
        self.face_pad = face_pad
        self.redetect_every_frames = max(1, int(redetect_every_frames))
        self.cut_threshold = cut_threshold

        self._map_small = None   # last known combined map, at small resolution
        self._gray_small = None  # last frame's small grayscale (flow + cut detection)
        self._frames_since_detect = 0
        self.last_cut = False    # exposed so callers can react too (e.g. force a segment boundary)

    def update(self, rgb_uint8):
        h, w = rgb_uint8.shape[:2]
        small_w, small_h = max(1, w // self.downscale), max(1, h // self.downscale)
        small = cv2.resize(rgb_uint8, (small_w, small_h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY)

        same_shape = self._gray_small is not None and self._gray_small.shape == gray.shape
        cut = False
        if same_shape:
            # Mean absolute grayscale change, normalized to 0..1 - a cheap,
            # order-of-magnitude proxy for "did the shot just change", not a
            # real shot-boundary-detection algorithm. Good enough here: a
            # false positive just triggers one extra (cheap) re-detection;
            # a missed cut just falls back to the periodic redetect cadence.
            cut = float(np.mean(cv2.absdiff(gray, self._gray_small))) / 255.0 > self.cut_threshold
        self.last_cut = cut

        tracked_small = None
        if self._map_small is not None and same_shape and not cut:
            flow = _dense_flow(self._gray_small, gray)
            tracked_small = np.clip(_warp_with_flow(self._map_small, flow), 0, 1)

        need_detect = tracked_small is None or self._frames_since_detect >= self.redetect_every_frames
        if need_detect:
            fresh_small = _sensitivity_from_small_gray(
                gray, self.face_cascade_path, self.detail_weight, self.face_pad, small_rgb=small)
            self._map_small = fresh_small if tracked_small is None else np.maximum(fresh_small, tracked_small)
            self._frames_since_detect = 0
        else:
            self._map_small = tracked_small
            self._frames_since_detect += 1

        self._gray_small = gray
        full = cv2.resize(self._map_small, (w, h), interpolation=cv2.INTER_LINEAR)
        return np.clip(full, 0, 1).astype(np.float32)


def build_ink_map(ink, sensitivity_map, adaptive_strength, mode):
    """Turn a scalar --ink into a spatially-varying (height, width, 1) array
    when adaptive placement is on, so multiply/overlay blending reads
    darker/stronger exactly over `sensitivity_map`'s detected regions.

    The shift always moves `ink` further from that blend mode's own no-op
    point (1.0 for multiply, 0.5 for overlay) without ever crossing it,
    however large `adaptive_strength` is - crossing it would flip which
    side of the no-op point you're on and invert the effect.

    Returns `ink` unchanged for mode="alpha" or when adaptive placement
    isn't in use.
    """
    if sensitivity_map is None or adaptive_strength <= 0 or mode == "alpha":
        return ink
    s = np.clip(sensitivity_map, 0, 1).astype(np.float32) * float(np.clip(adaptive_strength, 0, 1))
    if mode == "multiply":
        ink_map = ink * (1.0 - s)
    elif mode == "overlay":
        if ink <= 0.5:
            ink_map = ink * (1.0 - s)
        else:
            ink_map = ink + s * (1.0 - ink)
    else:
        return ink
    return ink_map[..., None]
