"""Visibility vs robustness of embed_spread_spectrum, per image and per setting (bench/results/VISIBILITY-NOTES.md).

    python3 bench/experiments/visibility_sweep.py configs.json [out.json]

configs.json maps a label to embed_spread_spectrum keyword arguments, e.g.
    {"legacy a12": {"alpha": 12.0, "adaptive": false}, "default a12": {"alpha": 12.0}}
Prints, per label: PSNR / RMS / max |delta|, SSIM (luma), the RMS of the mark inside smooth blocks, an exposure proxy (share
of blocks where the realised pattern is more than 1.5x the larger of 1 gray level and the host's own in-band texture -
a rough stand-in for "visible", NOT a perceptual measurement), then how many images still give the ID back after JPEG at
each quality, how many give the text payload back, and the bit error rate of the combined payload."""
import sys, io, json, time
import numpy as np
from PIL import Image
from multiprocessing import Pool

import os
sys.path.insert(0, os.path.abspath("cli"))
sys.path.insert(0, os.path.abspath("bench/experiments"))
import wmcore
from wmcore import wmid
from visibility_corpus import load_corpus
from skimage.metrics import structural_similarity

QUALS = [85, 75, 60, 50, 40, 30]
KEY = 123456

def luma(a):
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]

def jpeg(im, q):
    b = io.BytesIO(); im.save(b, "JPEG", quality=q); b.seek(0)
    return Image.open(b).convert("RGB")

def soft_ber(corrs, bits):
    """BER of the 112-bit period after summing every repeat (phase 0 - the embedder starts at block 0)."""
    period = len(bits)
    reps = len(corrs) // period
    comb = corrs[:reps * period].reshape(reps, period).sum(axis=0)
    return float(np.mean((comb > 0).astype(int) != np.array(bits)))

def one(args):
    name, im, cfg = args
    import random
    wm = wmid.generate(random.Random(7))
    from wmcore.primitives import text_to_bits
    bits = text_to_bits(wm)
    kw = dict(cfg)
    alpha = kw.pop("alpha")
    host = np.asarray(im, dtype=np.float64)
    t = time.time()
    out = wmcore.embed_spread_spectrum(im.convert("RGBA"), wm, KEY, alpha=alpha, **kw).convert("RGB")
    t_emb = time.time() - t
    a = np.asarray(out, dtype=np.float64)
    d = a - host
    mse = float(np.mean(d ** 2))
    res = {"name": name, "psnr": 10 * np.log10(255 ** 2 / mse) if mse > 0 else 99.0, "rms": float(np.sqrt(mse)),
           "max": int(np.abs(d).max()), "t_embed": t_emb}
    yh, yo = luma(host), luma(a)
    res["ssim"] = float(structural_similarity(yh, yo, data_range=255))
    # RMS inside flat blocks (host mid-band energy small) - where the woven pattern shows
    h8, w8 = (yh.shape[0] // 8) * 8, (yh.shape[1] // 8) * 8
    dl = (yo - yh)[:h8, :w8]
    blocks = (yh[:h8, :w8].reshape(h8 // 8, 8, w8 // 8, 8).transpose(0, 2, 1, 3))
    C = wmcore.spread._SS_C
    dct = np.einsum("ij,abjk,kl->abil", C, blocks, C.T)
    E = np.sqrt(np.mean(dct[:, :, wmcore.spread._SS_ROWS, wmcore.spread._SS_COLS] ** 2, axis=-1))
    dbl = dl.reshape(h8 // 8, 8, w8 // 8, 8).transpose(0, 2, 1, 3)
    flat = E < 3.0
    res["flat_frac"] = float(flat.mean())
    res["flat_rms"] = float(np.sqrt(np.mean(dbl[flat] ** 2))) if flat.any() else 0.0
    # exposure proxy: realized pattern RMS per block vs the larger of 1 gray level and the host's own in-band texture
    # (host in-band pixel RMS = 0.5*E). >1.5 means the mark is clearly louder than what could hide it.
    drms = np.sqrt(np.mean(dbl ** 2, axis=(2, 3)))
    exposure = drms / np.maximum(1.0, 0.5 * E)
    res["exposed"] = float(np.mean(exposure > 1.5))
    res["skipped"] = float(np.mean(drms < 0.3))
    # robustness
    for q in [None] + QUALS:
        img = out if q is None else jpeg(out, q)
        corrs = wmcore.spread_spectrum_block_correlations(img, KEY)
        res[f"id_q{q}"] = int(wmcore.find_spread_spectrum_id(corrs) == wm)
        res[f"ber_q{q}"] = soft_ber(corrs, bits)
    # text payload through the plain (header-bootstrapping) decoder
    txt = "@yourhandle"
    out_t = wmcore.embed_spread_spectrum(im.convert("RGBA"), txt, KEY, alpha=alpha, **kw).convert("RGB")
    for q in [None, 75, 60, 50]:
        img = out_t if q is None else jpeg(out_t, q)
        corrs = wmcore.spread_spectrum_block_correlations(img, KEY)
        res[f"tx_q{q}"] = int(wmcore.find_spread_spectrum_payload(corrs) == txt)
    return res

if __name__ == "__main__":
    cfgs = json.load(open(sys.argv[1]))
    corp = load_corpus()
    allres = {}
    with Pool(2) as pool:
        for label, cfg in cfgs.items():
            rs = pool.map(one, [(n, im, cfg) for n, im in corp.items()])
            allres[label] = rs
            n = len(rs)
            m = lambda k: np.mean([r[k] for r in rs])
            line = f"{label:34s} PSNR {m('psnr'):5.1f} (min {min(r['psnr'] for r in rs):4.1f}) RMS {m('rms'):4.2f} max {max(r['max'] for r in rs):3d} SSIM {m('ssim'):.4f} flatRMS {m('flat_rms'):4.2f} exposed {100*m('exposed'):4.1f}% skip {100*m('skipped'):4.1f}% | ID ok "
            line += " ".join(f"q{q}:{sum(r[f'id_q{q}'] for r in rs)}/{n}" for q in [None] + QUALS)
            line += " | TEXT " + " ".join(f"q{q}:{sum(r[f'tx_q{q}'] for r in rs)}/{n}" for q in [None, 75, 60, 50])
            line += " | BER " + " ".join(f"{np.mean([r[f'ber_q{q}'] for r in rs]):.3f}" for q in [None] + QUALS)
            print(line, flush=True)
    if len(sys.argv) > 2:
        json.dump(allres, open(sys.argv[2], "w"))
