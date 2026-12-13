# Visible grid: jitter, blend modes, adaptive placement

[← Back to the README](../README.md)

A perfectly regular grid still has weaknesses: it has a strong signature in
the frequency domain (FFT) that can be estimated and subtracted, especially
across many images stamped with the same pattern, and a flat white layer can
in principle be separated from the base image. The CLI addresses both:

- **Per-tile jitter** — every tile gets its own random position offset,
  opacity, and rotation, derived from `--seed` (reuse the same seed to
  reproduce an identical pattern; omit it for a fresh one each run). This
  breaks the grid's periodicity so it's much harder to model out.
  **Video gets this refreshed over time, too** (`--jitter-refresh-seconds`,
  default `4.0`): the jitter pattern is regenerated every N seconds of
  output instead of one static pattern for the whole clip. A single
  unchanging mark stamped over moving footage is itself a collusion/
  averaging-attack target — the base content moves frame to frame but the
  mark wouldn't, so a per-pixel median across enough frames estimates and
  subtracts it, no *separate* files required the way the collusion item in the [Threat model](threat-model.md)
  otherwise assumes. Pass `0` to opt back into one static pattern for the
  whole video (only useful for exact reproducibility with older output).
  **Performance note:** each refresh rebuilds the whole worker pool, which
  has a real, roughly fixed cost per rebuild — so a short interval adds up
  fast on a short clip (rebuild overhead is a bigger fraction of total
  runtime) and gets worse with more `--workers` (more worker processes to
  spawn each time). Measured on one machine: a 6s clip took 1.82s at the
  `4.0` default vs. 6.29s at `0.3` (~3.5x); the tool prints a note if you
  set it under 1 second. Benchmark your own setup before committing to a
  very short interval for a long/production run, and only go that short if
  your threat model genuinely calls for defending against an adversary who
  can median/average frames over a window that narrow.
  **Scene cuts refresh it early, too** (`--scene-cut-detect`, on by
  default): a hard cut to a different shot forces the jitter pattern to
  regenerate right there instead of drifting a few more frames into the new
  shot before the next timed refresh happens to land — see
  `--scene-cut-threshold` in the [options table](cli.md#options). Pass `--no-scene-cut-detect`
  to go back to a purely time-based refresh.

- **Blend modes** (`--blend multiply|overlay`) — instead of a flat
  alpha-over, the mark mixes into the base image's own pixel values
  (`--ink` controls how strongly), so it can't be cleanly separated as its
  own layer. Applies to both images and video frames.
  **Watch `--ink` with `--blend overlay`:** with the overlay formula used
  here, `--ink 0.5` is the exact mathematical no-op — it leaves every pixel
  unchanged, so the watermark is completely invisible, not just "medium
  strength." This is easy to hit by accident if you assume 0.5 is a safe
  middle value (it's the *0.32 default* that's a safe middle value). Stay
  clearly above or below 0.5 for a visible mark. Multiply doesn't have this
  trap in the middle of the range — there, smaller `--ink` means a darker
  mark and the no-op point is instead at the top of the range (`--ink 1.0`).

- **Content-adaptive placement** (`--adaptive`, CLI only — no equivalent
  toggle in `web/index.html`) — a lightweight pass (the YuNet face
  detector, plus a local detail-energy signal that also catches other
  high-detail "main subject" areas: patterned clothing, foreground
  objects, on-image text) finds the regions of the frame where a clean
  inpaint-based removal is most likely to leave a visible seam, and stamps
  a second, denser grid on top exactly there (`--adaptive-infill-divisor`,
  default `2.0`, sets how much denser).
  For `--blend multiply|overlay`, it also darkens the mark further in
  those same regions (`--adaptive-strength`, default `0.6`, 0-1) — moving
  `--ink` further from that mode's own no-op point, the same one described
  above, never past it. Outside the detected regions the image is
  identical to the non-adaptive path — the boost is additive, not a
  global change. No extra model download or dependency: the detector runs through
  `cv2.FaceDetectorYN` in `opencv-python-headless` (already required for
  video; OpenCV 4.x and 5.x), and its 230 KB model file ships in
  `cli/wmcore/models/` (MIT, see the README there). If it cannot be used the
  CLI warns once and falls back to OpenCV's Haar cascade (4.x only), and
  with neither to the local-detail signal alone, rather than failing. A detection run that
  returns a box that cannot be a face (not a number, no area, far bigger than the picture;
  seen now and then from OpenCV 4.14's network under heavy CPU load) is run again, and a box
  that is still bad is dropped.
  `--adaptive-preview some.png` (single images only) saves the detected
  mask itself (white = most boosted) so you can sanity-check or tune
  `--adaptive-detail-weight` (how much weight the general detail signal
  gets relative to face detection, default `0.5`) before committing to a
  batch run. `--face-cascade` swaps in a different detector: a path ending in `.onnx`
  is loaded as a YuNet-format model, anything else as a Haar cascade XML
  (OpenCV 4.x only), e.g. a profile-face cascade for photos that aren't
  mostly front-facing. A path that cannot be loaded gives a warning and
  the local-detail map, not a crash.
  **Video:** by default (`--adaptive-track`, on) the mask is kept current
  across the whole clip instead of frozen at frame 0. wmcore.AdaptiveTracker
  runs once per decoded frame, entirely in the main process, separately
  from the worker pool that does the actual frame compositing: most frames
  it just carries the last detected mask forward with cheap optical flow on
  a downscaled copy (a moving subject or a panning/zooming camera is what
  this is for), and periodically (`--adaptive-redetect-seconds`, default
  `1.0`) it re-runs the real face/detail detection to correct the drift
  flow accumulates and pick up new subjects entering frame. A detected
  scene cut (see `--scene-cut-detect` above) skips the flow-warp for that
  transition and forces a fresh detection instead, since flow computed
  across a hard content change describes noise, not motion. Whatever the
  tracker currently holds when a `--jitter-refresh-seconds` segment
  boundary is reached is what that segment's mask gets built from, so the
  boost stays close to what's actually on screen for that segment rather
  than a fossil of frame 0. This adds no per-frame cost to the worker
  pool - only the once-per-segment mask rebuild that was already there.
  Pass `--no-adaptive-track` for the old behavior (detect once from frame
  0, reuse that snapshot for the entire video) if you need exact
  reproducibility with older output, or want to skip the extra per-frame
  optical-flow cost on a static/tripod shot where it buys nothing.
  **Scope:** `--adaptive` only changes the *visible* grid layer (its
  density and, for multiply/overlay, its darkness). It has no effect on
  either invisible mark - `lsb` still requires a lossless save and is
  destroyed by any recompression/resize, and `spread` keeps exactly the
  same JPEG-recompression/crop robustness and `--ss-seed` caveats described in [Invisible marks](invisible-marks.md) either way. The biggest limitation of the invisible marks isn't
  changed by turning `--adaptive` on.

## What the grid covers, and what it costs to remove

**Geometry.** The CLI's layer is a *horizontal* staggered lattice: rows are `--spacing` apart and every other row is shifted by half
a tile. Each tile's text is turned by `--angle` (30° by default, ±8° of per-tile jitter), but the lattice itself is not rotated, so it is not
a "diagonal grid". The web page rotates the whole canvas, so there the lattice is rotated too.

**Coverage at the defaults** (960×640 demo image, `@yourhandle`, spacing 250, font 36, opacity 90, seed 7):

| | share of the pixels |
|---|---|
| any alpha (> 0) | 6.9% |
| alpha ≥ 40 (visible on a light or dark picture) | 5.3% |
| alpha ≥ 80 | 2.6% |
| 64×64 px cells touched by the mark | 54% |

So the mark is thin text over a mostly untouched picture, not "almost the whole image". The largest axis-aligned square with no mark pixel in it
(alpha ≥ 40, five seeds) is 267–395 px at 960×640, 239–361 px at 1920×1080 and 301–439 px at 4000×3000: a crop bigger than that always keeps
some of the mark, a crop smaller than that can keep none (the hidden marks are for those cases).

**What it costs to remove.** `bench/experiments/blind_inpaint_attack.py` stamps 12 pictures (the synthetic demo and 11 `skimage.data`
photographs and textures, all scaled to 960 px wide) and attacks them three ways, always scored against the true mark mask:

- *fixed*: ten lines of OpenCV that know nothing about the scheme: a white top-hat (elliptical kernel 15, threshold 12) finds thin bright
  strokes, the mask is dilated by 3×3 twice, and `cv2.inpaint(..., INPAINT_TELEA)` fills it (the black-hat is added for `multiply` and `overlay`);
- *best*: the attacker tries 12 top-hat settings and keeps the one that erases the mark and hurts the picture least;
- *oracle*: the exact mark mask, dilated by 2 px, goes to the same Telea inpaint (no detection error: a bound for any mask-based remover that uses
  a classical inpaint).

"Clean" means the mark's contrast is gone (residual ≤ 0.25) **and** the rest of the picture is still at least 30 dB PSNR against the original.
Numbers over the 12 pictures (full per-picture tables in `bench/results/blind-inpaint-attack/`, notes and caveats in
[VISIBLE-ATTACK-NOTES.md](../bench/results/VISIBLE-ATTACK-NOTES.md)):

| configuration | fixed: median residual / clean / share repainted | best: clean / share repainted | oracle: mark gone |
|---|---|---|---|
| default (CLI, jitter) | 0.02 / 3 of 12 / 54% | 3 of 12 / 36% | 12 of 12 |
| no jitter (what the web page used to draw) | 0.02 / 3 of 12 / 54% | 3 of 12 / 37% | 12 of 12 |
| `--blend multiply` | 0.03 / 1 of 12 / 60% | 3 of 12 / 50% | 12 of 12 |
| `--blend overlay` | 0.36 / 0 of 12 / 57% | 0 of 12 / 54% | 11 of 12 |
| `--adaptive` | 0.04 / 3 of 12 / 56% | 3 of 12 / 37% | 12 of 12 |
| `--opacity 160` | 0.01 / 3 of 12 / 54% | 3 of 12 / 36% | 12 of 12 |
| `--spacing 150` (14% of pixels) | 0.01 / 3 of 12 / 63% | 3 of 12 / 46% | 12 of 12 |
| `--font-size 72 --spacing 330` (11-12% of pixels) | 0.05 / 3 of 12 / 58% | 3 of 12 / 48% | 12 of 12 |

How to read it:

- **On the smooth demo the blind attack erases the mark** (residual ≈ 0.02, 18% of the picture repainted, 35.6 dB left elsewhere). The demo is a
  synthetic gradient, which is the best case for the attacker. The moon and the retina scan behave the same way; they are the other two "clean" pictures.
- **On the other nine pictures the blind attack finds the mark and also a lot of real detail.** It repaints 38–100% of the frame and the part that
  should have been left alone ends up at 10–21 dB PSNR (14–25 dB with the best of the 12 settings). That is visible damage, but the *mark* is gone;
  an attacker who accepts a smeared picture has still removed it.
- **With the exact mask the mark is gone on 12 of 12 pictures** (11 of 12 for `overlay`) and the repaired area is a median 23 dB from the original,
  which shows as small smudges on textured pictures and hardly at all on smooth ones. Getting such a mask is the attacker's real work; how close a
  practical attacker gets to it was not measured beyond the *best* column.
- **Jitter, a denser grid, more opacity and the adaptive pass changed these results little or not at all** (adaptive gave the same 3 of 12). The grid is a
  deterrent and attribution aid against casual removal. It is not a defence against someone who sets out to remove it.
- `overlay` is the one blend where my attack did not erase the mark cleanly on any picture; I did not tune the attack for it, so that is not a measure of how strong `overlay` is.

**Not measured.** A learned inpainting model (LaMa, a diffusion inpaint): none was available offline, and a good one is to be expected to do better than Telea.
Pictures other than these twelve, JPEG-recompressed copies, videos, or a human judging the outputs (PSNR is a proxy for "damaged"; the PNGs from `--save-dir` are the thing to look at).
Median figures over 12 pictures say nothing about a particular picture of yours.

## Batch mode & performance

`--batch` processes a whole folder — images and videos can be mixed in the
same folder. Images are processed **in parallel** across `--workers`
processes (default: your CPU count) with a live progress bar; each video is
still processed one at a time, but its own frames are parallelized
internally the same way. A failure on one file (corrupt image, unreadable
video) is reported and skipped rather than stopping the whole batch.

Every file in a batch gets its own jitter pattern (deterministically derived
from `--seed` + filename), so a fixed `--seed` still gives you reproducible
output without every file in the batch sharing an identical watermark
pattern.
