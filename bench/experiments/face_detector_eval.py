"""Haar vs YuNet (the two detectors behind --adaptive) on a labelled set of faces, at the tool's own detection path: the picture is
scaled by s (to stand in for a bigger or smaller photo), downscaled by `down` (the tool's default is 4), then searched. Prints,
per detector, the recall by the labelled face's width in the detector's input, the detections that match no label, and ms/image.
Written for bench/results/ADAPTIVE-DETECTOR-NOTES.md, which has the numbers and what they do and do not show.

    python3 bench/experiments/face_detector_eval.py DIR

DIR holds the pictures and dlib's `training.xml` / `testing.xml` (their labels): the nine PASCAL VOC 2011 photos of dlib's
examples/faces (https://github.com/davisking/dlib/tree/master/examples/faces; 43 labelled faces). They are not in this
repository. Needs a cv2 that still has cv2.CascadeClassifier (OpenCV 4.x) for the Haar side.
"""
import collections
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "cli"))
os.chdir(sys.argv[1])

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from wmcore import adaptive  # noqa: E402

def load_gt():
    gt = {}
    for f in ("training.xml", "testing.xml"):
        s = open(f, encoding="latin-1").read()
        for m in re.finditer(r"<image file='([^']+)'[^>]*>(.*?)</image>", s, re.S):
            boxes = [tuple(int(v) for v in b) for b in re.findall(r"top='(-?\d+)' left='(-?\d+)' width='(\d+)' height='(\d+)'", m.group(2))]
            gt[m.group(1)] = [(l, t, w, h) for t, l, w, h in boxes]
    return gt

def iou(a, b):
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx)); iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / (aw * ah + bw * bh - inter + 1e-9)

yun, why = adaptive._load_yunet(adaptive.BUNDLED_YUNET, adaptive._BUNDLED_YUNET_SHA256)
haar, why2 = adaptive._load_haar()
assert yun and haar, (why, why2)
gt = load_gt()
print("images", len(gt), "faces", sum(len(v) for v in gt.values()))
BINS = [(0, 16), (16, 32), (32, 64), (64, 10**6)]
for down in (4, 2, 1):
    print(f"\n=== downscale /{down} (the tool's default is /4)")
    print(f"{'scale s':>8} {'detector':>8} | recall by GT face width in the detector's input (px): <16  16-32  32-64  64+ | all  | unmatched dets/img | ms/img")
    for s in (0.5, 1, 2, 4):
        for name, det in (("Haar", haar), ("YuNet", yun)):
            hit = collections.Counter(); tot = collections.Counter(); extra = 0; t = 0.0
            for fn, boxes in gt.items():
                img = cv2.imread(fn)
                if s != 1:
                    img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC if s > 1 else cv2.INTER_AREA)
                H, W = img.shape[:2]
                sw, sh = max(1, W // down), max(1, H // down)
                small = cv2.resize(img, (sw, sh), interpolation=cv2.INTER_AREA) if down > 1 else img
                rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB); gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                t0 = time.perf_counter(); dets = [tuple(float(v) for v in d[:4]) for d in det(gray, rgb)]; t += time.perf_counter() - t0
                k = s / down
                scaled = [(x * k, y * k, w * k, h * k) for x, y, w, h in boxes]
                used = set()
                for g in scaled:
                    b = next(i for i, (lo, hi) in enumerate(BINS) if lo <= g[2] < hi)
                    tot[b] += 1
                    best = max(((iou(g, d), i) for i, d in enumerate(dets) if i not in used), default=(0, None))
                    if best[0] >= 0.3:
                        hit[b] += 1; used.add(best[1])
                extra += len(dets) - len(used)
            def r(b): return f"{hit[b]}/{tot[b]}" if tot[b] else "  - "
            alltot = sum(tot.values()); allhit = sum(hit.values())
            print(f"{s:>8} {name:>8} | {r(0):>10} {r(1):>7} {r(2):>7} {r(3):>6} | {allhit}/{alltot} = {100 * allhit / alltot:3.0f}% | {extra / len(gt):5.2f} | {1000 * t / len(gt):6.1f}")
