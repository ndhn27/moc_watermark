# Invisible marks and provenance metadata

[← Back to the README](../README.md)

- **Invisible backup mark** (`--invisible`) — readable back
  with `cli/extract_invisible.py`, in one of two schemes
  (`--invisible-mode`); `spread` also works for video (see [Video
  support](video.md#video-support) for what's different there), `lsb` is images only:
  - **`lsb`** (default) — a simple LSB (least significant bit) payload
    spread across the image. Lightweight, needs no seed, but does **not**
    survive recompression, resizing, or screenshots — it can confirm
    provenance on a losslessly-saved (PNG) copy even if the visible grid
    gets cropped or painted over, nothing more. It needs room for **two full
    copies** of (32-bit header + payload), because the reader only reports a
    payload it finds repeated back to back (2 × (32 + 8 × bytes) pixels: 224 for a
    10-character ID; a *shorter* payload is asked for more repeats on a wide picture - 4 for
    3 characters, 6 for one - because a visible grid over a black area can fake two copies of
    a pattern that short, see Known limitations); a smaller image makes `embed_invisible` raise
    `ValueError`, as `spread` does for an image with too few blocks. A text
    with a control character other than tab, newline or carriage return is
    refused for the same reason: the reader would not return it.
  - **`spread`** — a block-DCT spread-spectrum payload (classic
    spread-spectrum watermarking — Cox et al. 1997 — adapted to carry a
    multi-byte payload). This one **does** survive ordinary JPEG
    recompression (ID read back on 10/10 test pictures down to quality 40, text payload 8/10 at quality 50; see
    [how loud the mark is](#how-loud-the-spread-mark-is)) and a block-aligned
    crop, because the payload lives in mid-frequency DCT coefficients of
    each 8x8 block instead of pixel LSBs, and decoding sums the signal
    across every surviving repeat before making a bit decision (the same
    "processing gain" that makes spread-spectrum radio work). It needs
    `--ss-seed` (an arbitrary integer; one is generated and printed for
    you if you don't pass one) to read the mark back, works on JPEG
    output where `lsb` cannot, is noticeably slower, and needs a
    reasonably large image (very small images may not have enough 8×8
    blocks to carry even one copy of the payload).
    **`--ss-seed` (formerly `--ss-key`, still accepted) is a seed, not a key: it is a reproducibility value like `--seed`,
    and gives no secrecy or access control.** Two reasons, both measured. (1) *Few patterns:* the spreading sequence is
    only 16 signs (one per embedding coefficient), so the 32-bit seed is hashed down to one of at most 2^16 = 65,536
    sequences; 200,000 consecutive seeds give 62,409 distinct ones. (2) *A wrong pattern is not noise:* every block
    spreads its bit against the same fixed sequence (needed so a crop doesn't invalidate it — see below) and decoding
    sums that correlation across every repeat in the image, so a wrong seed whose sequence overlaps the real one gets
    that overlap amplified by the same combining step that makes the real seed reliable. It reads the mark when the
    overlap (the inner product of the two ±1 sequences) is positive; when it is negative every bit comes out flipped,
    which an ID's check characters reject; it is zero for C(16,8)/2^16 = 19.6% of pairs. That puts the share of
    random wrong seeds that read an ID at about (1 − 19.6%)/2 = **40.2%** once the picture has enough repeats to amplify even
    a small overlap (measured on coffee and the Hubble image: seeds with a positive overlap read the ID 99.6–100% of the
    time, seeds with a zero or negative overlap 0%). It is not a hard ceiling: where much of a picture is clipped to black
    or white the pattern that actually gets written is distorted - a pixel cannot go below 0 - and the distorted pattern
    correlates with some sequences that are orthogonal to the real one. On the retina image 36 of 107 zero-overlap seeds
    read the ID too, and 48.5-49.2% of all wrong seeds did. **Measured** on four real photos (scikit-image's
    astronaut, chelsea, coffee, rocket), 1,200 random wrong seeds each, intact lossless copies: **15–27%** at
    0.2–0.3 MP (2,000–4,000 blocks) and **38–41%** at ~1 MP (8,000–17,000 blocks); a reviewer measured 24.5%, 41.2%
    and 32% on three photos of their own. For a text payload the figure is about 1 in 4, and with the crop re-alignment
    search on, a wrong seed reads the ID far more often (54 of 60 in the sample in `bench/results/CROP-NOTES.md` §5). Damage lowers the rate but does not remove it: over
    nine real pictures of 0.5-8 MP (400 wrong seeds each) a wrong seed read the ID 39% of the time on lossless copies,
    38% / 27% / 19% after JPEG 90 / 75 / 50 and 29% / 21% after a resize to 0.8 / 0.5 (undone before reading), while the right
    seed read all nine except two at JPEG 50 (`bench/results/SEED-NOTES.md`). See
    also [Watermark ID & ledger](id-and-ledger.md#watermark-id--ledger---id). Never treat the seed as a way to keep a
    payload from being read, and never read a successful decode as evidence the reader held the right seed. A
    `--batch` run shares one generated seed across all its files - one identical pattern, which the design notes in `wmcore/spread.py`
    advise against (files that share a pattern can be averaged against each other) - so pass different `--ss-seed`
    values (or run files separately) if that matters to you. The default is kept because per-file seeds would add no
    secrecy (65,536 patterns, 40% of wrong ones read the mark) and cost ~43 ms per recorded seed whenever `extract` has to
    rule a mark out (22 s at 500 seeds). **Making it a real key was measured and not done**: with a sequence that differs from block to
    block a wrong key reads 0% of the time, but a cropped picture then reads nothing unless the reader is told where the crop sits
    (BER 0.47-0.52; a search over every offset is ~17,000 hypotheses, 3 minutes, on a 1280x854 picture) - the trade the project already
    made once, in the other direction, for crop robustness. See `bench/results/SEED-NOTES.md`.
    **Resized images (`extract_invisible.py --rescale`).** The mark is
    anchored to the original image's 8×8 block grid, so a resized copy
    doesn't decode as-is. `--rescale` searches for the resize that was
    applied and undoes it before decoding: a cheap sweep over scale factors
    on a small top-left patch finds where the block correlations become
    strongly bimodal, refines that on bigger patches, and only then tries
    full-image decodes (a third, pricier sweep tier kicks in as a last
    resort on images large enough to afford it — roughly 1300px+ on the
    short side). It is opt-in because it costs a few seconds per
    image (more when nothing is found), and it has real limits:
    uniform scale only (aspect ratio kept), the top-left corner must still be
    the top-left corner (a resize combined with a crop is not searched for —
    measured directly in a pilot bench run simulating that exact repost
    pattern: resize + JPEG + an unaligned crop chained in one pass, 0/3
    recovered with `--rescale` even given the full default 20s budget and
    confirmed not budget-starved, see `bench/results/p0-new-attacks/` and
    `bench/README.md`'s Attacks section), and heavy downscaling (~0.5×,
    worse with JPEG on top) can erase the mark
    outright, in which case there is nothing to find. A search this wide
    over a noisy statistic also needs guardrails against false confidence
    and unbounded runtime, so the result carries a **confidence score**
    (`--rescale`'s output prints it; the Python API returns it on
    `RescaleMatch.confidence`) — a 0–1 heuristic index built from how
    strongly the winning scale stood out, how many payload repeats backed
    it up, and how many independently tried widths agreed, **not** a
    calibrated probability — and the search runs under a **budget**
    (`--rescale-budget-seconds`, default 20; the Python API's
    `max_seconds`), so a stubborn "nothing here" image can't hang
    indefinitely. The budget is counted in *reference seconds* from a fixed
    cost model of the search's steps (`wmcore/budget.py`), **not read off the
    clock**: the same image, ledger and budget do the same work and end the
    same way on a fast machine, a slow one or a busy one (one reference second
    is about one real second on a plain single-core cloud container; a faster
    computer just gets there sooner, and the model is an estimate, not a
    stopwatch: it was within 0.8–1.3x of the measured time on the searches
    checked, `bench/experiments/budget_calibration.py`). Hitting the budget only ever makes the search give up
    sooner — it's reported separately (as "inconclusive", not "not found")
    and can never turn a marginal decode into an accepted one. Two measured
    details explain why it is not a short list of scale factors: the
    resample has to land within ~1-2 px of the original width (a fixed
    list like
    0.5/0.75/1.25/2.0 only hit 4 of 13 test resizes), and a decode a few px
    off can validate as a junk 1-byte payload, so a result is only accepted
    if it is printable text that decodes identically at two different widths.
    On 36 synthetic test images (1280×960 to 1920×1080, resized 0.5×-2× with
    bilinear/bicubic/Lanczos, plain or JPEG 85/75) it recovered 34, i.e.
    every one that decoding at the known original size also recovers (the
    other two had lost the mark), with no wrong payloads. Those are synthetic
    images, not a survey of real photos. **The cheap scale-sweep statistic
    that drives the search *is* corner-anchored** (only the final decode step
    scans the whole image, as the next paragraph says) — at some image
    size/content combinations that corner is a bad spot to judge from and the
    search fails even though the mark is intact; see `bench/results/P0-NOTES.md`
    §1 for a worked example (a visible-grid interaction, not specific to
    resizing itself).

  Both schemes tile the payload back-to-back across the whole image (across
  pixels for `lsb`, across 8×8 blocks for `spread`) so a repeat survives a
  crop or paint-over of part of the image, and both extractors scan for a
  surviving repeat wherever it lands rather than only trusting the
  top-left corner. `lsb`'s extractor only trusts a repeat when the copy
  right before or after it is bit-for-bit identical (header and payload) and
  the text is printable; a lone copy that nothing repeats is never reported
  (that fallback returned a payload on 47% of never-stamped test pictures -
  [known limitations](known-limitations.md)), so a picture needs at least
  two full copies of the payload to be read; `spread`'s extractor
  instead *combines* every repeat it can find via the correlation math
  above before deciding, which tolerates real per-repeat noise far better
  than requiring an exact match would. The LSB layer, and `spread`'s free-text
  payload, share one structural limitation from tiling in raster order: a crop that changes the image's
  *width* (not just height), or one that starts off the 8-pixel grid, shifts every repeat's position
  within the flattened sequence, so those plain decoders do not read it.

  **A `spread` watermark ID is not laid out in raster order any more.** Its 112 bits sit on a 2D lattice: block
  (r, c) carries bit (41·r + c) mod 112, whatever the picture's size, so cutting the picture at any block (R0, C0)
  only *rotates* the 112 bits and the plain decoder finds the rotation (112 hypotheses, about 0.1 ms) instead of
  needing the original width. Measured on 6 widths × 10 whole-block crops (`bench/results/LATTICE-NOTES.md`): 60 of 60
  read by the plain decoder, against 40 of 60 for the raster layout read by the full resync search. A crop that
  starts off the 8-pixel grid still moves the block-DCT grid itself, and a resized copy still needs the scale
  search - those come from the block transform, not from how the bits are arranged, so **`extract` still handles
  them separately** (`--resync`, on by default — see "Crop resync" in [Video support](video.md#crop-resync-extract---resync-on-by-default)),
  and it also reads pictures stamped before the lattice (the raster layout is kept as a fallback). A picture too small for the
  lattice to hold all 112 bits (a few hundred blocks, e.g. 16 × 13) is stamped in the old raster order.
  The slope 41 is part of the format and was chosen on synthetic periodic hosts plus a few real photos; see
  [known limitations](known-limitations.md). A pilot
  bench run also saw `spread`'s plain
  decoder occasionally return a **confident wrong string** (not just fail
  to find one) after a horizontal flip — only 1 misdecode in 8 trials, too
  small a sample to quote a rate from, but worth knowing a flip's failure
  mode isn't always a clean "nothing found" (see
  `bench/results/p0-new-attacks/report.md`). The same showed up with an ID
  payload: 28 wrong strings in 1968 synthetic trials — 24 on left crops and
  pixel-unaligned crops (outside the documented range), plus 2 on the supported
  block-aligned top crop, 1 on a flip and 1 at JPEG q30 (`bench/results/P2-NOTES.md`);
  the ID decoder below returned none of them.

  **Mirrored copies (left-right, top-bottom, or both).** A mirror reverses the
  block order and reflects every block, so the plain decoder reads noise -
  but the mark is not damaged (oracle bit error rate 0.000 on the mirrored
  copies that have an oracle; plain detection 0/240), because mirroring the
  suspect image back restores the original grid exactly. `extract` therefore
  also tries the three mirrorings (`wmcore/orient.py`) and says so: "recovered
  after flipping the image back". **A watermark ID is read this way, a
  free-text payload is not:** the ID rule (a check-valid 10-character ID) has a
  false-accept chance of about 1e-10 per orientation, while the text decoder's
  rule is far looser, and on periodic never-stamped test images it returned
  junk more often the more orientations it was run on - so mirrored text
  payloads are deliberately not searched. Measured on synthetic images and on
  7 classic test photos: IDs read on 240/240 and 35/35 mirrored copies (plain
  decoder: 0/240 and 0/35), no extra false positives (0/400 and 0/28 unmarked
  images), no wrong string on an ID payload (`bench/results/P3-NOTES.md`).
  Not covered: a copy that was mirrored *and* resized (the resize search runs
  on the image as given: 0/16 before, unchanged), 90-degree rotations and
  transposes, and the `lsb` layer. Cost: about 3-4x the plain decode's time on
  an image with no mark in it; a marked, unmirrored ID is answered by the
  first attempt.

- **Provenance metadata** (`--author`, `--copyright`, images only) —
  written into real EXIF (JPEG, via `piexif`) or PNG text chunks, so tools
  that read standard metadata see attribution even without looking at the
  pixels. Anyone can strip metadata, so treat this as a complementary
  signal, not the main defense.

## How loud the spread mark is

The mark used to be the same ±alpha in every 8×8 block: a fixed pattern of ~0.5·alpha gray levels RMS that nothing hid
on a smooth sky, wall or gradient (alpha 12: PSNR 32.6 – 33.6 dB, RMS 5.3 – 6.0, up to 13 gray levels off). Now
`--ss-alpha` is a **ceiling** and each block gets what the picture can mask there:

- busy blocks (the host's own mid-band RMS ≥ 12) get the full alpha; smoother blocks get less, down to
  `min(20 % of alpha, 3.0)`;
- blocks that are saturated white or black (more than a quarter of their pixels would clip) get nothing — unless so few
  blocks are left that the payload could not be read, in which case just enough of them come back at half strength;
- the decoder does not change.

Measured on 10 test pictures (alpha 12): PSNR 38.2 dB instead of 32.9, RMS 3.3 instead of 5.8, the mark inside smooth blocks
1.4 gray levels RMS instead of 5.7, SSIM 0.95 instead of 0.78. The ID is still read back on 10/10 pictures down to JPEG
quality 40 (was 10/10 down to 30), the text payload on 8/10 at quality 50 (was 10/10). Video at alpha 20 and H.264 CRF 23:
RMS 5.6 – 6.5 instead of 9.6 – 10.0, 23/24 – 24/24 frames read. What these numbers are and are not (no human viewing test;
a few synthetic and sample pictures, not camera photos; one codec setting) is in
[bench/results/VISIBILITY-NOTES.md](../bench/results/VISIBILITY-NOTES.md). `wmcore.embed_spread_spectrum(...,
adaptive=False)` writes the old uniform mark; `wmcore.spread_spectrum_block_strengths()` shows where a given image takes it.

## Related

- **C2PA / Content Credentials** (`--c2pa`, images **and** video) — a
  cryptographically signed manifest, a fundamentally different kind of
  signal from everything else on this list: not a pattern to survive an
  edit, but a signature that a specific edit history produced this exact
  file. See the dedicated [C2PA (Content Credentials)](c2pa.md#c2pa-content-credentials)
  page for what it actually proves, the self-signed-by-default
  caveat, and full CLI usage.

- **Watermark ID & ledger** (`--id`) — one short ID per output file, written
  into every layer that can carry it and recorded in a local SQLite ledger,
  so `extract` on a suspect copy returns the ID and what it means with no
  seed to remember. Not a proof and not a robustness gain; see
  [Watermark ID & ledger](id-and-ledger.md#watermark-id--ledger---id).
