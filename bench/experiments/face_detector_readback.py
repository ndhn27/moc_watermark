"""Does the face detector behind --adaptive change how often the hidden ID is read back? The same pictures are stamped with
--adaptive twice (Haar, then the bundled YuNet; same seed, everything else equal) and the ID is read back clean and after
JPEG 50 / 25 / 15 / 10. Also prints how different the two sensitivity maps are. Written for
bench/results/ADAPTIVE-DETECTOR-NOTES.md.

    python3 bench/experiments/face_detector_readback.py DIR        # DIR: the pictures of face_detector_eval.py

Needs scikit-image (its astronaut and camera test pictures are added to the set) and an OpenCV 4.x (for Haar). W=<px> in the
environment sets the width the pictures are scaled to (default 1280).
"""
import collections
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "cli"))
os.chdir(sys.argv[1])

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402
import wmapp  # noqa: E402
import wmcore  # noqa: E402
from skimage import data  # noqa: E402

W = int(os.environ.get("W", "1280"))
ATT = ("clean", "jpeg50", "jpeg25", "jpeg15", "jpeg10")
paths = [f for f in sorted(os.listdir(".")) if f.endswith(".jpg") and f[:2] in ("20",)]
imgs = []
for f in paths:
    im = Image.open(f).convert("RGB"); k = W / im.width
    imgs.append((f, im.resize((W, int(im.height * k)), Image.BICUBIC)))
a = Image.fromarray(data.astronaut()); imgs.append(("astronaut", a.resize((W, W), Image.BICUBIC)))
c = Image.fromarray(data.camera()).convert("RGB"); imgs.append(("camera", c.resize((W, W), Image.BICUBIC)))
haar_xml = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
detectors = {"Haar": haar_xml, "YuNet": None}            # None = the default (bundled YuNet)
tmp = tempfile.mkdtemp()
led = os.path.join(tmp, "l.sqlite3")
ok = collections.Counter(); n = collections.Counter(); maps = {}
for name, im in imgs:
    src = os.path.join(tmp, "in.png"); im.save(src)
    rgb = np.asarray(im)
    for dname, casc in detectors.items():
        maps[(name, dname)] = wmcore.compute_sensitivity_map(rgb, face_cascade_path=casc)
        out = os.path.join(tmp, "out.png")
        r = wmapp.watermark(src, out, text="@me", seed=3, adaptive=True, face_cascade=casc, stamp_id=True, ledger=led, invisible=True, invisible_mode="spread")
        stamped = Image.open(out).convert("RGB")
        for attack in ATT:
            if attack == "clean":
                test = out
            else:
                test = os.path.join(tmp, "att.jpg"); stamped.save(test, quality=int(attack[4:]))
            res = wmapp.extract(test, ledger=led, mode="spread") if attack != "clean" else wmapp.extract(test, ledger=led, mode="spread")
            n[(dname, attack)] += 1
            ok[(dname, attack)] += int(res.wm_id == r.wm_id)
print(f"{len(imgs)} pictures, width {W}")
print(f"{'':8}" + "".join(f"{a:>9}" for a in ATT))
for d in detectors:
    print(f"{d:8}" + "".join(f"{ok[(d, a)]:>5}/{n[(d, a)]:<3}" for a in ATT))
diff = [(name, float(np.abs(maps[(name, 'Haar')] - maps[(name, 'YuNet')]).mean())) for name, _ in imgs]
print("mean |map_Haar - map_YuNet| per picture:", ", ".join(f"{k}:{v:.3f}" for k, v in diff))
