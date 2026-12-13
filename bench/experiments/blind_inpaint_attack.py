"""How much of the VISIBLE grid does a blind, classical removal attack erase?

The README said the grid tiled over the whole frame can only be removed by "repainting almost the whole image". The default grid
puts ink on ~7% of the pixels (alpha > 0) and ~5% at alpha >= 40, so the question is what an attacker who knows nothing about the
scheme but "the mark is thin, bright text" can do with ten lines of OpenCV:

    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    th = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))   # thin bright strokes
    mask = cv2.dilate((th > t).astype(np.uint8) * 255, np.ones((3, 3), np.uint8), iterations=2)
    out = cv2.inpaint(img, mask, 5, cv2.INPAINT_TELEA)

Three attacker models, all measured against the TRUE mark mask (alpha >= 40 of the layer that was stamped):
  fixed    one setting (k = 15, t = 12; the black-hat is added for the multiply/overlay modes, which darken instead of lighten);
  best     the best of a small grid of k in (9, 15, 21) x t in (6, 10, 16, 24) as an attacker who looks at the results would pick: among the
            settings that erase the mark, the one that hurts the picture least (an upper bound for this attack);
  oracle   the exact mark mask (dilated 2 px) handed to the same Telea inpaint: no mask detection error at all, so what is left
           is the inpainting itself (a bound for ANY mask-based remover that uses a classical inpaint; a learned inpaint is not tried).

Metrics (luma, 0-255):
  residual  how much of the mark's contrast is left: ((mean Y on the mark pixels - mean Y on a ring around them) in the attacked
            image minus the same in the ORIGINAL) / (the same in the STAMPED image minus the original). 1 = untouched, 0 = gone.
  inpainted share of the picture the attacker repainted.
  damage    PSNR of the attacked picture against the ORIGINAL on pixels farther than 6 px from any mark pixel (the stamped
            picture is identical to the original there, so every dB lost is the attack's collateral damage).
  repair    PSNR against the original on the mark pixels plus a ring around them (how close the repaired area is to the truth).
  clean     residual <= 0.25 and damage >= 30 dB: the mark is gone AND the rest of the picture was not wrecked (fixed, best). For
            the oracle only the residual counts, because its repair PSNR on textured pictures is ~20 dB for any classical inpaint
            without being obviously visible. 30 dB is a rule of thumb, not a perceptual measure: look at the --save-dir output.

    python3 bench/experiments/blind_inpaint_attack.py                 # all hosts, all configs
    python3 bench/experiments/blind_inpaint_attack.py --hosts demo,astronaut --save-dir /tmp/attack   # + PNGs of stamped / attacked / diff
"""

import argparse
import os
import sys

import cv2
import numpy as np
from PIL import Image

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(ROOT, "cli"))
import wmcore  # noqa: E402

TEXT = "@yourhandle"
SEED = 7
MAX_W = 960

# (name, create_watermark_layer kwargs, blend, ink, adaptive)
CONFIGS = {
    "default (CLI)":      (dict(), "alpha", 0.32, False),
    "no jitter (web)":    (dict(jitter_pos=0, jitter_opacity=0, jitter_angle=0), "alpha", 0.32, False),
    "multiply":           (dict(), "multiply", 0.32, False),
    "overlay":            (dict(), "overlay", 0.32, False),
    "adaptive":           (dict(), "alpha", 0.32, True),
    "spacing 150":        (dict(spacing=150), "alpha", 0.32, False),
    "opacity 160":        (dict(opacity=160), "alpha", 0.32, False),
    "font 72 + spacing 330": (dict(font_size=72, spacing=330), "alpha", 0.32, False),
}


