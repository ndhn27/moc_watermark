# The LSB reader said "found" on pictures that were never stamped

Reproduce: `python3 bench/experiments/lsb_junk.py` (needs `pip install scikit-image`; Pillow 13.0.0, numpy 2.x, about a minute on 2 CPUs).
The reader is `wmcore/invisible.py::_find_payload`; the tests are `tests/test_lsb_junk.py` (31).

## What was reported

On a picture with no LSB mark the reader returned a payload, `extract` printed `found=True, scheme=lsb`, and `--rescale` was never
suggested. The text was usually one character or NUL bytes (`'\x00'`, `'\x7f'`, `'_'`, `'@'`, `'XuC'`).

Why: the low bit of a real picture is not random. Smooth, clipped and black regions are long runs of one value, and a run of
zeros followed by a few bits **is** a length header of 1-255. The next 8 bits then decode as a byte, and one byte of valid
UTF-8 is easy to come by. The reader also had a fallback: if none of the candidates was confirmed by a second copy, it returned
the first one it had seen.

## Measured (never-stamped, 24 scikit-image sample pictures x 5 states = 120 files; not real photos, not the 43-image set of the report)

| rule | found on never-stamped | as is | resize 0.8 | rot 2° | JPEG 90 | crop |
|---|---|---|---|---|---|---|
| A. as it was | 56-57 / 120 (47%) | 8-9 | 8 | **22** | 10 | 8 |
| B. + printable check only ("the one-line fix") | 46 / 120 (38%) | 4 | 7 | 22 | 10 | 3 |
| C. second copy must match whole (header + payload), no fallback, no printable check | 0 / 120 | 0 | 0 | 0 | 0 | 0 |
| D. printable check + second copy matched by payload only, no fallback | 5-7 / 120 | 1 | 2 | 2 | 1-2 | 0 |
| **G. printable check + whole second copy, no fallback (now)** | **0 / 120** | 0 | 0 | 0 | 0 | 0 |

(The 56 / 57 and 5 / 7 pairs are two runs: one picture, `binary_blobs`, is drawn unseeded.) Also through `wmapp.extract(path,
mode="lsb")` and `mode="auto"` on the same 120 files written as PNG: `found=True` on 57 before, 0 after, in both modes.

