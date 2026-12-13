"""Unit tests for wmcore.derive_seed() - the deterministic per-item seed
offset shared by batch mode (per-file) and video's per-segment jitter
refresh (per-segment-index). Both need the same two guarantees: reproducible
given the same (base_seed, key), and (in practice) different across keys so
several items sharing a base seed don't all get an identical, more easily
averaged-out pattern.
"""

import os
import zlib

import wmcore


def test_none_base_seed_passes_through():
    # No base seed means "fresh randomness every run" for the caller -
    # derive_seed must not turn that into a pinned value.
    assert wmcore.derive_seed(None, 0) is None
    assert wmcore.derive_seed(None, "some_file.png") is None


def test_reproducible_for_same_base_and_key():
    a = wmcore.derive_seed(42, 3)
    b = wmcore.derive_seed(42, 3)
    assert a == b


def test_different_keys_usually_differ():
    base = 42
    values = {wmcore.derive_seed(base, key) for key in range(10)}
    assert len(values) == 10


def test_different_base_seeds_differ_for_same_key():
    assert wmcore.derive_seed(1, "clip.mp4") != wmcore.derive_seed(2, "clip.mp4")


def test_accepts_non_string_keys_like_segment_indices():
    # video.py passes an int segment index directly; watermark.py passes a
    # filename string - both need to work without the caller stringifying it.
    assert wmcore.derive_seed(10, 5) == wmcore.derive_seed(10, "5")


def _old_derive_seed(base_seed, key):
    return base_seed + (zlib.crc32(str(key).encode("utf-8")) % 100000)


def test_a_batch_of_a_thousand_files_gets_a_thousand_different_seeds():
    # The old base + crc32 % 100000 gave 996 distinct seeds for these names (4 files shared a pattern with another file);
    # by the birthday bound a batch of 1000 has a 99% chance of at least one such pair.
    names = [f"IMG_{i:04d}.jpg" for i in range(1000)]
    assert len({_old_derive_seed(42, n) for n in names}) < 1000
    assert len({wmcore.derive_seed(42, n) for n in names}) == 1000
    assert len({wmcore.derive_seed(42, n) for n in (f"clip_{i}.mp4" for i in range(20000))}) == 20000


def test_neighbouring_base_seeds_give_unrelated_families():
    # base + offset made seeds 7 and 8 share 32 of their first 2000 derived values; they share none now.
    a = {wmcore.derive_seed(7, k) for k in range(2000)}
    b = {wmcore.derive_seed(8, k) for k in range(2000)}
    assert not a & b


def test_derived_seeds_are_pinned_so_the_same_seed_reproduces_the_same_grid_across_versions():
    # SHA-256 over text: the same on every platform and Python version. A change here changes every batch's visible grid.
    assert wmcore.derive_seed(42, "a.png") == 277315969762650
    assert wmcore.derive_seed(7, 3) == 3363168622619
    assert 0 <= wmcore.derive_seed(-5, "x") < 2 ** 48                  # any int base seed is accepted


def test_the_hidden_mark_key_of_a_video_segment_is_the_frozen_crc32_offset():
    # Already-stamped videos are decoded by recomputing this from the ledger's base key: it must never change.
    assert wmcore.derive_segment_key(None, 3) is None
    assert wmcore.derive_segment_key(5, 3) == 5 + zlib.crc32(b"3") % 100000 == 15616
    assert wmcore.derive_segment_key(10, 5) == wmcore.derive_segment_key(10, "5")


def test_video_derives_its_hidden_keys_with_the_frozen_function_and_only_its_visible_seeds_with_the_new_one():
    src = open(os.path.join(os.path.dirname(__file__), "..", "cli", "video.py"), encoding="utf-8").read()
    assert "derive_seed(ss_seed" not in src
    assert src.count("derive_segment_key(ss_seed") == 3                # 2 on the embedding side, 1 when reading
