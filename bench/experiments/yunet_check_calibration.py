"""How often does the YuNet row check (`_sane_boxes` in wmcore/adaptive.py) reject a REAL row, and what does a tighter landmark
slack buy? Written for bench/results/ADAPTIVE-DETECTOR-NOTES.md (the open question there: 0.25 was chosen because the largest landmark
deviation on 454 real rows from 9 pictures was 0, but 9 pictures say nothing about tilted or covered faces).

    python3 bench/experiments/yunet_check_calibration.py DIR [DIR ...] [--scales 320,512] [--json out.json]

DIR: folders searched recursively for .jpg/.jpeg/.png. Every picture is run through the bundled YuNet at each scale (long side in px;
the tool detects on a picture scaled down by 4, so 320-512 is what a 1280-2000 px photo gives it) and in variants that are the cases the
check could wrongly reject: in-plane rotation (15, 30, 45, 90, 180 degrees), mirrored, the lower half / the eyes / the left half of every
found face covered, a face cut by the picture's edge (20/40/60/80% of it from each of the four sides, and 40/60% at each corner), blur, darkness + noise, heavy JPEG, and a 2x down-up (tiny faces). A real row is
whatever the network returns for any of them (score >= its 0.7 threshold): no labels are needed, because the question is only "does the
check reject something the network itself said". Nothing here is a glitch: the corruption part (bottom) uses the same models as
`yunet_glitch_probe.py mc`, on the larger pool of real rows, for a range of landmark slacks.
"""
import argparse
import json
import os
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "cli"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from wmcore import adaptive  # noqa: E402

SKIP = ("ic_launcher", "diagrams", "licenseplate", "squirrel", "efficientsam", "yolox", "pose_landmarks", "chicky", "result-",
        "_output", "cnnresult", "screenshot")                      # not faces, or pictures with boxes already drawn on them
SLACKS = (0.0, 0.02, 0.05, 0.1, 0.15, 0.2, 0.25)
GROUPS = {"upright": ("identity", "flip", "blur", "dark", "jpeg15", "lowres"),
          "tilted": ("rot15", "rot30", "rot45", "rot90", "rot180"),
          "covered": ("occ-lower", "occ-eyes", "occ-half"),
          "cut by edge": tuple(f"cut{side}{pct}" for pct in (20, 40, 60, 80) for side in "LRTB"),
          "cut at corner": tuple(f"corner{c}{pct}" for pct in (40, 60) for c in ("LT", "RT", "LB", "RB"))}


def make_net():
    net = cv2.FaceDetectorYN.create(adaptive.BUNDLED_YUNET, "", (64, 64), adaptive._YUNET_SCORE, adaptive._YUNET_NMS, adaptive._YUNET_TOP_K)
    net.setInputSize((64, 64))
    net.detect(np.zeros((64, 64, 3), np.uint8))
    return net


def detect(net, img):
    net.setInputSize((img.shape[1], img.shape[0]))
    _, rows = net.detect(img)
    return np.zeros((0, 15), np.float32) if rows is None else np.asarray(rows, np.float32)


def rotated(img, deg):
    h, w = img.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), deg, 1.0)
    c, s = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * s + w * c), int(h * c + w * s)
    m[0, 2] += nw / 2 - w / 2
    m[1, 2] += nh / 2 - h / 2
    return cv2.warpAffine(img, m, (nw, nh), borderMode=cv2.BORDER_CONSTANT, borderValue=(127, 127, 127))