def hosts():
    out = {"demo": Image.open(os.path.join(ROOT, "docs", "img", "demo-before.jpg")).convert("RGB")}
    try:
        from skimage import data
        for name in ("astronaut", "chelsea", "coffee", "rocket", "camera", "moon", "brick", "grass", "gravel", "hubble_deep_field", "retina"):
            try:
                a = np.asarray(getattr(data, name)())
            except Exception:                                   # noqa: BLE001 - not bundled in this scikit-image build
                continue
            out[name] = Image.fromarray(a.astype(np.uint8)).convert("RGB")
    except ImportError:
        print("(scikit-image not installed: the demo picture only)")
    for k, im in out.items():
        if im.width > MAX_W:
            out[k] = im.resize((MAX_W, round(im.height * MAX_W / im.width)), Image.LANCZOS)
    return out


def stamp(img, cfg):
    kw, blend, ink, adaptive = cfg
    sens = wmcore.compute_sensitivity_map(np.asarray(img)) if adaptive else None
    layer = wmcore.create_watermark_layer(img.size, TEXT, seed=SEED, sensitivity_map=sens, **kw)
    ink_map = wmcore.build_ink_map(ink, sens, 0.6, blend)
    out = wmcore.composite(img.convert("RGBA"), layer, mode=blend, ink=ink_map).convert("RGB")
    return out, np.asarray(layer)[..., 3] >= 40


def luma(a):
    return cv2.cvtColor(np.asarray(a), cv2.COLOR_RGB2GRAY).astype(np.float32)


def blind_mask(rgb, k, t, both):
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    se = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
    m = cv2.morphologyEx(g, cv2.MORPH_TOPHAT, se) > t
    if both:
        m |= cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, se) > t
    return cv2.dilate(m.astype(np.uint8) * 255, np.ones((3, 3), np.uint8), iterations=2)


def attack(rgb, mask):
    return cv2.inpaint(rgb, mask, 5, cv2.INPAINT_TELEA)


class Scorer:
    def __init__(self, orig, stamped, M):
        self.orig, self.M = luma(orig), M
        near = cv2.dilate(M.astype(np.uint8), np.ones((13, 13), np.uint8)).astype(bool)
        inner = cv2.dilate(M.astype(np.uint8), np.ones((3, 3), np.uint8)).astype(bool)
        self.ring = near & ~inner
        self.far = ~near
        self.near = near
        self.c_orig = self.contrast(self.orig)
        self.c_stamped = self.contrast(luma(stamped))
        self.orig_rgb = np.asarray(orig).astype(np.float32)

    def contrast(self, y):
        return float(y[self.M].mean() - y[self.ring].mean())

    def residual(self, attacked):
        den = self.c_stamped - self.c_orig
        return float("nan") if abs(den) < 3.0 else (self.contrast(luma(attacked)) - self.c_orig) / den       # < 3 levels of mark contrast: not measurable

    def _psnr(self, attacked, region):
        d = (attacked.astype(np.float32) - self.orig_rgb)[region]
        mse = float(np.mean(d * d))
        return 99.0 if mse < 1e-9 else float(10 * np.log10(255.0 ** 2 / mse))

    def damage_psnr(self, attacked):
        return self._psnr(attacked, self.far)

    def repair_psnr(self, attacked):
        return self._psnr(attacked, ~self.far)


