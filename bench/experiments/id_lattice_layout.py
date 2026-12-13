"""The lattice layout of a watermark ID against the raster layout it replaced.

Raster layout: bit (r * bw0 + c) mod 112 of the picture's block (r, c), bw0 = its width in blocks when stamped - a lattice whose
slope (bw0 mod 112) only the original width knew, so a left/right trim broke the plain decoder and resync.py searched 112 x 112
(slope, phase) hypotheses. Lattice layout: bit (S * r + c) mod 112 with S fixed (spread.ID_LATTICE_SLOPE): a crop is a rotation.
Both layouts are stamped with the production embedder (layouts.raster_layout() switches to the old one).

    python3 bench/experiments/id_lattice_layout.py --exp crops     # which crops each layout reads, by width
    python3 bench/experiments/id_lattice_layout.py --exp jpeg      # JPEG robustness, uncropped, by width
    python3 bench/experiments/id_lattice_layout.py --exp circuit   # dense periodic host, crop + resize through the real scale search
    python3 bench/experiments/id_lattice_layout.py --exp slopes    # which slopes resonate with a periodic host (decode only, fast)
    python3 bench/experiments/id_lattice_layout.py --exp tiles     # tiled hosts, decode only
    python3 bench/experiments/id_lattice_layout.py --exp cost      # decode time of a left-trimmed copy: lattice plain vs raster resync
    python3 bench/experiments/id_lattice_layout.py --exp chelsea   # the 56-block-wide real photo: raster vs lattice, PNG and JPEG
    python3 bench/experiments/id_lattice_layout.py --exp hosts     # ~20 scikit-image pictures + synthetic periodic families, per host
"""

import argparse
import io
import math
import os
import random
import sys
import time

import numpy as np
from PIL import Image

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "..", "cli"))
sys.path.insert(0, os.path.join(HERE, "..", "..", "tests"))
import wmcore                                                          # noqa: E402
from layouts import layout_context                                     # noqa: E402
from wmcore import resync, spread, wmid                                # noqa: E402

KEY = 424242


