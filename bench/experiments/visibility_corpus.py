"""Test images for visibility_sweep.py: scikit-image's bundled sample pictures (no download needed; pip install scikit-image),
the gradient fixture the crop/resync tests use, and a synthetic flat sky with a blown-out sun and a crushed-black block."""
import numpy as np
from PIL import Image

def load_corpus(max_side=1280):
    from skimage import data
    out = {}
    for name in ["astronaut", "coffee", "chelsea", "rocket", "retina", "immunohistochemistry", "hubble_deep_field", "motorcycle_left", "logo"]:
        try:
            arr = getattr(data, name)()
        except Exception as e:
            continue
        arr = np.asarray(arr)
        if arr.ndim == 2:
            arr = np.stack([arr] * 3, -1)
        arr = arr[..., :3]
        if arr.dtype != np.uint8:
            arr = np.clip(arr, 0, 255).astype(np.uint8)
        im = Image.fromarray(arr, "RGB")
        s = max(im.size)
        if s < 512:
            k = 640 / s
            im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        elif s > max_side:
            k = max_side / s
            im = im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS)
        out[name] = im
    # synthetic flat sky: smooth vertical gradient + very mild noise, a dark ground band, a blown-out white sun patch
    w, h = 1280, 960
    yy = np.linspace(0, 1, h)[:, None] * np.ones((1, w))
    xx = np.ones((h, 1)) * np.linspace(0, 1, w)[None, :]
    sky = np.stack([90 + 80 * yy, 140 + 70 * yy, 215 + 30 * yy], -1)
    rng = np.random.default_rng(1)
    sky += rng.normal(0, 0.8, sky.shape)
    ground = (yy > 0.72)
    tex = rng.normal(0, 14, (h, w, 1))
    sky = np.where(ground[..., None], np.stack([60 + 0 * yy, 80 + 0 * yy, 40 + 0 * yy], -1) + tex, sky)
    d = (xx - 0.7) ** 2 * (w / h) ** 2 + (yy - 0.25) ** 2
    sky = np.where((d < 0.012)[..., None], 255.0, sky)       # saturated white sun
    sky = np.where(((xx < 0.08) & (yy < 0.5))[..., None], 0.0, sky)  # saturated black block
    # the fixture the repo's crop/resync tests use: gradient + 8x8 block offsets + sensor-like noise (luma sigma ~4)
    rng2 = np.random.default_rng(3)
    w2, h2 = 640, 480
    x2, y2 = np.meshgrid(np.linspace(0, 255, w2), np.linspace(0, 255, h2))
    tex = np.kron(rng2.normal(0, 14, (h2 // 8, w2 // 8, 1)), np.ones((8, 8, 1)))
    arr = np.clip(np.stack([x2, y2, (x2 + y2) / 2], -1) + tex + rng2.normal(0, 6, (h2, w2, 3)), 0, 255)
    out["gradient_lowtex"] = Image.fromarray(arr.astype(np.uint8))
    out["synthetic_flat_sky"] = Image.fromarray(np.clip(sky, 0, 255).astype(np.uint8), "RGB")
    return out
