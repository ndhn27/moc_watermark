"""`ss_key` / `--ss-key` is now `ss_seed` / `--ss-seed`. The value was never a key: it picks one of at most 65,536 +-1
spreading sequences (16 signs, one per embedding coefficient), and a wrong value still reads the mark - measured on
real photos, 16-26% of random wrong seeds read a real ID on 0.3 MP pictures and 38-41% on 1 MP ones.

What is pinned here: the old name is still accepted wherever input is read (Python kwargs, a JSON/HTTP spec, the CLI
flag), the new name is the only one shown, an existing ledger keeps working, and the places that tell a user about the
seed say plainly that it is not a secret."""

import io
import json

import numpy as np
import pytest
from PIL import Image

import wmapp
from wmapp import options as O
from wmcore import spread


def _photo(path, size=(320, 240), seed=2):
    rng = np.random.default_rng(seed)
    Image.fromarray(np.clip(rng.normal(120, 40, (size[1], size[0], 3)), 0, 255).astype(np.uint8), "RGB").save(path)
    return str(path)


# --- the old name is still accepted as input ---------------------------------------------------------------

def test_the_spec_accepts_the_old_name_as_a_kwarg_a_mapping_and_for_extraction():
    assert O.WatermarkSpec(text="x", ss_key=5).ss_seed == 5
    assert O.WatermarkSpec.from_mapping({"text": "x", "ss_key": 6}).ss_seed == 6
    assert O.ExtractSpec(ss_key=7).ss_seed == 7
    assert O.WatermarkSpec(text="x", ss_seed=9).replace(ss_seed=10).ss_seed == 10      # replace() uses the new name


@pytest.mark.parametrize("build", [
    lambda: O.WatermarkSpec(text="x", ss_key=1, ss_seed=2),
    lambda: O.WatermarkSpec.from_mapping({"text": "x", "ss_key": 1, "ss_seed": 2}),
    lambda: O.ExtractSpec(ss_key=1, ss_seed=2),
])
def test_giving_both_names_is_an_error_not_a_silent_choice(build):
    with pytest.raises(wmapp.SpecError, match="former name of ss_seed"):
        build()


def test_the_old_name_is_not_in_the_schema_only_the_new_one():
    names = {o["name"] for o in wmapp.schema()["watermark"]} | {o["name"] for o in wmapp.schema()["extract"]}
    assert "ss_seed" in names and "ss_key" not in names


def test_watermark_and_extract_work_with_either_name(tmp_path):
    src = _photo(tmp_path / "in.png", size=(480, 360))
    outs = []
    for name, ext_kw in (("ss_seed", "ss_seed"), ("ss_key", "ss_key")):
        out = str(tmp_path / f"{name}.png")
        wmapp.watermark(src, out, text="@me", seed=1, invisible=True, invisible_mode="spread", **{name: 4242})
        found = wmapp.extract(out, mode="spread", **{ext_kw: 4242})
        assert found.found and found.text == "@me" and found.scheme == "spread"
        outs.append(open(out, "rb").read())
    assert outs[0] == outs[1], "the same value under either name embeds the identical file"


def test_results_keep_the_old_attribute_and_key_as_a_deprecated_copy(tmp_path):
    src = _photo(tmp_path / "in.png", size=(480, 360))
    r = wmapp.watermark(src, str(tmp_path / "o.png"), text="@me", invisible=True, invisible_mode="spread", ss_seed=77)
    assert r.ss_seed == 77 and r.ss_key == 77
    assert r.to_dict()["ss_seed"] == 77 and r.to_dict()["ss_key"] == 77


def test_a_batch_result_keeps_the_old_attribute_too_and_shares_one_seed(tmp_path):
    (tmp_path / "in").mkdir()
    for i in range(2):
        _photo(tmp_path / "in" / f"p{i}.png", size=(480, 360), seed=i)
    spec = wmapp.WatermarkSpec(text="@me", invisible=True, invisible_mode="spread")
    batch = wmapp.watermark_batch(str(tmp_path / "in"), str(tmp_path / "out"), spec, workers=1)
    assert batch.ok and len(batch.results) == 2
    assert isinstance(batch.ss_seed, int) and batch.ss_key == batch.ss_seed
    assert {r.ss_seed for r in batch.results} == {batch.ss_seed}, "every file of a batch run shares the one seed"
    assert batch.to_dict()["ss_key"] == batch.to_dict()["ss_seed"] == batch.ss_seed


