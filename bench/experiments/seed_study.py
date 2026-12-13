"""What the spread-spectrum --ss-seed is and is not, and what it would cost to make it a key (bench/results/SEED-NOTES.md)

    python3 bench/experiments/seed_study.py distinct         # how many different sequences can a 32-bit seed pick?
    python3 bench/experiments/seed_study.py leak             # how often does a WRONG seed still read the real ID?
    python3 bench/experiments/seed_study.py ledger           # what does a ledger full of seeds cost `extract`?
    python3 bench/experiments/seed_study.py keyed            # a per-block keyed sequence: what it buys, what it breaks
    python3 bench/experiments/seed_study.py attacks          # does a wrong seed still read the ID after JPEG / resize?
    python3 bench/experiments/seed_study.py keyed-attacks    # the keyed prototype under JPEG / resize, next to the shared design
    python3 bench/experiments/seed_study.py all [--quick]

    options: --wrong N      wrong seeds per picture (default 1200 for `leak`, 400 for `attacks`)
             --scale 1|2    only the native size or only the 2x upscale (`attacks`)
             --max-blocks N skip pictures with more blocks in `keyed-attacks` (default 20,000)
             --images DIR   use your own pictures (jpg/png/webp/tif, first 8, native size) instead of the bundled ones -
                            the way to measure phone photos; HEIC needs pillow-heif to be opened first

Needs scikit-image for the real photos (pip install scikit-image): astronaut, chelsea, coffee, rocket, each as is and at 2x
(0.2-0.3 MP and 0.9-1.1 MP). `attacks` and `keyed-attacks` also use, when installed (pip install scikit-learn pooch): china and
flower (scikit-learn's two camera photos), scipy's raccoon, and scikit-image's Hubble deep field and retina images. About 4 minutes
for `distinct`, `leak`, `ledger`, `keyed`; `attacks` is several more (use --scale and --wrong to cut it).

`keyed` is a throw-away prototype, not a proposal: it embeds with a sequence drawn per block from (key, row, column) - the
design wmcore/spread.py says an earlier version used and dropped because it could not read a cropped picture - at the same
strength as the shared-sequence embedder (adaptive=False, alpha 12), and reads it back with the key, with wrong keys, and from a
block-aligned crop with and without being told where the crop sits.
"""
import io
import os
import sys
import tempfile
import time

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "cli"))
import wmapp  # noqa: E402
import wmcore  # noqa: E402
from wmcore import spread, wmid  # noqa: E402

KEY0 = 20261113
ALPHA = 12.0
QUICK = "--quick" in sys.argv


def _opt(name, default=None, cast=str):
    if name in sys.argv:
        return cast(sys.argv[sys.argv.index(name) + 1])
    return default


IMAGES_DIR = _opt("--images")
ONLY_SCALE = _opt("--scale", None, int)


def photos(scales=(1, 2)):
    from skimage import data
    sources = {"astronaut": data.astronaut(), "chelsea": data.chelsea(), "coffee": data.coffee(), "rocket": data.rocket()}
    for scale in scales:
        for name, arr in sources.items():
            img = Image.fromarray(arr).convert("RGB")
            if scale > 1:
                img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
            yield name, scale, img


def more_photos(scales):
    """The four above plus whatever else is installed: the extra real pictures `attacks` uses (camera photos first)."""
    yield from photos(scales)
    extras = []
    try:
        from sklearn.datasets import load_sample_images
        ds = load_sample_images()
        extras += [(os.path.basename(f).split(".")[0], Image.fromarray(a)) for f, a in zip(ds.filenames, ds.images)]
    except Exception:
        print("   (scikit-learn not installed: china and flower skipped)")
    try:
        import scipy.datasets as sd
        extras.append(("raccoon", Image.fromarray(sd.face())))
    except Exception:
        print("   (scipy.datasets.face needs pooch and network: raccoon skipped)")
    try:
        from skimage import data
        extras += [("hubble", Image.fromarray(data.hubble_deep_field())), ("retina", Image.fromarray(data.retina()))]
    except Exception:
        print("   (skimage Hubble / retina need network: skipped)")
    for scale in scales:
        for name, img in extras:
            img = img.convert("RGB")
            if scale > 1:
                img = img.resize((img.width * scale, img.height * scale), Image.LANCZOS)
            yield name, scale, img


