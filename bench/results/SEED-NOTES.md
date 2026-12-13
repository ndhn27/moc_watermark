# `--ss-seed` is a seed, not a key - what it would cost to make it one

Reproduce: `python3 bench/experiments/seed_study.py all` (needs `pip install scikit-image`; Pillow 13.0.0, numpy 2.x; about 4
minutes on 2 CPUs, 1 with `--quick`). The reader and embedder are `wmcore/spread.py`; the tests that pin the name, the aliases and
the wording of the warnings are `tests/test_ss_seed_rename.py`.

## What was reported

1. The value called `ss_key` picks one of at most 2^16 sequences (200,000 keys gave 62,409 distinct ones).
2. A wrong key still read the ID on 24.5%, 41.2% and 32% of three real photos; the README said "about 1 in 4".
3. A `--batch` run shares one key by default. The author had said the key is not a secret, so: drop the name "key", warn harder.

Done: renamed to `ss_seed` / `--ss-seed` (the old name is still accepted everywhere input is read), help text, the generated-seed
note, the web page, README and docs now say what it is and give the numbers below. The rest of this note is about the two things
that were *not* changed, and why.

## Measured

**Sequences.** 200,000 consecutive seeds -> 62,409 distinct sequences; 200,000 random 32-bit seeds -> 62,505 (at most 65,536 exist:
the sequence is 16 signs, one per embedding coefficient). The inner product of two random sequences is > 0 for 40.4% of pairs,
= 0 for 19.5%, < 0 for 40.1% (theory: 40.2 / 19.6 / 40.2).

**A wrong seed still reads the ID** (1,200 random wrong seeds per picture; intact lossless copy; default adaptive strength):

| picture | size | blocks | wrong seeds that read the real ID |
|---|---|---|---|
| astronaut | 512x512 | 4,096 | 15.4% |
| chelsea | 451x300 | 2,072 | 26.6% |
| coffee | 600x400 | 3,750 | 19.4% |
| rocket | 640x427 | 4,240 | 18.0% |
| astronaut x2 | 1024x1024 | 16,384 | 38.5% |
| chelsea x2 | 902x600 | 8,400 | 40.0% |
| coffee x2 | 1200x800 | 15,000 | 40.2% |
| rocket x2 | 1280x854 | 16,960 | 40.9% |

Why it levels off near 40%: every block spreads against the same sequence and the reader sums correlations over all repeats, so a
wrong seed whose sequence overlaps the real one positively (40.2% of seeds) gets the overlap amplified once there are enough
repeats; a negative overlap flips every bit, which the ID's check characters reject; a zero overlap reads nothing. Split by the sign
of the overlap (600 wrong seeds): coffee - positive 247/248 read, zero 0/109, negative 0/243; Hubble - 227/227, 0/112, 0/261.
**It is not a hard ceiling.** Retina - positive 224/224, **zero 36/107 (33.6%)**, negative 0/269, and 48.5-49.2% of all wrong
seeds read it. That picture has large black areas; where pixels clip, the pattern that is actually written is distorted (a pixel
cannot go below 0), and a distorted pattern correlates with some sequences that are orthogonal to the real one. (A reading of
the mechanism consistent with the split above, not tested on its own.) The reviewer's 24.5 / 41.2 / 32% sit in the range below. The
README's "about 1 in 4" was for text payloads and said nothing about IDs.