def variants(img, faces):
    """(name, picture) pairs. `faces`: the identity run's rows, used to place the coverings."""
    yield "identity", img
    yield "flip", cv2.flip(img, 1)
    for deg in (15, 30, 45, 90, 180):
        yield f"rot{deg}", rotated(img, deg)
    yield "blur", cv2.GaussianBlur(img, (0, 0), 2.0)
    dark = (255.0 * (img / 255.0) ** 2.8)
    rng = np.random.default_rng(3)
    yield "dark", np.clip(dark + rng.normal(0, 6, img.shape), 0, 255).astype(np.uint8)
    yield "jpeg15", cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 15])[1], cv2.IMREAD_COLOR)
    yield "lowres", cv2.resize(cv2.resize(img, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA), (img.shape[1], img.shape[0]))
    if len(faces):
        for name, (y0, y1, x0, x1) in {"occ-lower": (0.55, 1.0, 0.0, 1.0), "occ-eyes": (0.20, 0.45, 0.0, 1.0), "occ-half": (0.0, 1.0, 0.0, 0.5)}.items():
            out = img.copy()
            for x, y, w, h in faces[:, :4]:
                X0, X1 = int(x + x0 * w), int(x + x1 * w)
                Y0, Y1 = int(y + y0 * h), int(y + y1 * h)
                out[max(Y0, 0):max(Y1, 0), max(X0, 0):max(X1, 0)] = (110, 110, 110)
            yield name, out
        H, W = img.shape[:2]
        for x, y, w, h in faces[:, :4]:           # the face cut by the picture's edge: its first 20/40/60/80% (of its width or height) is off the picture
            for frac in (0.2, 0.4, 0.6, 0.8):
                cuts = {"L": int(max(x + frac * w, 0)), "R": int(min(x + (1 - frac) * w, W)),
                        "T": int(max(y + frac * h, 0)), "B": int(min(y + (1 - frac) * h, H))}
                for side in "LRTB":
                    cut = {"L": img[:, cuts["L"]:], "R": img[:, :cuts["R"]], "T": img[cuts["T"]:, :], "B": img[:cuts["B"], :]}[side]
                    if min(cut.shape[:2]) >= 48:
                        yield f"cut{side}{int(frac * 100)}", np.ascontiguousarray(cut)
                if frac in (0.4, 0.6):                       # and at a corner: two sides at once
                    for c in ("LT", "RT", "LB", "RB"):
                        x0, x1 = (cuts["L"], W) if c[0] == "L" else (0, cuts["R"])
                        y0, y1 = (cuts["T"], H) if c[1] == "T" else (0, cuts["B"])
                        cut = img[y0:y1, x0:x1]
                        if min(cut.shape[:2]) >= 48:
                            yield f"corner{c}{int(frac * 100)}", np.ascontiguousarray(cut)