def photo_like(w, h, seed=3):
    rng = np.random.default_rng(seed)
    xx, yy = np.meshgrid(np.linspace(0, 255, w), np.linspace(0, 255, h))
    tex = np.kron(rng.normal(0, 14, (-(-h // 8), -(-w // 8), 1)), np.ones((8, 8, 1)))[:h, :w]
    arr = np.clip(np.stack([xx, yy, (xx + yy) / 2], -1) + tex + rng.normal(0, 6, (h, w, 3)), 0, 255)
    return Image.fromarray(arr.astype(np.uint8))


def jpeg(img, q):
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=q)
    buf.seek(0)
    return Image.open(buf).convert("RGB")


def stamp(img, wm, key, layout):
    with layout_context(layout):
        return wmcore.embed_spread_spectrum(img.convert("RGBA"), wm, key).convert("RGB")


def plain(img, key):
    return spread.find_spread_spectrum_id(spread.spread_spectrum_block_correlations(img, key))


def set_slope(cfg):
    """cfg: "raster" or a slope. Returns the layout name to stamp with."""
    if cfg == "raster":
        return "raster"
    spread.ID_LATTICE_SLOPE = int(cfg)
    spread._ID_TABLE_BINS = spread.id_lattice_bins(spread.ID_PERIOD_BITS, spread.ID_PERIOD_BITS).ravel()
    spread._id_lattice_covers.cache_clear()
    return "lattice"


# ------------------------------------------------------------------------------------------------------------- crops
def exp_crops(_a):
    cases = [("L1", dict(l=8)), ("L8", dict(l=64)), ("L33", dict(l=264)), ("R1", dict(r=8)), ("R8", dict(r=64)),
             ("R40", dict(r=320)), ("T9+B3", dict(t=72, b=24)), ("L5+R7+T2", dict(l=40, r=56, t=16)), ("2-col", None), ("17x12", None)]
    print("whole-block crops of 640 px-tall pictures. raster = original layout read by resync (112 x 112 hypotheses);")
    print("lattice = current layout read by the PLAIN decoder (112 rotations). cell: raster/lattice, o = read, F = not\n")
    tot = {"raster": [0, 0], "lattice": [0, 0]}
    for w in (448, 896, 1344, 1792, 1280, 1080):
        h = 640
        img = photo_like(w, h, seed=w)
        wm = wmid.generate()
        old, new = stamp(img, wm, KEY, "raster"), stamp(img, wm, KEY, "lattice")
        bw0, row = w // 8, []
        for name, kw in cases:
            if name == "2-col":
                box = (8 * (bw0 // 2), 0, 8 * (bw0 // 2) + 16, h)
            elif name == "17x12":
                box = (8 * (bw0 // 3), 64, 8 * (bw0 // 3) + 136, 64 + 96)
            else:
                box = (kw.get("l", 0), kw.get("t", 0), w - kw.get("r", 0), h - kw.get("b", 0))
                if box[2] - box[0] < 64:
                    continue
            a = resync.find_spread_spectrum_id_resync(old.crop(box), KEY).text == wm
            b = plain(new.crop(box), KEY) == wm
            tot["raster"][0] += a; tot["raster"][1] += 1; tot["lattice"][0] += b; tot["lattice"][1] += 1
            row.append(f"{name}:{'o' if a else 'F'}/{'o' if b else 'F'}")
        print(f"  w={w:5d} gcd(bw0,112)={math.gcd(bw0, 112):3d}  " + " ".join(row))
    print(f"\n  total: raster {tot['raster'][0]}/{tot['raster'][1]}   lattice {tot['lattice'][0]}/{tot['lattice'][1]}")


# -------------------------------------------------------------------------------------------------------------- jpeg
def exp_jpeg(_a):
    pictures = {f"photo-like {w}x{h}": photo_like(w, h, seed=w) for w, h in ((448, 320), (640, 480), (896, 600), (1280, 960))}
    try:
        from skimage import data
        for name in ("astronaut", "chelsea", "coffee", "rocket"):
            pictures[f"skimage {name}"] = Image.fromarray(getattr(data, name)()).convert("RGB")
    except ImportError:
        print("(scikit-image not installed: synthetic pictures only)")
    n = 8
    print(f"uncropped, {n} random IDs per picture and quality: ID read by the plain decoder, raster vs lattice\n")
    for name, img in pictures.items():
        cells = []
        for q in (60, 50, 40):
            ok = {"raster": 0, "lattice": 0}
            for t in range(n):
                wm = wmid.generate()
                for layout in ok:
                    ok[layout] += plain(jpeg(stamp(img, wm, KEY, layout), q), KEY) == wm
            cells.append(f"q{q}: {ok['raster']}/{n} vs {ok['lattice']}/{n}")
        print(f"  {name:22s} {img.width}x{img.height} bw0={img.width // 8:3d} gcd={math.gcd(img.width // 8, 112):3d}   " + "   ".join(cells))


# ----------------------------------------------------------------------------------------------------- periodic hosts
def _circuit_host(seed):
    from test_resync import _circuit
    return _circuit(640, 480, seed=seed, amp=45, trace=50)


def exp_circuit(a):
    keys, hosts, n = (903, 905, 907, 911, 913, 917), (0, 1, 2, 3), 12
    rng = random.Random(7)
    ids = [wmid.generate(rng) for _ in range(n)]
    print("dense periodic ('circuit board') host, 640x480: crop (35,27,601,455) -> x0.75 -> JPEG q85 -> the real scale search")
    print(f"{len(keys) * len(hosts)} (key, host) pairs x {n} IDs; read = the right ID\n")
    for cfg in a.slopes.split(","):
        layout, t0, per = set_slope(cfg), time.time(), {}
        for key in keys:
            for seed in hosts:
                host, ok = _circuit_host(seed), 0
                for wm in ids:
                    crop = stamp(host, wm, key, layout).crop((35, 27, 601, 455))
                    copy = jpeg(crop.resize((round(crop.width * 0.75), round(crop.height * 0.75)), Image.LANCZOS), 85)
                    ok += resync.find_spread_spectrum_id_resync_scaled(copy, key).text == wm
                per[(key, seed)] = ok
        tot = sum(per.values())
        print(f"  {cfg:>7s}: {tot}/{len(per) * n} = {tot / (len(per) * n):.1%}   pairs below 6/{n}: {sum(v < n // 2 for v in per.values())}"
              f"   ({time.time() - t0:.0f}s)", flush=True)


def _restore_read(img, key, offsets=((-27) % 8, (-35) % 8), crop_box=None, factor=1.3317):
    """crop -> x0.75 -> JPEG q85 -> restore at a scale a little off -> read at the known grid offset (decode only, no search)."""
    crop = img.crop(crop_box or (35, 27, img.width - 39, img.height - 25))
    small = jpeg(crop.resize((round(crop.width * 0.75), round(crop.height * 0.75)), Image.LANCZOS), 85)
    back = small.resize((round(small.width * factor), round(small.height * factor)), Image.LANCZOS)
    hit = resync.find_id_in_grid(resync.grid_at(resync.correlation_map(resync.luma(back), key), *offsets))
    return hit[0] if hit else None


def exp_slopes(a):
    keys, n = (903, 905, 911, 913), 6
    base = {seed: _circuit_host(seed) for seed in range(4)}
    variants = {"orig": lambda im: im, "lr": lambda im: im.transpose(Image.FLIP_LEFT_RIGHT),
                "ud": lambda im: im.transpose(Image.FLIP_TOP_BOTTOM), "T": lambda im: im.transpose(Image.TRANSPOSE)}
    ids = [wmid.generate(random.Random(31 + i)) for i in range(n)]
    print(f"circuit-board host in four orientations, decode only: {len(keys) * len(base) * n} reads per cell\n")
    slopes = a.slopes.split(",") if a.slopes != "all" else ["raster"] + [str(s) for s in range(1, 112) if math.gcd(s, 112) == 1]
    for cfg in slopes:
        layout, t0, r = set_slope(cfg), time.time(), {}
        for name, fn in variants.items():
            ok = tot = 0
            for key in keys:
                for host0 in base.values():
                    host = fn(host0)
                    for wm in ids:
                        ok += _restore_read(stamp(host, wm, key, layout), key) == wm
                        tot += 1
            r[name] = ok / tot
        print(f"  {cfg:>7s} " + " ".join(f"{k}={v:.2f}" for k, v in r.items()) + f"   min={min(r.values()):.2f}  ({time.time() - t0:.0f}s)", flush=True)


def exp_tiles(a):
    periods, n, std = (2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 14, 16), 3, a.std
    ids = [wmid.generate(random.Random(51 + i)) for i in range(n)]

    def tile_host(q, p):
        rng = np.random.default_rng(1000 * q + 10 * p)
        g = np.tile(rng.normal(0, std, (8 * q, 8 * p, 1)), (-(-480 // (8 * q)), -(-640 // (8 * p)), 1))[:480, :640]
        g = 128 + g + rng.normal(0, 2, g.shape)
        return Image.fromarray(np.clip(np.repeat(g, 3, axis=2), 0, 255).astype(np.uint8))

    hosts = {(q, p): tile_host(q, p) for q in periods for p in periods}
    print(f"hosts: a random {std}-gray-level texture tile of q x p blocks repeated over 640x480, q, p in {periods}; "
          f"{len(hosts)} hosts x {n} IDs, decode only\n")
    for cfg in a.slopes.split(","):
        layout, t0, ok, tot = set_slope(cfg), time.time(), 0, 0
        for host in hosts.values():
            for i, wm in enumerate(ids):
                ok += _restore_read(stamp(host, wm, 903 + 2 * i, layout), 903 + 2 * i) == wm
                tot += 1
        print(f"  {cfg:>7s} {ok}/{tot} = {ok / tot:.1%}   ({time.time() - t0:.0f}s)", flush=True)


def exp_cost(_a):
    def med(f, n=15):
        ts = []
        for _ in range(n):
            t = time.perf_counter(); f(); ts.append(time.perf_counter() - t)
        return 1000 * float(np.median(ts))

    print("a copy with 8 px trimmed off the left, median of 15 runs, ms (run it on an idle machine)\n")
    for w, h in ((640, 480), (1280, 960)):
        img, wm = photo_like(w, h, seed=5), wmid.generate()
        old, new = stamp(img, wm, KEY, "raster"), stamp(img, wm, KEY, "lattice")
        oc, nc = old.crop((8, 0, w, h)), new.crop((8, 0, w, h))
        assert resync.find_spread_spectrum_id_resync(oc, KEY).text == wm and plain(nc, KEY) == wm
        corr = spread.spread_spectrum_block_correlations(nc, KEY)
        print(f"  {w}x{h}: block correlations {med(lambda: spread.spread_spectrum_block_correlations(nc, KEY)):.1f} | "
              f"ID read from them {med(lambda: spread.find_spread_spectrum_id(corr), 200):.2f} | "
              f"lattice plain decode, total {med(lambda: plain(nc, KEY)):.1f} | raster copy via resync "
              f"{med(lambda: resync.find_spread_spectrum_id_resync(oc, KEY)):.1f} | lattice copy via resync "
              f"{med(lambda: resync.find_spread_spectrum_id_resync(nc, KEY)):.1f}")


def exp_chelsea(_a):
    try:
        from skimage import data
    except ImportError:
        sys.exit("needs scikit-image")
    img = Image.fromarray(data.chelsea()).convert("RGB")
    print(f"skimage chelsea {img.size} is 56 blocks wide (gcd(56, 112) = 56); 8 random IDs per cell, plain decoder\n")
    for name, im in (("451x300 (56 blocks)", img), ("456x304 (57 blocks)", img.resize((456, 304), Image.LANCZOS)),
                     ("448x296 crop (56 blocks)", img.crop((0, 0, 448, 296)))):
        row = []
        for layout in ("raster", "lattice"):
            for q in (None, 90, 60):
                ok = 0
                for _ in range(8):
                    wm = wmid.generate()
                    m = stamp(im, wm, KEY, layout)
                    ok += plain(jpeg(m, q) if q else m, KEY) == wm
                row.append(f"{layout[:3]} {'png' if q is None else 'q' + str(q)}: {ok}/8")
        print(f"  {name:26s} " + " | ".join(row))


def _hosts():
    """Real pictures bundled with scikit-image (textures, a page of text, photos, microscopy) and synthetic periodic families."""
    hosts = {}
    try:
        from skimage import data
        for name in ("astronaut", "brick", "camera", "cell", "chelsea", "coffee", "coins", "grass", "gravel", "moon", "page", "rocket",
                     "text", "clock", "hubble_deep_field", "immunohistochemistry", "retina", "checkerboard"):
            try:
                a = np.asarray(getattr(data, name)())
            except Exception:                                      # noqa: BLE001 - not bundled in this scikit-image build
                continue
            im = Image.fromarray(a.astype(np.uint8)).convert("RGB")
            if name == "checkerboard":
                im = im.resize((640, 640), Image.NEAREST)
            if im.width > 640:
                im = im.resize((640, round(im.height * 640 / im.width)), Image.LANCZOS)
            hosts["real:" + name] = im
    except ImportError:
        print("(scikit-image not installed: synthetic hosts only)")
    w, h = 640, 480
    xx, yy = np.meshgrid(np.arange(w), np.arange(h))
    rng = np.random.default_rng(5)

    def gray(g):
        g = np.clip(g + rng.normal(0, 3, g.shape), 0, 255).astype(np.uint8)
        return Image.fromarray(np.repeat(g[..., None], 3, axis=2))

    for p, q in ((4, 4), (8, 8), (5, 3), (16, 16), (6.5, 7.3), (12, 20)):
        hosts[f"syn:weave {p}x{q}"] = gray(128 + 40 * np.sin(2 * np.pi * xx / p) * np.sin(2 * np.pi * yy / q))
    for p in (6, 8, 12):
        hosts[f"syn:halftone {p}"] = gray(60 + 90 * ((np.sin(2 * np.pi * xx / p) + np.sin(2 * np.pi * yy / p)) > 0))
    sheet = np.full((h, w), 245.0)
    sheet[::20, :] = 150
    sheet[:, ::64] = 150
    hosts["syn:spreadsheet"] = gray(sheet)
    for axis, p in (("v", 8), ("v", 16), ("h", 8)):
        hosts[f"syn:stripes {axis}{p}"] = gray(128 + 50 * np.sign(np.sin(2 * np.pi * (xx if axis == "v" else yy) / p)))
    hosts["syn:brick wall"] = gray(150 + 60 * (((yy // 16) % 2) * 32 + xx) % 64 // 32 - 30 * (yy % 16 < 2))
    return hosts


def exp_hosts(a):
    configs = a.slopes.split(",")
    hosts, n = _hosts(), a.n
    ids = [wmid.generate(random.Random(11 + i)) for i in range(n)]
    print(f"{len(hosts)} hosts x {n} IDs (a different key per ID); two reads per ID, decode only, no search:")
    print("  A = uncropped, JPEG q60, plain decoder;  B = crop (35,27) -> x0.75 -> JPEG q85 -> restored x1.3317, read at the known grid\n")
    table = {}
    for cfg in configs:
        layout = set_slope(cfg)
        for name, host in hosts.items():
            okA = okB = 0
            for i, wm in enumerate(ids):
                key = 903 + 2 * i
                marked = stamp(host, wm, key, layout)
                okA += plain(jpeg(marked, 60), key) == wm
                okB += _restore_read(marked, key) == wm
            table[(name, cfg)] = (okA, okB)
    head = f"  {'host':26s}" + "".join(f"{c:>12s}" for c in configs)
    print(head + "      (A/B reads out of %d)" % n)
    for name in hosts:
        print(f"  {name:26s}" + "".join(f"{table[(name, c)][0]:>6d}/{table[(name, c)][1]:<5d}" for c in configs))
    print()
    for c in configs:
        A = sum(table[(h, c)][0] for h in hosts)
        B = sum(table[(h, c)][1] for h in hosts)
        tot = n * len(hosts)
        worst = min(table[(h, c)][0] + table[(h, c)][1] for h in hosts)
        print(f"  {c:>7s}: A {A}/{tot} = {A / tot:.1%}   B {B}/{tot} = {B / tot:.1%}   worst host {worst}/{2 * n}"
              f"   hosts below {n}/{2 * n}: {sum(table[(h, c)][0] + table[(h, c)][1] < n for h in hosts)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--exp", required=True, choices=["crops", "jpeg", "circuit", "slopes", "tiles", "cost", "chelsea", "hosts"])
    ap.add_argument("--slopes", default="raster,41", help='comma list of "raster" and slopes, or "all" (slopes exp.)')
    ap.add_argument("--n", type=int, default=4, help="hosts exp.: IDs per host")
    ap.add_argument("--std", type=float, default=40.0, help="tiles exp.: gray-level std of the tile texture")
    args = ap.parse_args()
    {"crops": exp_crops, "jpeg": exp_jpeg, "circuit": exp_circuit, "slopes": exp_slopes, "tiles": exp_tiles,
     "cost": exp_cost, "chelsea": exp_chelsea, "hosts": exp_hosts}[args.exp](args)