**After JPEG or a resize** (`seed_study.py attacks`; 400 wrong seeds per cell; the shared-sequence design at its default adaptive
strength; a resize is undone with the same filter before reading, so this is what the attack does to the mark, not what the
reader's search can recover). Each cell: does the right seed still read the ID / share of wrong seeds that read it. The nine
pictures: the four above, china and flower (scikit-learn's camera photos), raccoon (scipy), Hubble deep field and retina
(scikit-image; not ordinary photographs).

At 2x (0.5-8 MP, 8,400-123,904 blocks):

| picture | lossless | JPEG 90 | JPEG 75 | JPEG 50 | resize 0.8 | resize 0.5 |
|---|---|---|---|---|---|---|
| astronaut | yes / 39.5% | yes / 37.2% | yes / 30.0% | yes / 19.0% | yes / 28.0% | yes / 15.5% |
| chelsea | yes / 39.8% | yes / 32.2% | yes / 6.2% | NO / 0.0% | yes / 29.5% | yes / 26.5% |
| coffee | yes / 41.8% | yes / 40.8% | yes / 32.5% | yes / 26.5% | yes / 27.2% | yes / 16.2% |
| rocket | yes / 41.2% | yes / 37.0% | yes / 22.5% | yes / 15.5% | yes / 25.2% | yes / 17.2% |
| china | yes / 26.5% | yes / 25.8% | yes / 25.2% | yes / 21.8% | yes / 18.5% | yes / 8.5% |
| flower | yes / 36.5% | yes / 32.2% | yes / 19.2% | yes / 8.5% | yes / 21.2% | yes / 11.0% |
| raccoon | yes / 40.2% | yes / 45.0% | yes / 42.8% | yes / 37.2% | yes / 35.2% | yes / 30.0% |
| hubble | yes / 38.2% | yes / 39.0% | yes / 43.5% | yes / 40.5% | yes / 34.0% | yes / 26.5% |
| retina | yes / 48.5% | yes / 49.2% | yes / 23.0% | NO / 1.5% | yes / 38.2% | yes / 33.5% |
| **all nine** | 9/9 / **39.1%** | 9/9 / **37.6%** | 9/9 / **27.2%** | 7/9 / **18.9%** | 9/9 / **28.6%** | 9/9 / **20.6%** |

At the native size (0.1-2 MP, 2,072-30,976 blocks): all nine - lossless 9/9 / **23.3%**, JPEG 90 9/9 / **22.7%**, JPEG 75 9/9 /
**16.6%**, JPEG 50 8/9 / **9.6%**, resize 0.8 9/9 / **15.3%**, resize 0.5 9/9 / **8.2%** (per picture: `seed_study.py attacks
--scale 1`; the cells run from 0.0% - chelsea at JPEG 50, where the right seed no longer reads either - to 46.5% - retina at
JPEG 90).

So damage lowers the leak without removing it: on raccoon and Hubble (3 MP) a wrong seed still read the ID 43-44% of the time after
JPEG 75 and 34-35% after a 0.8 resize; on retina 23% and 38%. The right seed itself stops reading only at JPEG 50 - chelsea at both
sizes and retina at 2x - and there the wrong seeds read nothing either.

**What a ledger full of seeds costs `extract`** (1200x800 picture, ID in a spread mark, ledger only, no `--ss-seed`):

| seeds in the ledger | ID read, its seed newest | ID read, its seed oldest | a picture with no mark (every seed tried) |
|---|---|---|---|
| 1 | 0.1 s | 0.1 s | 0.2 s |
| 10 | 0.1 s | 0.2 s | 0.6 s |
| 100 | 0.1 s | 0.2 s | 4.5 s |
| 500 | 0.1 s | 0.1 s | 21.7 s |

Reading a picture that has a mark stays cheap however many seeds there are (the first seed that overlaps positively reads the ID,
and 40% do). Finding out that a picture has *no* mark costs about 43 ms per recorded seed.

**A per-block keyed sequence (throw-away prototype, same strength, flat alpha 12, ~1 MP, 300 wrong keys each):**

| picture | blocks | shared: wrong key reads | keyed: right key BER | keyed: wrong key reads | keyed: wrong-key BER | crop, reader not told where | crop, reader told |
|---|---|---|---|---|---|---|---|
| astronaut | 16,384 | 42.0% | 0.000 | 0.0% | 0.507 | 0.482 | 0.000 |
| chelsea | 8,400 | 41.0% | 0.000 | 0.0% | 0.500 | 0.518 | 0.000 |
| coffee | 15,000 | 37.0% | 0.000 | 0.0% | 0.502 | 0.509 | 0.000 |
| rocket | 16,960 | 41.0% | 0.000 | 0.0% | 0.501 | 0.473 | 0.000 |

(BER = share of the payload's bits read wrong; 0.000 = the ID is read, ~0.5 = nothing is read. The shared design read the ID from the
same block-aligned crop - 40 rows and 56 columns off - on all four pictures.) A keyed reader that is not told where the crop sits
must try every offset, and the original's width: 16,960 offsets for the 1280x854 picture at 12 ms each is 3 minutes per picture per
key with the width known.

**The keyed prototype under JPEG and resize** (`seed_study.py keyed-attacks`; flat alpha 12; 60 wrong keys; the six pictures of
8,400-16,960 blocks): the shared design reads the ID with the right seed in all 36 cells (6 pictures x lossless, JPEG 90 / 75 / 50,
resize 0.8 / 0.5), and the keyed prototype reads it with the right key in all 36 (BER 0.000), with wrong keys at BER 0.493-0.513
everywhere. So per-block keying does not cost JPEG or resize robustness at the same strength - what it costs is the crop (and
any other change that moves the block grid) as measured above.

## Decisions

**The batch default stays one shared seed.** A different seed per file would not make the mark any more secret: there are 65,536
patterns to try and 40% of wrong ones read it anyway. What it would cost is real: a picture without a mark takes ~43 ms per recorded
seed to rule out (22 s at 500 files, 7 minutes at 10,000), and the ledger lists one more seed per file. Whoever wants different
patterns per file can pass `--ss-seed` per run; the generated-seed note says the batch shares it.

**It is not made a key.** A real key needs a sequence that is not the same in every block, and the table shows both halves of that
bargain: wrong keys read 0% instead of ~40%, and a cropped picture reads nothing unless the reader is told - or searches for - where it
sits. That is the design `wmcore/spread.py` says an earlier version had and dropped because it "silently failed to decode any cropped
image"; the crop re-alignment search (`resync`), the repost tests and the README's crop claims all depend on the position-free
sequence. Going back is a format change (marks already written stop being readable) plus a new search, so it is a separate piece
of work with its own benchmark, not a rename. What `ss_seed` can honestly be is a label that selects a pattern.

## Not measured

Pictures from phone cameras: the bundled pictures are scikit-image's, scikit-learn's two camera photos, scipy's raccoon and two
scientific images, not modern 12 MP phone output (HDR, sharpening, heavy denoising). `seed_study.py leak|attacks|keyed-attacks
--images DIR` runs the same measurements on your own pictures (first 8 of a directory, native size); the reviewer's 24.5 / 41.2 /
32% on three of their own photos is the only phone-photo data so far, and it sits inside the 15-49% range measured here. A resize
that is not undone (the reader then needs its resize search, which is what finds the scale); the crop re-alignment search on
wrong seeds beyond the 54 of 60 sample in `CROP-NOTES.md` section 5; the keyed prototype on the three pictures above 20,000
blocks and under a crop plus JPEG; a smarter keyed design than per-block signs (for example a keyed template used only to
re-align, with a shared sequence for the payload).
