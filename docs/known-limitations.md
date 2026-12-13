# Known limitations

[← Back to the README](../README.md)

- **The visible grid is a deterrent, not a lock** — at the defaults it is thin text on about 7% of the pixels, and a blind
  top-hat + inpaint filter erases it from smooth pictures (the bundled demo) without knowing anything about the scheme. On textured
  photographs the same filter also repaints real detail (38–100% of the frame on 9 of 12 pictures, the rest at 10–21 dB PSNR), but with the exact mask
  the mark is gone from every picture tried, leaving small smudges. Per-tile jitter, a denser grid, more opacity and `--adaptive` did not
  change that. Learned (ML) inpainting was not tried. Numbers: [Visible grid](visible-mark.md#what-the-grid-covers-and-what-it-costs-to-remove).
- **The web page's jitter is not the CLI's** — the page now jitters each tile by default (same offsets as the CLI's defaults: ±0.35 of the spacing,
  ±8°, ±40/255 opacity), seeded per picture so preview and download match. It does not use the font, the blend modes or the `--seed` of the CLI, so the same
  text on the same picture does not come out pixel-identical. Unticking **Jitter each tile** gives the old plain grid, pixel for pixel.

- **Tile overlap at default jitter** — the per-tile position jitter (an
  internal default of `create_watermark_layer` in `cli/wmcore/visible.py`, currently
  ±0.35 of `--spacing`) is not yet exposed as its own CLI flag. Combined
  with the default `--spacing 250`, tiles that land close together can
  overlap slightly, which looks a bit busy in some regions of the image.
  It's cosmetic, not a correctness bug — if it bothers you, increase
  `--spacing` or shrink `--font-size` so tiles have more room.

- **Smooth and saturated pictures carry the spread mark less robustly** — to keep the mark out of sight, the spread
  mark is written quietly (down to 2.4 gray levels per coefficient at the default) in smooth blocks and not at all in
  blown-out white or crushed black ones, so a picture that is mostly flat colour (a logo, an illustration, a UI
  screenshot, a white-background product shot) leaves fewer blocks to carry it. Measured: such a logo still gives the
  ID at JPEG quality 40, but its 120-bit *text* payload came back with one wrong bit (a wrong string, not "nothing"; the
  text path has no check code, the `--id` path does) from quality 75. If a picture like that must survive harder
  recompression, raise `--ss-alpha` (more visible on its smooth areas) or use `--id`. Numbers and what was not measured:
  [bench/results/VISIBILITY-NOTES.md](../bench/results/VISIBILITY-NOTES.md).
- **Transparent PNGs** — `--blend multiply` / `overlay` and both hidden marks (`lsb`, `spread`) leave the
  image's alpha channel exactly as it was, so a transparent PNG stays transparent, and a colour blend does not
  show the grid on fully transparent pixels (it darkens the base, and there is no base there). The default
  `--blend alpha` is a real alpha-over: where the grid is drawn it adds its own opacity to the pixel's alpha.
  The hidden marks live in the colour values, which a PNG keeps even under alpha 0; whether an editor that throws
  away the colours of fully transparent pixels removes the marks there has not been measured for editors; for
  WebP output it has: see *Output formats* below.
- **Output formats** — the format follows the output file's extension.
  - **JPEG and BMP cannot hold transparency.** A transparent input is laid on **white** *before* stamping (the web
    page does the same for JPEG), so the visible grid is drawn on those pixels too and the hidden marks sit on the
    pixels that are saved; a note (`alpha_flattened`) says so. Half-transparent pixels are blended with the white,
    not shown solid. (Earlier versions simply dropped the alpha band: transparent areas came out as whatever colour
    was stored under them, usually black.) A fully opaque image is saved exactly as before. The background is
    white; `wmcore.save_with_metadata(..., background=(r, g, b))` takes another, but there is no CLI option for it.
  - **PNG, WebP and TIFF keep the alpha channel exactly.** WebP is written lossy (Pillow's default, quality 80):
    `--invisible-mode lsb` does not survive it (the run now warns, as it already did for JPEG), the spread mark does,
    and the colours under fully transparent pixels are replaced by the encoder, so a mark that lives only under
    alpha 0 is lost in a WebP (measured: an all-transparent image kept its spread mark 4/4 in PNG and TIFF, 0/4 in
    WebP; at alpha 128 WebP kept it 4/4).
  - **Metadata** (`--author`, `--copyright`, the ID in EXIF / a PNG text chunk) is written for PNG, and for JPEG with
    `piexif`; WebP, TIFF and BMP get none (and so no `metadata` layer in `--id` runs), silently for `--author` /
    `--copyright`. The ID still rides in the hidden mark.
  - **EXIF Orientation** is applied to WebP and TIFF inputs as for JPEG/PNG; BMP carries no EXIF. One Pillow fault is
    worked around here. *Cause:* opened **by path**, an uncompressed single-strip TIFF in one of Pillow's
    memory-mappable modes (L, P, RGBA, CMYK; also big-endian RGBA) is memory-mapped, and on that route Pillow lays the
    pixel buffer out with the displayed (swapped) size instead of the stored one when the Orientation is 5-8: the
    size comes out swapped and the pixels scrambled, and `exif_transpose` cannot repair it. RGB TIFFs, compressed,
    tiled, strip-wise and planar TIFFs and Orientation 1-4 never take that route. *Fix:* every image is opened through
    `wmcore.load_image` - a file object, which Pillow cannot map, read fully before it is closed - by the embedder
    (`_watermark_image`) and by every reader that decodes pixels (`--extract`, the hidden-mark decoders), so both sides
    see one picture; Pillow's global `TiffImagePlugin.READ_LIBTIFF` flag is not touched. Locked by
    `tests/test_output_formats.py`: pixel by pixel for L, P, CMYK, RGBA and big-endian RGBA at Orientation 1-8; the
    LSB and spread marks read back from an RGBA TIFF stored sideways, in both byte orders; and a scan that fails if any
    module under `cli/` calls `Image.open` on a path again. *Read side, measured (Pillow 13.0.0):* before the fix such a copy gave
    neither mark at Orientation 5-8 (and both at 1-4); after it, both at all eight. A copy whose pixels are stored
    upright with a tag that would turn them is read as Pillow shows a TIFF - turned - and is not helped by this.
    *Limits:* measured on Pillow 13.0.0 and 12.1.1, Python 3.12.3, Linux only; the explanation comes from reading
    Pillow's Python code (`ImageFile.load`, `TiffImagePlugin`) and from experiments, **not** from the C code of
    `map_buffer`, which has not been read (the fix does not depend on it: it avoids the route). The two readers inside
    the crop/resize search (`--resync`, `--rescale`) use the same opener but have no sideways-TIFF test of their own.
    **When Pillow is upgraded, re-run `bench/experiments/tiff_probe.py`** (and the TIFF tests) before trusting this.
- **Phone photos (EXIF Orientation)** — a photo stored sideways with an Orientation tag is rotated into the
  pixels before anything is drawn, and the output carries no Orientation tag (the tool writes only the EXIF
  fields it owns: `--author`, `--copyright`, the ID; the rest of the input's EXIF, GPS included, is not carried over -
  on purpose; the **ICC colour profile is the exception and is carried over**, see the next item).
- **Colour profile (ICC).** The input's ICC profile is written into the output (PNG, JPEG, WebP, TIFF), so a Display P3
  photo from a phone keeps its colours. Before this it was dropped by every JPEG and WebP output and, whenever a hidden
  mark was written, by PNG and TIFF too: the pixels were saved untouched but shown as sRGB (measured on a synthetic
  P3 test image: a mean error of 12 and up to 118 gray levels per channel). The pixels are not converted - the profile
  travels with them. **Only an RGB profile is carried**: a gray or CMYK profile does not describe the RGB pixels this
  tool saves (CMYK input is converted to RGB without colour management), so it is left out and a note (`icc_dropped`)
  says so. BMP cannot hold a profile. Not checked: that `--c2pa` signing keeps the profile (`c2pa-python` was not
  installed where this was tested).
  So the grid and the hidden marks are laid out on the picture as people see it, and the output shows the same way up in
  every viewer. The output's stored size is the displayed size (a 4000×3000 file tagged Orientation 6 comes out 3000×4000).
- **A short junk `Hidden payload` on a copy with no readable mark.** Where no ID can be read, the plain decoders can
  return a short "payload" that is not an ID, and `extract` then prints `Hidden payload: ...` (garbage) instead of the
  not-found text, so the `--rescale` hint is not shown. **The LSB layer is fixed; the spread layer's text decoder is not.**
  - *LSB (fixed).* The reader now accepts a payload only if it is printable text (tab, newline and carriage return allowed - the
    check the spread decoder already had) **and** the copy right before or right after it is bit-for-bit identical, length
    header included. The old "nothing confirmed, so return the first candidate" fallback is gone. Measured on 24 skimage sample
    pictures that were never stamped, in five states each (as is, resized 0.8, rotated 2°, JPEG 90, cropped) = 120 files, **not
    real photos**: `found` on 56 before (47%, 22 of 24 of the rotated ones), on 0 after, also through `wmapp.extract` in `lsb` and
    `auto` mode. The printable check alone was not enough (56 → 46: what is left is mostly one printable character, `@`, `_`, `F`);
    comparing only the neighbour's payload still let 6-7 of those through; the whole-copy comparison plus dropping the fallback is
    what reaches 0 (on these pictures the printable check adds nothing once that is done; it stays because it blocks a repeated
    control-byte payload on periodic images). Numbers, the variants tried and the cost: `bench/results/LSB-JUNK-NOTES.md`. **What it costs:** a picture with
    fewer than two full copies of the payload cannot carry it, so `embed_invisible` now **raises `ValueError`** for it, the way
    `embed_spread_spectrum` does (under 2 × (32 + 8 × bytes) pixels: 224 for a 10-character ID, about 6 000 for 300 characters). Before,
    it saved the picture with the payload cut off and said nothing: a 10×10 or 10×11 PNG given an ID was written, the ledger recorded
    the `lsb` layer as carrying it, and `extract` found nothing; the 12×12 to 15×15 band that the old lone-copy fallback still read
    is now refused too. The same goes for a payload with a control character other than tab, newline or carriage return (it would be
    written and never read back). A width crop that leaves fewer than two adjacent copies inside a row is no longer read either
    (a 377-pixel-wide crop of a 26-byte text mark was read before, and is not now). Normal-size stamped pictures read exactly as
    before (8 pictures × 6 payloads × as is, top rows cropped, bottom cropped, corner painted over: 192 of 192 before and after).
  - *LSB, short payloads (fixed later).* Two identical copies were still too little for a **short** payload. A visible grid of
    repeated text laid over a black or clipped area writes rows like "31 zeros, 1, 00100010" at the grid's period into the red
    low bit - the header of a one-byte payload plus the character `"`, twice in a row - so a picture that was never stamped read
    as `"` (a 24 MP picture, where `extract` then ranked that ahead of the correct spread read; and 1 of 72 pictures: scikit-image's
    astronaut, chelsea, coffee and rocket, each as shot / at 25% / at 8% brightness, at two sizes, with 3 grid texts, carrying only
    the visible grid - the 8% rocket read `8`). The reader now asks for enough identical consecutive copies to cover 224 bits (`LSB_MIN_RUN_BITS`):
    **2 for an ID (112 bits, so nothing changes for it), 4 for a 3-character text, 6 for one character**, capped by what a row
    of an unmodified mark must hold (`width // period - 1`) and by what a small picture holds. On the 72 pictures: 1 before,
    0 after. **What it costs:** nothing measured - stamped payloads of 1, 3 and 10 characters were read from crops 140-700
    pixels wide at 20 offsets each by the old and the new reader, with identical results (an ID needs about three periods,
    260+ px, in both). **What it does not cover:** a periodic visible grid whose period happens to equal the payload's and whose
    rows are identical across the whole width could still pass; that needs the grid to be regular (`jitter` 0) over a flat black
    area. Not measured on real night-time photographs beyond the 72 above.
  - *Spread text decoder (not fixed).* Measured before the LSB fix, on a **stamped 1280×960 PNG cropped** by a screenshot-style trim,
    read with `--ss-seed --no-resync`: 38 of 560 runs (about 1 in 15) returned junk, mostly from the LSB layer and sometimes from the
    spread layer's text decoder (10 and 4 of the 14 cases whose layer was recorded). That run was **not repeated** after the LSB
    change, so the figure for the spread share is the old one. Tightening the spread text decoder further would change how every
    image is read, so it is to be done separately, with measurements on real photos (see `bench/results/P2-NOTES.md` §6.6 for the
    earlier filtering of it). In none of the measured junk cases was the junk taken for an ID (an ID needs its check characters).
  - *Fixed earlier:* with `--ss-seed` and without `--rescale`, a junk text from the spread layer's plain decode used to count as
    an answer and stop the crop re-alignment from running (7 of 724 runs of a cropped stamp, about 1 in 100), so the ID of that cropped copy
    went unread, silently. A plain read that is not a well-formed ID now also gets the crop search, and is returned unchanged if the search
    finds no ID; after the fix 0 of 425 random runs missed, and the three recorded cases that missed before read (cost: see *Time* under
    *Crop resync*).
- **The lattice slope of a watermark ID (41) is part of the format, and was chosen on limited data.** A `spread` watermark ID puts bit
  (41·r + c) mod 112 on block (r, c), so a whole-block crop only rotates the bits (`docs/invisible-marks.md`). What this costs or
  leaves open (`bench/results/LATTICE-NOTES.md` has the numbers):
  - *The slope cannot be changed for new stamps* without keeping 41 as a hypothesis for the pictures already stamped; the readers
    also keep the older raster layout as a fallback, so a picture stamped by any earlier version is still read: 15 pictures stamped through the
    unpatched release (5 widths x 3 IDs) read exactly as often by the new `extract` as by the old one in six scenarios (uncropped, JPEG, top/bottom
    trim, left trim, left + right trim, off-grid crop + JPEG), and old pictures keep their old width limits.
  - *Periodic hosts.* A host whose own pattern repeats every few blocks adds a bias to each bit that depends on the slope; a few
    slopes (9, 17, 47, 65 ...) read 0-25% on the circuit-board test host. 41 was picked from a scan over synthetic hosts, then checked on 32
    hosts (18 scikit-image pictures, 14 synthetic periodic ones; decode only, 12 IDs each): it read more than the raster layout overall (86.7% against
    81.0% for an uncropped JPEG q60 copy; 71.1% against 60.4% for a crop + x0.75 + JPEG q85 copy), better on 7 hosts, level on most, worse on 3 (two of them
    barely readable by either layout). **Blind spot:** a host with a period of 2 blocks (16 px) in both directions (a fine weave): every slope coprime
    with 112 is odd, so a bit's parity ties it to (r + c) mod 2, and the host's own bias lands on the bit. On that host the lattice read 70 of 104 copies
    across 13 widths, the raster layout 88 of 104 (it reads at every even width in blocks and about 5-6 of 8 at odd ones, where the lattice does
    5-6 of 8 at every width). Even slopes (gcd 2 with 112) cure that host but lose 16-px vertical stripes instead and the "every column holds all 112 bits"
    property; none did better overall. Still unmeasured: pictures from a phone or a real screenshot, video.
  - *The scale search on one extreme host.* On the circuit-board host with key 905, the lattice read 23 of 30 IDs against 30 of 30 for raster, after crop + resize
    through `--rescale`. The mark is fine at the right scale; the true scale ranks 11-16th among the sweep's peaks, and only the top 4
    (`_PEAKS_PER_KEY`) are verified. Raising that would cost time on every picture with no mark, so it was not done. Over 24 (key, host) pairs x 12 IDs the totals
    are level (84.0% against 83.7%).
  - *What it does not change.* A crop off the 8-pixel grid and a resized copy still need the resync / `--rescale` search, which
    comes from the block transform. The search code did not get much smaller: it still handles those and the raster fallback.
    The plain decoder sometimes reads a copy cropped only a few pixels off the grid by itself (6 of 60 random IDs at a crop origin of (37, 23), 0 of 80 at
    (36, 21), on one test image; it depends on the ID and the key). Such a read is correct, but the report then does not say "cropped", since no
    re-alignment ran. This is not new: the raster layout did the same for a top crop 1 px off the grid (32 of 32 read, nothing reported); the
    lattice extends it to left/right trims, because those no longer break the plain decoder.
  - *Free-text payloads, non-canonical payloads and the LSB layer* keep the raster layout and its width limits (above, and
    `docs/video.md` "Crop resync"). Only the canonical 10-character ID is on the lattice.
  - *Small pictures* (a few hundred blocks) cannot hold all 112 bits on the lattice and are stamped in raster order.
- **Memory on large pictures.** Embedding the spread mark works a strip of 8×8 block rows at a time in float32 and
  never holds the picture as float64 DCT blocks, so it adds about **16 bytes per pixel** on top of the input and output
  pictures. Measured once each on synthetic photo-like PNGs (Linux, 1 core): `embed_spread_spectrum` alone adds 182 MB
  at 12 MP and 363 MB at 24 MP (peak RSS 324 MB / 596 MB, 1.2 s / 2.5 s); a whole `watermark.py ... --invisible
  --invisible-mode spread` run peaks at 443 MB (12 MP) and 797 MB (24 MP). Before this it needed about 140 bytes per
  pixel: 1.76 GB at 12 MP (4.5 s), and a 24 MP picture did not fit in 4 GB. The output is the same mark within one gray
  level on ~0.001% of the values, and does not depend on the strip size (`tests/test_spread_memory.py`).
  **Reading takes the same route.** The spread reader no longer holds the picture as float64 RGB, luma and full DCT blocks
  (about 56 bytes per pixel): it reads the 8-bit picture a strip of block rows at a time and projects each block onto the
  16 band coefficients, which are all it looks at. `spread_spectrum_block_correlations` on a 12 MP picture went from
  641 MB to 115 MB above the loaded image and from 2.0 s to 0.3 s; the mirror search (`orient`) and the resize search
  (`rescale`) read from a view of the 8-bit picture too, so a flipped copy no longer costs a float luma plane per
  orientation. The LSB reader decodes candidate headers a block of offsets at a time. A whole `extract` of the marked
  picture (spread given by `--ss-seed`) now peaks at 410 MB at 12 MP and 694 MB at 24 MP (2.2 s / 4.5 s), against 879 MB and
  1.5 GB (3.6 s / 6.6 s) before; what is left is mostly Pillow decoding the file once per layer. The crop re-alignment
  (`resync`) already had its own float32 path and is unchanged.
  The CLI and the Python API apply no pixel limit by default (`wmapp.NO_LIMITS`, on purpose: your own files); the HTTP
  server does (`SERVER_LIMITS`).

- **Video audio and ffmpeg versions** — the audio-copy table and the test suite were run on ffmpeg 4.2.2 and 7.0.2 (static builds, with the system
  6.1.1's `ffprobe`), 6.1.1 (Ubuntu 24.04's apt) and the conda-forge builds 4.2.3, 4.4.2, 5.1.2, 6.1.2, 7.1.1 and 8.0.1 (each with its own `ffprobe`; the two 4.x
  ones lack libvpx-vp9 and/or libopus/libvorbis, so their `.webm` tests cannot run - every other video test passes there). The whole 4.x line lost
  video frames when it copied some audio codecs, which is why below ffmpeg 5 only AAC, MP3 and Opus are copied ([Video support](video.md)); older than
  4.2.2 was not tried. The release is read from the banner or, for a git snapshot / dated build, from libavcodec's version; a build that gives neither is
  assumed new, and the only check it gets is the 0.1 s audio-only sample, which cannot see a frame-losing bug. ffmpeg 8's Opus decoder prints one
  harmless "Error parsing Opus packet header" line for any Opus stream; the tests' playback check lets that one line through.
  A run's output is renamed into place only when it finished, so a failed run leaves no half-written video; a hard kill (SIGKILL, power loss) can still
  leave a `.partial` file, which nothing removes automatically (see [Video support](video.md)).
