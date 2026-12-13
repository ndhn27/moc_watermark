"""Two probes of the YuNet glitch behind `_sane_boxes` (wmcore/adaptive.py): OpenCV 4.14.0.94's network once returned a row of
garbage (inf, -6e20) in a fresh process while the CPU was busy. Written for bench/results/ADAPTIVE-DETECTOR-NOTES.md.

    python3 bench/experiments/yunet_glitch_probe.py mc   DIR [N]
        Corrupt real YuNet rows at random and count how many `_sane_boxes` still calls sane (no race needed). Models: random
        bit patterns in all 15 columns, in the box columns only, in landmarks + score only, in a random half of the columns, and
        a real row with a uniformly random box (plausible corruption: the worst case). N rows per model (default 200000).

    python3 bench/experiments/yunet_glitch_probe.py race DIR MODE THREADS N PAR
        Run the network in N fresh processes, PAR at a time, on the labelled faces (scaled /4 like the tool does), and compare
        each with a single-thread baseline: rows `_sane_boxes` rejects, and rows that pass but differ from the baseline.
        MODE: raw (net.detect as OpenCV gives it) or wrapped (the tool's detect: _sane_boxes + up to 3 runs).
        THREADS: default, or 1 (cv2.setNumThreads(1)).

DIR holds the pictures of face_detector_eval.py (dlib's examples/faces; not in this repository). Note: on the machine where
this was last run the race did not show up at all (0 of 4520 fresh processes, raw mode, 6, 8 and 20 at a time, against 6 of 1200
earlier), so `race` can only say "no glitch seen"; `mc` is what measures the check.
"""
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "cli"))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from wmcore import adaptive  # noqa: E402


def make_net():
    net = cv2.FaceDetectorYN.create(adaptive.BUNDLED_YUNET, "", (64, 64), adaptive._YUNET_SCORE, adaptive._YUNET_NMS,
                                    adaptive._YUNET_TOP_K)
    net.setInputSize((64, 64))
    net.detect(np.zeros((64, 64, 3), np.uint8))
    return net


def pictures(folder, scale=0.25):
    out = []
    for fn in sorted(f for f in os.listdir(folder) if f.endswith(".jpg")):
        img = cv2.imread(os.path.join(folder, fn))
        out.append(cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA))
    return out


# --- mc ---------------------------------------------------------------------------------------------------------------

def monte_carlo(folder, n):
    rng = np.random.default_rng(7)
    net, real = make_net(), []
    for img in pictures(folder, 0.5):
        net.setInputSize((img.shape[1], img.shape[0]))
        _, f = net.detect(img)
        if f is not None:
            real.extend(f)
    real = np.array(real, np.float32)
    width, height = 160, 120
    print(f"cv2 {cv2.__version__}; {len(real)} real rows are the base of the corrupted ones; picture {width}x{height}")

    def bits(shape):
        return rng.integers(0, 2 ** 32, size=shape, dtype=np.uint32).view(np.float32)

    def passing(rows, columns=15):
        return len(adaptive._sane_boxes(rows[:, :columns], width, height)[0]) / len(rows)

    base = real[rng.integers(0, len(real), n)].copy()
    cases = {"random-bits": bits((n, 15))}
    x = base.copy(); x[:, :4] = bits((n, 4)); cases["box-bits"] = x
    x = base.copy(); x[:, 4:] = bits((n, 11)); cases["tail-bits"] = x
    x = base.copy(); m = rng.random((n, 15)) < 0.5; x[m] = bits((n, 15))[m]; cases["half-bits"] = x
    x = base.copy()
    x[:, 0], x[:, 1] = rng.uniform(-width, 2 * width, n), rng.uniform(-height, 2 * height, n)
    x[:, 2], x[:, 3] = rng.uniform(0, width, n), rng.uniform(0, height, n)
    cases["box-uniform"] = x
    mx, my = int(np.ceil((real[:, 0] + real[:, 2]).max())) + 1, int(np.ceil((real[:, 1] + real[:, 3]).max())) + 1
    bad = sum(not adaptive._sane_boxes(r[None, :], mx, my)[1] for r in real)
    print(f"real rows judged not sane: {bad}/{len(real)}")
    print(f"{'corruption':12s} {'box only':>10s} {'box+score+landmarks':>21s}")
    for name, rows in cases.items():
        print(f"{name:12s} {passing(rows, 4) * 100:9.4f}% {passing(rows) * 100:20.4f}%")


# --- race -------------------------------------------------------------------------------------------------------------

def worker(folder, mode, threads):
    if threads == "1":
        cv2.setNumThreads(1)
    pics = pictures(folder)
    rng = np.random.RandomState(1)
    pics += [rng.randint(0, 255, size=(40, 60, 3), dtype=np.uint8), np.full((80, 80, 3), 128, np.uint8)]
    res = []
    if mode == "raw":
        net = make_net()
        for p in pics:
            net.setInputSize((p.shape[1], p.shape[0]))
            _, f = net.detect(p)
            f = np.zeros((0, 15), np.float32) if f is None else f
            res.append([[[float(v) for v in r[:4]] for r in np.asarray(f, np.float64)], adaptive._sane_boxes(f, p.shape[1], p.shape[0])[1]])
    else:
        detect, why = adaptive._load_yunet(adaptive.BUNDLED_YUNET)
        assert detect, why
        for p in pics:
            res.append([[list(map(float, b)) for b in detect(None, cv2.cvtColor(p, cv2.COLOR_BGR2RGB))], True])
    print(json.dumps({"res": res}))


def run_worker(args):
    r = subprocess.run([sys.executable, os.path.abspath(__file__), "worker", *args], capture_output=True, text=True)
    for line in r.stdout.splitlines():
        if line.startswith("{"):
            return json.loads(line)["res"]
    return "CRASH: " + (r.stderr.strip().splitlines() or ["?"])[-1][:160]


def close(a, b, tol=1.01):
    return len(a) == len(b) and all(len(p) >= 4 and len(q) >= 4 and all(abs(u - v) <= tol for u, v in zip(p[:4], q[:4])) for p, q in zip(a, b))


def race(folder, mode, threads, n, par):
    base = run_worker((folder, mode, "1"))
    assert not isinstance(base, str), base
    print(f"baseline (1 thread): {len(base)} pictures, {sum(len(r[0]) for r in base)} boxes", flush=True)
    with ThreadPoolExecutor(par) as pool:
        results = list(pool.map(run_worker, [(folder, mode, threads)] * n))
    crashed = [r for r in results if isinstance(r, str)]
    insane = differs = 0
    for r in (r for r in results if not isinstance(r, str)):
        insane += any(not got[1] for got in r)
        differs += any(got[1] and not close(got[0], ref[0]) for got, ref in zip(r, base))
    print(json.dumps(dict(mode=mode, threads=threads, processes=len(results), crashed=len(crashed), with_insane_row=insane,
                          with_sane_but_different=differs)))
    for c in crashed[:3]:
        print("  crash:", c)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "mc":
        monte_carlo(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 200000)
    elif cmd == "worker":
        worker(*sys.argv[2:5])
    elif cmd == "race":
        race(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]), int(sys.argv[6]))
    else:
        sys.exit(__doc__)