def user_photos(directory, limit=8):
    names = sorted(f for f in os.listdir(directory) if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff")))
    for f in names[:limit]:
        yield os.path.splitext(f)[0], 1, Image.open(os.path.join(directory, f)).convert("RGB")


def chosen_photos(scales=(1, 2)):
    if IMAGES_DIR:
        return user_photos(IMAGES_DIR)
    return more_photos((ONLY_SCALE,) if ONLY_SCALE else scales)


def attacked(img, attack):
    """`img` (PIL RGB, the marked picture) after `attack`, at its original size. A resize is undone with the same filter so the
    block grid is back where the reader expects it: this measures what the attack does to the mark, not the reader's search."""
    kind, value = attack
    if kind == "none":
        return img
    if kind == "jpeg":
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=value)
        return Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    if kind == "resize":
        w, h = img.size
        return img.resize((int(w * value), int(h * value)), Image.BICUBIC).resize((w, h), Image.BICUBIC)
    raise ValueError(attack)


ATTACKS = [("lossless", ("none", 0)), ("JPEG 90", ("jpeg", 90)), ("JPEG 75", ("jpeg", 75)), ("JPEG 50", ("jpeg", 50)),
           ("resize 0.8", ("resize", 0.8)), ("resize 0.5", ("resize", 0.5))]


def pn(key):
    return tuple(spread._ss_pn_vector(key, len(spread.SS_COEFF_POSITIONS)).astype(int))


# --------------------------------------------------------------------------------------------------------- distinct
def section_distinct():
    print("== how many different spreading sequences can a 32-bit seed pick? (the sequence is 16 signs: at most 2^16 = 65,536)")
    rng = np.random.default_rng(0)
    for label, keys in (("200,000 consecutive seeds", range(200_000)), ("200,000 random 32-bit seeds", rng.integers(0, 2 ** 32, 200_000))):
        print(f"   {label}: {len({pn(int(k)) for k in keys}):,} distinct sequences")
    # inner products of two random sequences: 0 for C(16,8)/2^16 of the pairs, and the rest split evenly by sign
    a = np.array(pn(KEY0))
    overlaps = np.array([int(a @ np.array(pn(int(k)))) for k in rng.integers(0, 2 ** 32, 20_000)])
    print(f"   inner product with a fixed sequence over 20,000 random seeds: > 0 {np.mean(overlaps > 0):.1%}, "
          f"= 0 {np.mean(overlaps == 0):.1%}, < 0 {np.mean(overlaps < 0):.1%}   (theory: 40.2% / 19.6% / 40.2%)")


# ------------------------------------------------------------------------------------------------------------- leak
def section_leak():
    n_wrong = _opt("--wrong", 300 if QUICK else 1200, int)
    print(f"== how often does a random WRONG seed still read the real ID? ({n_wrong} wrong seeds per picture, intact lossless copy,"
          f" shared-sequence design, default adaptive strength)")
    rng = np.random.default_rng(1)
    print(f"{'picture':>10s} {'scale':>5s} {'size':>10s} {'blocks':>7s}   wrong seeds that read the real ID")
    for name, scale, img in (user_photos(IMAGES_DIR) if IMAGES_DIR else photos()):
        wm = wmid.generate()
        marked = wmcore.embed_spread_spectrum(img.convert("RGBA"), wm, KEY0, alpha=wmcore.DEFAULT_SS_ALPHA).convert("RGB")
        wrong = [int(k) for k in rng.integers(0, 2 ** 32, n_wrong) if int(k) != KEY0]
        ok = sum(spread.find_spread_spectrum_id(c) == wm for _, c in spread.spread_spectrum_block_correlations_multi(marked, wrong))
        w, h = img.size
        print(f"{name:>10s} {scale:>4d}x {w:>4d}x{h:<4d} {(w // 8) * (h // 8):>7d}   {ok:>4d}/{len(wrong)} = {100 * ok / len(wrong):5.1f}%")


