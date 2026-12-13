"""How often does the LSB reader report a payload on a picture that was never stamped? (bench/results/LSB-JUNK-NOTES.md)

    python3 bench/experiments/lsb_junk.py            # needs scikit-image (pip install scikit-image); ~1-2 min on 2 CPUs

Never-stamped test pictures are scikit-image's bundled samples, each as is, resized 0.8, rotated 2 degrees (black corners),
round-tripped through JPEG 90, and cropped. The reader under test is the project's own wmcore.invisible._find_payload; the
other rows re-implement the earlier rules next to it so one run shows which guard removes which junk:

    A  the reader as it was (no printable check, a lone candidate is returned when nothing is confirmed)
    B  + printable check only (the "one-line" fix)
    C  second copy must match, no printable check, no fallback
    D  printable check + second copy compared by PAYLOAD only (the old corroboration), no fallback
    G  printable check + second copy compared WHOLE (header and payload), no fallback  == what the project does now

The last section writes a one-character to 300-character payload on 8 of the pictures and reads it back as is, with the top 10
rows cropped, the bottom 80% cropped and the top rows painted over, to show those reads are unchanged.
"""
import io
import os
import sys

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "cli"))
import wmcore  # noqa: E402
from wmcore import invisible  # noqa: E402
from wmcore.spread import _printable_payload  # noqa: E402

import io
import numpy as np
from PIL import Image

NAMES = ["astronaut", "brick", "camera", "cat", "cell", "chelsea", "clock", "coffee", "coins", "colorwheel", "grass", "gravel",
         "horse", "hubble_deep_field", "immunohistochemistry", "logo", "microaneurysms", "moon", "motorcycle_left", "page",
         "retina", "rocket", "text", "checkerboard", "binary_blobs", "eagle", "stereo_motorcycle", "lily", "human_mitosis",
         "skin", "vortex", "kidney", "lfw_subset", "cells3d"]

def _load(name):
    from skimage import data
    try:
        arr = np.asarray(getattr(data, name)())
    except Exception:
        return None
    if arr.ndim == 4 or arr.ndim > 3:
        return None
    if arr.dtype == bool:
        arr = arr.astype(np.uint8) * 255
    if arr.dtype != np.uint8:
        a = arr.astype(np.float64)
        a = (a - a.min()) / max(1e-9, a.max() - a.min()) * 255
        arr = a.astype(np.uint8)
    if arr.ndim == 2:
        arr = np.stack([arr] * 3, -1)
    return Image.fromarray(arr[..., :3], "RGB")

def load_base(max_side=1280):
    out = {}
    for n in NAMES:
        im = _load(n)
        if im is None or min(im.size) < 64:
            continue
        s = max(im.size)
        if s > max_side:
            k = max_side / s; im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        out[n] = im
    return out

def variants(im):
    v = {"asis": im}
    v["resize0.8"] = im.resize((max(64, round(im.width * 0.8)), max(64, round(im.height * 0.8))), Image.BICUBIC)
    v["rot2"] = im.rotate(2, resample=Image.BICUBIC, expand=False, fillcolor=(0, 0, 0))
    b = io.BytesIO(); im.save(b, "JPEG", quality=90); b.seek(0); v["jpeg90"] = Image.open(b).convert("RGB")
    w, h = im.size
    v["crop"] = im.crop((w // 10, h // 10, w - w // 8, h - h // 7))
    return v


def _decode(bits, off, length, n, printable):
    s, e = off + 32, off + 32 + length * 8
    if e > n:
        return None
    try:
        t = np.packbits(np.asarray(bits[s:e], dtype=np.uint8)).tobytes().decode("utf-8")
    except UnicodeDecodeError:
        return None
    return t if (not printable or _printable_payload(t)) else None


def scan(bits, printable, fallback, second_copy):
    """second_copy: "payload" = the neighbour's payload decodes to the same text; "whole" = header and payload identical."""
    n = len(bits)
    lengths = sliding_window_view(np.asarray(bits, dtype=np.uint32), 32) @ (1 << np.arange(31, -1, -1)).astype(np.uint32)
    first = None
    for off in np.flatnonzero((lengths > 0) & (lengths <= 10_000)):
        off, L = int(off), int(lengths[off])
        t = _decode(bits, off, L, n, printable)
        if t is None:
            continue
        if first is None and fallback:
            first = t
        per = 32 + 8 * L
        if second_copy == "whole":
            if off + 2 * per <= n and np.array_equal(bits[off:off + per], bits[off + per:off + 2 * per]):
                return t
            if off - per >= 0 and np.array_equal(bits[off - per:off], bits[off:off + per]):
                return t
        else:
            if off + per + 32 <= n and _decode(bits, off + per, L, n, printable) == t:
                return t
            if off - per >= 0 and _decode(bits, off - per, L, n, printable) == t:
                return t
    return first


RULES = {"A as it was": (False, True, "payload"), "B + printable only": (True, True, "payload"),
         "C copy only": (False, False, "whole"), "D printable + payload-only copy, no fallback": (True, False, "payload"),
         "G printable + whole copy, no fallback (now)": (True, False, "whole")}


def main():
    base = load_base()
    hits = {k: {} for k in RULES}
    total = {}
    now = {}
    for name, im in base.items():
        for vn, v in variants(im).items():
            bits = np.asarray(v.convert("RGB"), dtype=np.uint8)[..., 0].reshape(-1) & 1
            total[vn] = total.get(vn, 0) + 1
            for k, rule in RULES.items():
                if scan(bits, *rule) is not None:
                    hits[k][vn] = hits[k].get(vn, 0) + 1
            if invisible._find_payload(bits) is not None:
                now[vn] = now.get(vn, 0) + 1
    n = sum(total.values())
    print(f"{len(base)} never-stamped pictures x {len(total)} states = {n} files")
    for k in RULES:
        h = sum(hits[k].values())
        print(f"  {k:48s} {h:3d}/{n} ({100 * h / n:4.1f}%)  " + " ".join(f"{v}:{hits[k].get(v, 0)}" for v in total))
    h = sum(now.values())
    print(f"  {'wmcore.invisible._find_payload (project)':48s} {h:3d}/{n} ({100 * h / n:4.1f}%)")

    print("\nstamped pictures, payloads read back (of 8 pictures each):")
    pays = {"1 char": "@", "11 chars": "@yourhandle", "ID shape": "K7M2-QX9TA", "Vietnamese": "Bản quyền © Kiobh 2026",
            "300 chars+tab/newline": ("dòng một\tcột\n" * 25)[:300]}
    scen = {"as is": lambda a: a, "top 10 rows cropped": lambda a: a[10:], "bottom 80% cropped": lambda a: a[:max(1, a.shape[0] // 5)],
            "top 10 rows painted": lambda a: np.concatenate([np.full((10,) + a.shape[1:], 10, np.uint8), a[10:]])}
    names = [n_ for n_ in ("astronaut", "camera", "coffee", "chelsea", "page", "cat", "rocket", "moon") if n_ in base]
    for pk, text in pays.items():
        row = []
        for sk, f in scen.items():
            ok = 0
            for n_ in names:
                a = np.asarray(wmcore.embed_invisible(base[n_].convert("RGBA"), text).convert("RGB"), dtype=np.uint8)
                ok += invisible._find_payload(np.ascontiguousarray(f(a)[..., 0]).reshape(-1) & 1) == text
            row.append(f"{sk}: {ok}/{len(names)}")
        print(f"  {pk:22s} " + "   ".join(row))


if __name__ == "__main__":
    main()