# --- an existing ledger keeps working -----------------------------------------------------------------------

def test_a_ledger_written_before_the_rename_still_reads_and_its_spec_still_parses(tmp_path):
    src = _photo(tmp_path / "in.png", size=(480, 360))
    led = str(tmp_path / "l.sqlite3")
    r = wmapp.watermark(src, str(tmp_path / "o.png"), text="x", stamp_id=True, ledger=led, invisible=True,
                        invisible_mode="spread", ss_seed=4321)
    ledger = wmapp.Ledger(led, create=False)
    rec = ledger.lookup(r.wm_id)
    assert rec["ss_seed"] == 4321 and rec["ss_key"] == 4321      # the column kept its name; both read the same
    assert ledger.spread_keys() == [4321]
    old_spec = dict(rec["spec"], ss_key=rec["spec"].pop("ss_seed"))       # what a pre-rename ledger stored
    assert wmapp.WatermarkSpec.from_mapping(old_spec).ss_seed == 4321
    found = wmapp.extract(str(tmp_path / "o.png"), ledger=led)           # no seed given: the ledger's is tried
    assert found.found and found.wm_id == r.wm_id


# --- what the user is told ----------------------------------------------------------------------------------

def test_the_generated_seed_note_says_it_is_not_a_secret_and_that_a_batch_shares_it(tmp_path):
    src = _photo(tmp_path / "in.png", size=(480, 360))
    r = wmapp.watermark(src, str(tmp_path / "o.png"), text="@me", invisible=True, invisible_mode="spread")
    (note,) = [n for n in r.notes if n.code == "ss_seed_generated"]
    assert note.data["ss_seed"] == r.ss_seed
    for fragment in ("NOT a secret key", "65,536", "Anyone can read the mark without it", "shares", "--ss-seed"):
        assert fragment in note.message, fragment
    assert "--ss-key" not in note.message


def test_the_option_help_says_the_same_and_names_the_old_flag():
    help_text = " ".join(next(o for o in wmapp.OPTIONS if o.name == "ss_seed").help.split())
    assert "NOT a secret key" in help_text and "65,536" in help_text and "formerly --ss-key" in help_text
    assert "15-27%" in help_text and "38-41%" in help_text


# --- the claims in the warnings are the ones the code produces --------------------------------------------

def test_a_32_bit_seed_selects_one_of_at_most_65536_sequences():
    seqs = {tuple(spread._ss_pn_vector(k, 16).astype(int)) for k in range(20_000)}
    assert len(seqs) <= 2 ** 16
    assert len(seqs) > 15_000, "...and they are spread over most of them, not a handful"
    assert len({tuple(spread._ss_pn_vector(k, 16).astype(int)) for k in range(200_000)}) == 62_409


def test_a_wrong_seed_whose_sequence_overlaps_the_real_one_reads_the_mark(tmp_path):
    """The mechanism behind 'a wrong seed still reads it': pick a wrong seed with a clearly positive overlap and one with
    a negative overlap. Same picture, same mark."""
    from wmcore import wmid
    img = Image.open(_photo(tmp_path / "in.png", size=(640, 480))).convert("RGBA")
    real, wm = 20261113, wmid.generate()
    marked = spread.embed_spread_spectrum(img, wm, real, alpha=12.0).convert("RGB")
    pn_real = spread._ss_pn_vector(real, 16)
    positive = negative = None
    for k in range(1, 5000):
        overlap = float(pn_real @ spread._ss_pn_vector(k, 16))
        if overlap >= 8 and positive is None:
            positive = k
        if overlap <= -8 and negative is None:
            negative = k
        if positive and negative:
            break
    got = dict(spread.spread_spectrum_block_correlations_multi(marked, [real, positive, negative]))
    assert spread.find_spread_spectrum_id(got[real]) == wm
    assert spread.find_spread_spectrum_id(got[positive]) == wm, "a wrong seed that overlaps positively reads the real ID"
    assert spread.find_spread_spectrum_id(got[negative]) is None, "a negative overlap flips the bits, which the ID's check rejects"