# ----------------------------------------------------------------------------------------------------------- ledger
def section_ledger():
    print("== what does a ledger full of seeds cost `extract` (ledger only, no --ss-seed)? 1200x800 picture, ID in a spread mark")
    from skimage import data
    base = Image.fromarray(data.coffee()).convert("RGB").resize((1200, 800), Image.LANCZOS)
    tmp = tempfile.mkdtemp()
    src, marked, plain = f"{tmp}/in.png", f"{tmp}/marked.png", f"{tmp}/plain.png"
    base.save(src)
    base.save(plain)
    sizes = (1, 10, 100) if QUICK else (1, 10, 100, 500)
    print(f"{'seeds in ledger':>16s}  {'ID read, its seed newest':>26s}  {'ID read, its seed oldest':>26s}  {'unmarked picture (all tried)':>30s}")
    rng = np.random.default_rng(2)

    def build(n, true_is_oldest):
        led = f"{tmp}/ledger-{n}-{true_is_oldest}.sqlite3"
        L = wmapp.Ledger(led)

        def others():
            for k in rng.integers(1, 2 ** 31, n - 1):
                L.reserve(kind="image", input_path=src, spec_dict={}, invisible_mode="spread", ss_seed=int(k), ss_alpha=ALPHA)

        def stamp():
            return wmapp.watermark(src, marked, text="x", stamp_id=True, ledger=led, invisible=True, invisible_mode="spread", ss_seed=KEY0)

        if true_is_oldest:
            r = stamp(); time.sleep(1.1); others()
        else:
            others(); time.sleep(1.1); r = stamp()
        return led, r.wm_id

    for n in sizes:
        cells = []
        for oldest in (False, True):
            led, wm = build(n, oldest)
            t = time.perf_counter(); res = wmapp.extract(marked, ledger=led); dt = time.perf_counter() - t
            cells.append(f"{dt:5.1f} s  ({'ok' if res.wm_id == wm else 'MISSED'})")
        t = time.perf_counter(); res = wmapp.extract(plain, ledger=led); dt = time.perf_counter() - t
        cells.append(f"{dt:5.1f} s  (found={res.found})")
        print(f"{n:>16d}  {cells[0]:>26s}  {cells[1]:>26s}  {cells[2]:>30s}")