def excess(rows):
    """Largest distance a landmark lies outside its box, as a fraction of the box's width / height (0 when all are inside)."""
    x, y, w, h = rows[:, 0], rows[:, 1], rows[:, 2], rows[:, 3]
    lx, ly = rows[:, 4:14:2], rows[:, 5:14:2]
    dx = np.maximum(np.maximum(x[:, None] - lx, lx - (x + w)[:, None]), 0) / w[:, None]
    dy = np.maximum(np.maximum(y[:, None] - ly, ly - (y + h)[:, None]), 0) / h[:, None]
    return np.maximum(dx.max(axis=1), dy.max(axis=1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="+")
    ap.add_argument("--scales", default="320,512")
    ap.add_argument("--json")
    ap.add_argument("--dump", help="save every real row, per variant, to this .npz")
    ap.add_argument("--n", type=int, default=200000, help="corrupted rows per model")
    args = ap.parse_args()
    scales = [int(s) for s in args.scales.split(",")]
    files = sorted(os.path.join(d, f) for top in args.dirs for d, _, fs in os.walk(top) for f in fs
                   if f.lower().endswith((".jpg", ".jpeg", ".png")) and not any(k in os.path.join(d, f) for k in SKIP) and ".git" not in d)
    net = make_net()
    by_variant = defaultdict(list)
    sources = defaultdict(int)
    for path in files:
        img0 = cv2.imread(path, cv2.IMREAD_COLOR)
        if img0 is None:
            continue
        for long_side in scales:
            k = long_side / max(img0.shape[:2])
            img = cv2.resize(img0, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
            faces = detect(net, img)
            for name, pic in variants(img, faces):
                rows = faces if name == "identity" else detect(net, np.ascontiguousarray(pic))
                if len(rows):
                    by_variant[name].append(rows)
                    sources[path] += len(rows)
    print(f"cv2 {cv2.__version__}; {len(files)} pictures looked at, {len(sources)} gave rows; scales {scales}")
    allrows = []
    print(f"\n{'variant':10s} {'rows':>6s} {'score':>11s} {'rows outside':>13s} {'max':>7s} {'p99.9':>7s}   rejected at slack " + " ".join(f"{s:>5}" for s in SLACKS))
    result = {"cv2": cv2.__version__, "pictures": len(files), "pictures_with_rows": len(sources), "variants": {}}
    for name in [v for g in GROUPS.values() for v in g]:
        if name not in by_variant:
            continue
        rows = np.concatenate(by_variant[name])
        allrows.append(rows)
        ex = excess(rows)
        rej = [float((ex > s).mean()) for s in SLACKS]
        print(f"{name:10s} {len(rows):6d} {rows[:, 14].min():5.2f}-{rows[:, 14].max():.2f} {int((ex > 0).sum()):13d} {ex.max():7.3f} "
              f"{np.quantile(ex, 0.999):7.3f}   " + " ".join(f"{r * 100:5.1f}%" for r in rej))
        result["variants"][name] = {"rows": int(len(rows)), "max_excess": float(ex.max()), "rejected_at_slack": dict(zip(map(str, SLACKS), rej))}
    print()
    for gname, members in GROUPS.items():
        rows = np.concatenate([np.concatenate(by_variant[m]) for m in members if m in by_variant])
        ex = excess(rows)
        print(f"{gname:12s} {len(rows):6d} rows; rejected at slack " + ", ".join(f"{s}: {100 * (ex > s).mean():.2f}% ({int((ex > s).sum())})" for s in SLACKS))
        result[gname] = {"rows": int(len(rows)), "rejected": {str(s): int((ex > s).sum()) for s in SLACKS}}
    pool = np.concatenate(allrows)
    if args.dump:
        np.savez_compressed(args.dump, **{k: np.concatenate(v) for k, v in by_variant.items()})
    # --- corruption: how much does each slack let through? (same models as yunet_glitch_probe.py mc) ---------------------------
    rng = np.random.default_rng(7)
    n, width, height = args.n, 160, 120
    # A real row placed in a 160x120 picture the way a face would be (its box 10-60% of the width, anywhere inside), and then its box
    # replaced by a uniformly random one: the "plausible corruption" of yunet_glitch_probe.py (landmarks of a real face, box garbage).
    base = pool[rng.integers(0, len(pool), n)].astype(np.float64)
    f = np.minimum(rng.uniform(0.1, 0.6, n) * width / base[:, 2], 0.95 * height / base[:, 3])
    nx = rng.uniform(0, 1, n) * (width - f * base[:, 2])
    ny = rng.uniform(0, 1, n) * (height - f * base[:, 3])
    x = base.copy()
    x[:, 4:14:2] = (base[:, 4:14:2] - base[:, :1]) * f[:, None] + nx[:, None]
    x[:, 5:14:2] = (base[:, 5:14:2] - base[:, 1:2]) * f[:, None] + ny[:, None]
    x[:, 0], x[:, 1] = rng.uniform(-width, 2 * width, n), rng.uniform(-height, 2 * height, n)
    x[:, 2], x[:, 3] = rng.uniform(0, width, n), rng.uniform(0, height, n)
    print(f"\n{len(pool)} real rows in all.  box-uniform corruption ({n} rows, a real face's landmarks and score in a {width}x{height} picture, "
          f"its box replaced by a uniformly random one):")
    saved = adaptive._YUNET_LANDMARK_SLACK
    leak = {}
    try:
        for s in SLACKS[1:]:
            adaptive._YUNET_LANDMARK_SLACK = s
            leak[s] = len(adaptive._sane_boxes(x, width, height)[0]) / n
    finally:
        adaptive._YUNET_LANDMARK_SLACK = saved
    print("  slack:   " + " ".join(f"{s:>7}" for s in leak))
    print("  let in:  " + " ".join(f"{100 * v:6.2f}%" for v in leak.values()))
    result["box_uniform_leak"] = {str(s): v for s, v in leak.items()}
    if args.json:
        with open(args.json, "w") as f:
            json.dump(result, f, indent=1)


if __name__ == "__main__":
    main()