Read this as: the printable check alone, which is a one-line change, takes 56 to 46 and leaves the rotated case at 22 of 24,
because what remains is mostly **one printable character** (`@`, `_`, `F`, `a`, `p`). Those get through the old corroboration
too (rule D: it compared only the neighbour's *payload*, 8 matching bits for a one-character payload). What removes them is
comparing the whole neighbour copy, header included (40+ matching bits for one character), and not returning a lone candidate.
**On this corpus the printable check adds nothing once that is done** (rule C is also 0); it is kept because it is the same
check the spread decoder uses, it blocks a repeated control-byte payload on periodic images (`tests/test_lsb_junk.py`
constructs one), and it costs nothing measured here. Its price: an LSB payload with a control character other than tab, newline
or carriage return no longer reads back (and `embed_invisible` refuses to write one).

Synthetic check (`tests/test_lsb_junk.py`): a smooth 640x480 picture rotated 2°, 20 seeds, old reader 20 of 20 "found" (`'\x7f'`,
`'%'`, `'\x10'`, `'w'`, ...), new reader 0 of 20; with JPEG 90 after the rotation the same, 20 and 0.

## What it costs (stamped pictures)

8 pictures x 6 payloads (1, 3 and 11 characters, a 10-character ID shape, 22 characters of Vietnamese, 300 characters with tab and
newline) x 4 states (as is, top 10 rows cropped, bottom 80% cropped, top 10 rows painted over) = 192 reads: **192 / 192 with the old
reader and 192 / 192 with the new** (`bench/experiments/lsb_junk.py` repeats 5 of the payloads on the new reader: 160 / 160).
Rotated 2° or JPEG 95 (the mark is destroyed): before, the reader returned a wrong string on 8 / 8 and 4 / 8 pictures per payload;
after, `None`.

What is lost, measured and expected:

- **Fewer than two full copies of the payload.** A stamped image of 1.2 or 1.8 copies' worth of pixels was read before and is not
  now; 2.2 copies and more read. For a 10-character ID that is under 224 pixels, for 300 characters about 6 000 pixels.
  `embed_invisible` now refuses such an image with a `ValueError` instead of writing a mark that cannot be read (issue 3 below).
- **A width crop that leaves fewer than two adjacent copies inside a row.** 22-character text, left 7 columns cropped, 8
  pictures: 6 / 8 read before (and 2 of the other pictures returned a *corrupted* string, `'Bản quyền © Kiobp\x19\x18\x19\x1b\x00'`),
  5 / 8 read now with no corrupted string. The lost read is a 377-pixel-wide picture (one copy of the payload is 208+ bits; the old
  rule accepted it on its payload alone, 8L matching bits). A 300-character payload under a left-7-columns crop is 0 / 8 both before and after.
- **Control characters** other than tab / newline / carriage return in an LSB payload do not read back.

## What was not measured

- The 43 real photos of the report (the same effect is expected, since the junk comes from the structure of the low bit, but the
  25 / 43 figure was not reproduced; mine is 47% on sample pictures).
- Camera photos from phones, screenshots, scans, or other file formats than the ones above.
- Crops of stamped copies at the scale of the 560-run experiment in `docs/known-limitations.md`; that figure (38 of 560, "mostly from
  the LSB layer") is the old one. The share from the spread layer's text decoder is untouched by this change.
- Whether the printable check matters on real pictures (0 difference here).

## Issue 3: an image too small for the payload was stamped with the payload cut off

Reproduce: `wmapp.watermark(img, out, text="@me", stamp_id=True, invisible=True, invisible_mode="lsb", ledger=...)` on a noise PNG,
then `wmapp.extract(out, mode="lsb")` (a 112-bit ID; `embed_invisible` tiles header + payload into the red channel's low bits and
used to cut it off at the last pixel).

| image | pixels | before: embed / ledger layers / `extract` | now |
|---|---|---|---|
| 10x10 | 100 | no error / `['lsb', 'metadata']`, status `done` / **found=False** | `ValueError`, ledger row `failed`, layers `[]`, no output file |
| 10x11 | 110 | same, found=False | `ValueError` |
| 12x12 | 144 | no error / `lsb` / found=True (one copy, the lone-copy fallback) | `ValueError` (one copy is not enough since the fix above) |
| 15x15 | 225 | found=True | found=True |
| 16x14 | 224 (exactly two copies) | found=True | found=True |
| 20x20 | 400 | found=True | found=True |

`spread` on the same 10x10: `ValueError` (1 usable 8x8 block, 112 bits needed), ledger row `failed`, before and after. Through the CLI
`watermark.py ... --invisible-mode lsb --id` on a 10x10: exit 0 and `Saved:` before; exit 1 and the same `ValueError` text (as a
traceback, like spread) now.

`tests/test_invisible.py` pins: the 10x10 ID raises, the message gives the pixel count and the count needed, the floor is exactly two
copies for five payload lengths (`need - 1` pixels raises, `need` reads), 24x24 sizes x two payloads - the embed either raises or the
payload reads back whole, never both silent and unread - the same refusal as spread, an empty text unchanged, a control-character
payload refused, and the API path (ledger row `failed`, no output file; the smallest fitting image stamped, recorded and read back).

Not changed, and worth knowing: `serve.py` has no mapping for a `ValueError` out of the embedder, so a too-small upload comes back as
HTTP 500 `internal: ValueError: Image too small ...` - for `spread` before this change, and for `lsb` now (read in the code, the
server was not run). A 422 like `SpecError` gets would be the right status for a user error; not done here.

What was not measured: images where the ID is the only carrier (a small JPEG with `--id` and lsb: the lossy-format warning and the
metadata layer are unchanged by this) and the web page's own handling of that 500.