def run_one(img, cfg, ks, ts):
    stamped, M = stamp(img, cfg)
    rgb = np.asarray(stamped)
    both = cfg[1] != "alpha"
    sc = Scorer(img, stamped, M)
    res = {}
    # fixed
    m = blind_mask(rgb, 15, 12, both)
    a = attack(rgb, m)
    res["fixed"] = (sc.residual(a), float((m > 0).mean()), sc.damage_psnr(a), a, stamped, sc.repair_psnr(a))
    # best of a grid, as an attacker who looks at each result would choose: among the settings that erase the mark (residual <= 0.25) the
    # one that hurts the picture least; if none erases it, the one that erases most
    cands = []
    for k in ks:
        for t in ts:
            m = blind_mask(rgb, k, t, both)
            a = attack(rgb, m)
            cands.append((sc.residual(a), float((m > 0).mean()), sc.damage_psnr(a), a, stamped, sc.repair_psnr(a)))
    erasing = [c for c in cands if c[0] <= 0.25]
    res["best"] = max(erasing, key=lambda c: c[2]) if erasing else min(cands, key=lambda c: abs(c[0]))
    # oracle mask
    m = cv2.dilate(M.astype(np.uint8) * 255, np.ones((3, 3), np.uint8), iterations=2)
    a = attack(rgb, m)
    res["oracle"] = (sc.residual(a), float((m > 0).mean()), sc.damage_psnr(a), a, stamped, sc.repair_psnr(a))
    res["_stats"] = (float(M.mean()), sc.c_stamped - sc.c_orig)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", default="", help="comma list of host names (default: all)")
    ap.add_argument("--configs", default="", help="comma list of config names (default: all)")
    ap.add_argument("--save-dir", default="", help="write stamped / attacked / residual PNGs here")
    args = ap.parse_args()
    H = hosts()
    names = [h for h in (args.hosts.split(",") if args.hosts else H) if h in H]
    cfgs = [c for c in (args.configs.split(",") if args.configs else CONFIGS) if c in CONFIGS]
    ks, ts = (9, 15, 21), (6, 10, 16, 24)
    print(f"{len(names)} hosts x {len(cfgs)} configs; residual = share of the mark's contrast left (1 = untouched, 0 = gone), "
          "damage = PSNR dB against the original away from the mark\n")
    table = {}
    for cname in cfgs:
        print(f"== {cname}", flush=True)
        print(f"  {'host':18s} {'mark px':>7s} | {'fixed res':>9s} {'inpt%':>6s} {'dmg':>5s} {'rep':>5s} | {'best res':>8s} {'inpt%':>6s} {'dmg':>5s} {'rep':>5s} | {'oracle res':>10s} {'rep':>5s}")
        for hname in names:
            r = run_one(H[hname], CONFIGS[cname], ks, ts)
            table[(cname, hname)] = r
            f, b, o = r["fixed"], r["best"], r["oracle"]
            print(f"  {hname:18s} {r['_stats'][0]:7.1%} | {f[0]:9.2f} {f[1]:6.1%} {f[2]:5.1f} {f[5]:5.1f} | {b[0]:8.2f} {b[1]:6.1%} {b[2]:5.1f} {b[5]:5.1f} | {o[0]:10.2f} {o[5]:5.1f}", flush=True)
            if args.save_dir:
                os.makedirs(args.save_dir, exist_ok=True)
                tag = f"{cname.split(' (')[0].replace(' ', '_').replace(',', '')}_{hname}"
                f[4].save(os.path.join(args.save_dir, f"{tag}_stamped.png"))
                Image.fromarray(f[3]).save(os.path.join(args.save_dir, f"{tag}_fixed.png"))
                Image.fromarray(b[3]).save(os.path.join(args.save_dir, f"{tag}_best.png"))
                Image.fromarray(o[3]).save(os.path.join(args.save_dir, f"{tag}_oracle.png"))
        print()
    print("== summary over hosts: median residual (lower = the mark is more erased); 'clean' = mark gone (residual <= 0.25) AND the rest of the "
          "picture kept (damage >= 30 dB); for the oracle 'gone' only")
    print(f"  {'config':22s} {'fixed res':>9s} {'clean':>7s} {'inpt%':>6s} | {'best res':>8s} {'clean':>7s} {'inpt%':>6s} | {'oracle res':>10s} {'gone':>7s} {'repair dB':>9s}")
    for cname in cfgs:
        def med(kind, i=0):
            return float(np.nanmedian([table[(cname, h)][kind][i] for h in names]))

        def clean(kind, need_damage=True):
            return sum(1 for h in names if table[(cname, h)][kind][0] <= 0.25 and (not need_damage or table[(cname, h)][kind][2] >= 30))
        n = len(names)
        print(f"  {cname:22s} {med('fixed'):9.2f} {clean('fixed'):4d}/{n:<2d} {med('fixed', 1):6.0%} | {med('best'):8.2f} {clean('best'):4d}/{n:<2d} {med('best', 1):6.0%} | "
              f"{med('oracle'):10.2f} {clean('oracle', False):4d}/{n:<2d} {med('oracle', 5):9.1f}")


if __name__ == "__main__":
    main()