# ------------------------------------------------------------------------------------------------------------ keyed
def _mix(x):
    with np.errstate(over="ignore"):
        x = x + np.uint64(0x9E3779B97F4A7C15)
        x = (x ^ (x >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        x = (x ^ (x >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        return x ^ (x >> np.uint64(31))


def keyed_signs(key, rows, cols):
    """+-1 signs for the 16 band coefficients of the blocks at ABSOLUTE block rows `rows` x columns `cols`: shape (R, C, 16)."""
    with np.errstate(over="ignore"):
        h = (np.uint64(key) * np.uint64(0x2545F4914F6CDD1D)
             + rows.astype(np.uint64)[:, None, None] * np.uint64(0x9E3779B97F4A7C15)
             + cols.astype(np.uint64)[None, :, None] * np.uint64(0xC2B2AE3D27D4EB4F)
             + np.arange(16, dtype=np.uint64)[None, None, :] * np.uint64(0x165667B19E3779F9))
    return np.where((_mix(h) >> np.uint64(63)) == 1, 1.0, -1.0)


def embed_keyed(rgb, wm, key, alpha):
    h, w = rgb.shape[:2]
    bh, bw = h // 8, w // 8
    sign = spread._payload_sign_grid(wm, bh, bw)
    pat = keyed_signs(key, np.arange(bh), np.arange(bw)) @ spread._SS_BASIS                  # (bh, bw, 64) pixel patterns
    delta = (alpha * sign[..., None] * pat).reshape(bh, bw, 8, 8).transpose(0, 2, 1, 3).reshape(bh * 8, bw * 8)
    out = rgb.astype(np.int16)
    out[: bh * 8, : bw * 8] += np.floor(delta + 0.5).astype(np.int16)[..., None]
    return np.clip(out, 0, 255).astype(np.uint8)


def decode_keyed(rgb, wm, key, orig_bw, offset=(0, 0)):
    """Bit error rate of the payload bits read with `key`, assuming the picture's block (0, 0) is the original's block
    `offset` and that the original was `orig_bw` blocks wide (what a decoder has to be told or to search for)."""
    bh, bw = rgb.shape[0] // 8, rgb.shape[1] // 8
    coeffs = spread._band_coefficients(rgb).reshape(bh, bw, -1)
    rows, cols = np.arange(bh) + offset[0], np.arange(bw) + offset[1]
    corr = (coeffs * keyed_signs(key, rows, cols)).sum(-1)
    bits = wmcore.text_to_bits(wm)
    index = ((rows[:, None] * orig_bw + cols[None, :]) % len(bits)).ravel()
    acc = np.bincount(index, weights=corr.ravel(), minlength=len(bits))
    return float(np.mean((acc > 0) != (np.array(bits) > 0)))


def section_keyed():
    n_wrong = 100 if QUICK else 300
    print(f"== a per-block keyed sequence vs the shared one, same strength (alpha {ALPHA:g}, flat), ~1 MP pictures, {n_wrong} wrong keys each")
    print("   crop = 40 rows off the top and 56 columns off the left (block-aligned); 'told' = the reader is given the crop's offset and "
          "the original width")
    rng = np.random.default_rng(3)
    hdr = (f"{'picture':>10s} {'blocks':>6s} | {'shared: right':>13s} {'wrong key reads':>15s} {'after crop':>11s} | "
           f"{'keyed: right':>12s} {'wrong key reads':>15s} {'mean wrong BER':>14s} {'crop, not told':>14s} {'crop, told':>10s}")
    print(hdr)
    tmp = tempfile.mkdtemp()
    for name, scale, img in photos(scales=(2,)):
        w, h = img.size
        bh, bw = h // 8, w // 8
        wm = wmid.generate()
        rgba = img.convert("RGBA")
        # shared sequence (the project's design)
        shared = wmcore.embed_spread_spectrum(rgba, wm, KEY0, alpha=ALPHA, adaptive=False).convert("RGB")
        wrong = [int(k) for k in rng.integers(0, 2 ** 32, n_wrong) if int(k) != KEY0]
        s_right = spread.find_spread_spectrum_id(spread.spread_spectrum_block_correlations(shared, KEY0)) == wm
        s_wrong = sum(spread.find_spread_spectrum_id(c) == wm for _, c in spread.spread_spectrum_block_correlations_multi(shared, wrong))
        crop_path = f"{tmp}/{name}-shared-crop.png"
        Image.fromarray(np.asarray(shared)[40:, 56:]).save(crop_path)
        s_crop = wmapp.extract(crop_path, ss_seed=KEY0, mode="spread")
        s_crop_ok = s_crop.found and wm in (s_crop.wm_id, s_crop.text)
        # keyed per block
        rgb = np.asarray(img, dtype=np.uint8)
        keyed = embed_keyed(rgb, wm, KEY0, ALPHA)
        k_right = decode_keyed(keyed, wm, KEY0, bw)
        bers = np.array([decode_keyed(keyed, wm, k, bw) for k in wrong])
        cropped = keyed[40:, 56:]
        k_naive = decode_keyed(cropped, wm, KEY0, bw)                         # the reader assumes block (0, 0)
        k_told = decode_keyed(cropped, wm, KEY0, bw, offset=(5, 7))
        print(f"{name:>10s} {bh * bw:>6d} | {'reads ID' if s_right else 'FAILS':>13s} {100 * s_wrong / len(wrong):>14.1f}% "
              f"{'reads ID' if s_crop_ok else 'FAILS':>11s} | {k_right:>12.3f} {100 * np.mean(bers == 0):>14.1f}% {bers.mean():>14.3f} "
              f"{k_naive:>14.3f} {k_told:>10.3f}")
    print("   (BER = share of the payload's bits read wrong; 0.000 = the ID is read, ~0.5 = nothing is read)")
    t = time.perf_counter()
    for _ in range(3):
        decode_keyed(cropped, wm, KEY0, bw, offset=(5, 7))
    per = (time.perf_counter() - t) / 3
    print(f"   a keyed reader that is not told where a crop sits has to try every offset (and the original's width): {bh * bw:,} "
          f"offsets for this {w}x{h} picture at {1000 * per:.0f} ms each = {bh * bw * per / 60:.0f} min, with the width known")


def section_attacks():
    n_wrong = _opt("--wrong", 150 if QUICK else 400, int)
    print(f"== does a random WRONG seed still read the real ID after JPEG / resize? ({n_wrong} wrong seeds per cell; shared-sequence "
          f"design, default adaptive strength; a resize is undone before reading)")
    print("   each cell: right seed reads the ID (yes/NO)  /  share of wrong seeds that read it")
    rng = np.random.default_rng(4)
    print(f"{'picture':>10s} {'x':>2s} {'size':>10s} {'blocks':>6s} | " + " | ".join(f"{name:^14s}" for name, _ in ATTACKS))
    totals = {name: [0, 0, 0, 0] for name, _ in ATTACKS}          # right ok, right n, wrong reads, wrong n
    for name, scale, img in chosen_photos():
        wm = wmid.generate()
        marked = wmcore.embed_spread_spectrum(img.convert("RGBA"), wm, KEY0, alpha=wmcore.DEFAULT_SS_ALPHA).convert("RGB")
        wrong = [int(k) for k in rng.integers(0, 2 ** 32, n_wrong) if int(k) != KEY0]
        cells = []
        for label, attack in ATTACKS:
            got = dict(spread.spread_spectrum_block_correlations_multi(attacked(marked, attack), [KEY0] + wrong))
            right = spread.find_spread_spectrum_id(got[KEY0]) == wm
            leaked = sum(spread.find_spread_spectrum_id(got[k]) == wm for k in wrong)
            cells.append(f"{'yes' if right else 'NO ':>3s} / {100 * leaked / len(wrong):4.1f}%")
            t = totals[label]; t[0] += right; t[1] += 1; t[2] += leaked; t[3] += len(wrong)
        w, h = img.size
        print(f"{name:>10s} {scale:>2d} {w:>4d}x{h:<5d} {(w // 8) * (h // 8):>6d} | " + " | ".join(f"{c:^14s}" for c in cells), flush=True)
    print(f"{'ALL':>10s} {'':>2s} {'':>10s} {'':>6s} | " + " | ".join(
        f"{totals[n][0]:>2d}/{totals[n][1]:<2d} / {100 * totals[n][2] / max(totals[n][3], 1):4.1f}%".center(14) for n, _ in ATTACKS))


def section_keyed_attacks():
    n_wrong = _opt("--wrong", 100 if QUICK else 200, int)
    print(f"== the keyed prototype under JPEG / resize, next to the shared design (flat alpha {ALPHA:g}, {n_wrong} wrong keys)")
    print("   each cell: shared design right key reads (yes/NO) / keyed right-key BER / keyed mean wrong-key BER   (0.000 = read, ~0.5 = nothing)")
    rng = np.random.default_rng(5)
    print(f"{'picture':>10s} {'x':>2s} {'blocks':>6s} | " + " | ".join(f"{name:^24s}" for name, _ in ATTACKS))
    max_blocks = _opt("--max-blocks", 20_000, int)         # the prototype is not written for speed
    for name, scale, img in chosen_photos(scales=(2,)):
        w, h = img.size
        bh, bw = h // 8, w // 8
        if bh * bw > max_blocks:
            print(f"{name:>10s} {scale:>2d} {bh * bw:>6d} | skipped: more than {max_blocks:,} blocks (--max-blocks)")
            continue
        wm = wmid.generate()
        shared = wmcore.embed_spread_spectrum(img.convert("RGBA"), wm, KEY0, alpha=ALPHA, adaptive=False).convert("RGB")
        keyed = Image.fromarray(embed_keyed(np.asarray(img, dtype=np.uint8), wm, KEY0, ALPHA))
        wrong = [int(k) for k in rng.integers(0, 2 ** 32, n_wrong) if int(k) != KEY0]
        cells = []
        for label, attack in ATTACKS:
            s_ok = spread.find_spread_spectrum_id(spread.spread_spectrum_block_correlations(attacked(shared, attack), KEY0)) == wm
            kimg = np.asarray(attacked(keyed, attack))
            k_right = decode_keyed(kimg, wm, KEY0, bw)
            k_wrong = float(np.mean([decode_keyed(kimg, wm, k, bw) for k in wrong]))
            cells.append(f"{'yes' if s_ok else 'NO ':>3s} / {k_right:5.3f} / {k_wrong:5.3f}")
        print(f"{name:>10s} {scale:>2d} {bh * bw:>6d} | " + " | ".join(f"{c:^24s}" for c in cells), flush=True)


SECTIONS = {"distinct": section_distinct, "leak": section_leak, "ledger": section_ledger, "keyed": section_keyed,
            "attacks": section_attacks, "keyed-attacks": section_keyed_attacks}

if __name__ == "__main__":
    value_options = {"--wrong", "--scale", "--images", "--max-blocks"}
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] not in value_options] or ["all"]
    for name in (SECTIONS if args[0] == "all" else args):
        SECTIONS[name]()
        print()
