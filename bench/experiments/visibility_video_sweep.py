"""H.264 robustness vs visibility of the per-frame mark (bench/results/VISIBILITY-NOTES.md, section 4).

    python3 bench/experiments/visibility_video_sweep.py <pink|photo> <crf> [n_frames] [config-name-filter]

A 640x480 pan over a pink-noise field or over a real photo, marked frame by frame, encoded with libx264 (preset veryfast),
read back with the ID decoder. Needs ffmpeg with libx264, OpenCV and scikit-image."""
import os, sys, subprocess, tempfile, random
CONTENT = sys.argv[1]; CRF = sys.argv[2]; N = int(sys.argv[3]) if len(sys.argv) > 3 else 30
sys.path.insert(0, os.path.abspath("cli")); sys.path.insert(0, os.path.abspath("bench"))
sys.path.insert(0, os.path.abspath("bench/experiments"))
import numpy as np, cv2
from PIL import Image
import bench_corpus as C
import wmcore
from wmcore import wmid
W, H, FPS = 640, 480, 24

def make_pan(w, h, n, pad=160):
    if CONTENT == "pink":
        big = np.asarray(C._pink(w + pad, h + pad, 20260926).convert("RGB"), dtype=np.uint8)
    else:
        from visibility_corpus import load_corpus
        im = load_corpus()["coffee"]; k = max((w + pad) / im.width, (h + pad) / im.height)
        im = im.resize((round(im.width * k) + 1, round(im.height * k) + 1), Image.LANCZOS)
        big = np.asarray(im, dtype=np.uint8)
    out = []
    for i in range(n):
        t = i / max(1, n - 1); off = int(round(pad * 0.5 * (1 - np.cos(2 * np.pi * t))))
        out.append(np.ascontiguousarray(big[off:off + h, off:off + w]))
    return out

def encode(frames, path):
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", CRF, "-pix_fmt", "yuv420p", path]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    for f in frames: p.stdin.write(f.tobytes())
    p.stdin.close(); err = p.stderr.read()
    assert p.wait() == 0, err[:300]

def read(path):
    cap = cv2.VideoCapture(path); out = []
    while True:
        ok, f = cap.read()
        if not ok: break
        out.append(f[..., ::-1])
    return out

wm = wmid.generate(random.Random(5)); key = 777
src = make_pan(W, H, N)
_all = [("legacy a12", dict(alpha=12.0, adaptive=False)), ("legacy a20", dict(alpha=20.0, adaptive=False)),
        ("adapt a12", dict(alpha=12.0)), ("adapt a16", dict(alpha=16.0)), ("adapt a20", dict(alpha=20.0)), ("adapt a24", dict(alpha=24.0))]
cfgs = [c for c in _all if len(sys.argv) < 5 or sys.argv[4] in c[0]]
with tempfile.TemporaryDirectory() as tmp:
    for label, kw in cfgs:
        fr = [np.asarray(wmcore.embed_spread_spectrum(Image.fromarray(f, "RGB").convert("RGBA"), wm, key, **kw).convert("RGB"), dtype=np.uint8) for f in src]
        d = np.stack([w.astype(np.float64) - s for w, s in zip(fr, src)])
        mse = np.mean(d ** 2); psnr = 10 * np.log10(255 ** 2 / mse)
        path = os.path.join(tmp, "o.mp4"); encode(fr, path); back = read(path)
        hits = sum(wmcore.find_spread_spectrum_id(wmcore.spread_spectrum_block_correlations(Image.fromarray(f, "RGB"), key)) == wm for f in back)
        print(f"{CONTENT:5s} crf{CRF} {label:11s} frames read {hits:3d}/{len(back):<3d} PSNR {psnr:5.1f} RMS {np.sqrt(mse):4.2f} max {int(np.abs(d).max()):3d}", flush=True)
