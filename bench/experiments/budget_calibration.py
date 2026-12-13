"""Re-measure the search cost model (cli/wmcore/budget.py) on THIS machine, and check it end to end.

The crop / resize searches stop when a budget of "reference seconds" is spent. Each unit of work is charged a fixed cost from
a model (budget.py), so the search ends the same way on every machine. The constants of that model were measured once; this
script measures them again, and compares the model's estimate of whole searches (Budget.spent) with the time they really took:

    python3 bench/experiments/budget_calibration.py            # units, then end to end (a few minutes)
    python3 bench/experiments/budget_calibration.py --units    # only the per-unit timings (seconds)

If this machine is much faster or slower than the calibration machine (a plain single-core cloud container) the ratios below
move together: `est/real` is then the speed ratio, not a model error. A ratio that differs a lot BETWEEN rows is a model error
(a cost that does not scale the way the model says) and the constants in budget.py should be revisited.
"""

import argparse
import math
import os
import sys
import time

import cv2
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "cli"))
import wmcore  # noqa: E402
from wmcore import budget as B, resync, rescale, spread  # noqa: E402


def best_of(fn, n=5):
    ts = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        ts.append(time.perf_counter() - t)
    return min(ts)


def host_photo(megapixels, seed=1):
    """A photo-like host (the NASA astronaut portrait, scaled, plus mild noise) of about `megapixels` MP, 4:3."""
    from skimage import data
    side = math.sqrt(megapixels * 1e6 / (4 / 3))
    w, h = int(side * 4 / 3) // 8 * 8, int(side) // 8 * 8
    big = cv2.resize(data.astronaut(), (w, h), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    big += np.random.default_rng(seed).normal(0, 3, big.shape).astype(np.float32)
    return Image.fromarray(np.clip(big, 0, 255).astype(np.uint8))


def units():
    print("== per unit of work: measured | the model's charge (budget.py)")
    key = 12345
    pattern = resync.key_pattern(key)
    for mp in (0.3, 1.2, 4.0, 12.0):
        y = np.ascontiguousarray(np.asarray(host_photo(mp).convert("L"), np.float32))
        t = best_of(lambda: resync._read_restored(y, pattern, 3), 3)
        print(f"  full key read of {y.size / 1e6:5.2f} MP: {t * 1000:7.1f} ms | {B.cost_full_read(y.size) * 1000:7.1f} ms")
    y = np.ascontiguousarray(np.asarray(host_photo(1.2).convert("L"), np.float32))
    c, _ = resync.find_patch(y, 320)
    t0, l0 = resync._patch_origin(*y.shape, 320, c)
    p320 = np.ascontiguousarray(y[t0:t0 + 320, l0:l0 + 320])
    t = best_of(lambda: resync._passes_prescreen(p320, pattern, 1.45))
    print(f"  pre-screen:           {t * 1000:7.2f} ms | {B.cost_prescreen() * 1000:7.2f} ms")
    for f in (0.6, 1.0, 1.7):
        t1 = best_of(lambda: resync._patch_at(y, f, 384))
        p = resync._patch_at(y, f, 384)
        t2 = best_of(lambda: resync._ratio(p, pattern))
        print(f"  sweep step f={f}:     {(t1 + t2) * 1000:7.2f} ms | {B.cost_sweep_step(1) * 1000:7.2f} ms (1 key)")
    t = best_of(lambda: resync._patch_ratio(y, pattern, 1.3, resync._REFINE_PATCH))
    print(f"  refine step (512 px): {t * 1000:7.2f} ms | {B.cost_refine_step() * 1000:7.2f} ms")
    for mp in (1.2, 12.0):
        yy = np.ascontiguousarray(np.asarray(host_photo(mp).convert("L"), np.float32))
        t = best_of(lambda: resync._resample(yy, 0.7), 3)
        print(f"  resample {yy.size / 1e6:5.2f} MP:    {t * 1000:7.1f} ms | {B.cost_resample(yy.size) * 1000:7.1f} ms")
    y32 = np.ascontiguousarray(np.asarray(host_photo(4.0).convert("L"), np.float32))
    pn = spread._ss_pn_vector(key, len(spread.SS_COEFF_POSITIONS))
    for patch in (160, 320, 640, 960):
        t = best_of(lambda: rescale._ss_patch_bimodality(y32, 1.0, pn, patch), 3)
        print(f"  rescale patch {patch} px: {t * 1000:6.2f} ms | {B.cost_rescale_patch(patch) * 1000:7.2f} ms")
    for mp in (0.3, 1.2, 4.0, 12.0):
        yy = np.ascontiguousarray(np.asarray(host_photo(mp).convert("L"), np.float32))
        h, w = yy.shape

        def decode():
            r = cv2.resize(yy, (int(w * 1.01), int(h * 1.01)), interpolation=cv2.INTER_LANCZOS4).astype(np.float64)
            spread.find_spread_spectrum_payload(spread._ss_correlations_from_luma(r, key), max_length=10000, soft_header=False)
        t = best_of(decode, 2)
        print(f"  full decode {mp:5.1f} MP: {t * 1000:7.1f} ms | {B.cost_decode(int(w * 1.01) * int(h * 1.01)) * 1000:7.1f} ms")


def end_to_end():
    print("== whole searches on unmarked photos: the model's estimate (Budget.spent) vs the real time")
    k1, k6, k20 = [12345], list(range(100, 106)), list(range(100, 120))

    def run(label, fn, reps=2):
        best = None
        for _ in range(reps):
            b = wmcore.Budget(None)
            t = time.perf_counter()
            fn(b)
            dt = time.perf_counter() - t
            best = dt if best is None else min(best, dt)
        print(f"  {label:56s} est {b.spent:7.2f}  real {best:7.2f}  est/real {b.spent / best:5.2f}")

    for mp in (0.3, 1.2, 4.0):
        im = host_photo(mp)
        run(f"crop search, {mp} MP, 20 keys, 4 orientations",
            lambda b: wmcore.find_spread_spectrum_id_resync(im, k20, max_seconds=b))
        run(f"crop search, {mp} MP, 20 keys, no pre-screen",
            lambda b: wmcore.find_spread_spectrum_id_resync(im, k20, max_seconds=b, prescreen=False), reps=1)
    for mp in (0.3, 1.2):
        im = host_photo(mp)
        run(f"crop + resize search, {mp} MP, 1 key",
            lambda b: wmcore.find_spread_spectrum_id_resync_scaled(im, k1, max_seconds=b))
        run(f"crop + resize search, {mp} MP, 6 keys",
            lambda b: wmcore.find_spread_spectrum_id_resync_scaled(im, k6, max_seconds=b))
    for mp in (0.3, 1.2, 4.0):
        im = host_photo(mp)
        run(f"resize search (--rescale), {mp} MP",
            lambda b: wmcore.find_spread_spectrum_payload_rescaled(im, 12345, max_seconds=b), reps=1)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--units", action="store_true", help="only the per-unit timings")
    args = ap.parse_args()
    units()
    if not args.units:
        end_to_end()
