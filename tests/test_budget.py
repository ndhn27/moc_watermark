"""The search budget (wmcore/budget.py): counted in reference seconds from a cost model, not read off the clock.

Why: the crop / resize searches used to stop at a wall-clock deadline, so whether a copy read depended on the machine (fast
CPU: found; slow or busy CPU: "inconclusive"), and a test that raced a 1.2 s clock passed in one sandbox and failed on a
faster CI runner. These tests pin the properties that make the budget machine-independent.
"""

import os
import time

import numpy as np
import pytest
from PIL import Image

import wmapp
import wmcore
from wmcore import budget, resync

CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cli")


def _photo(w=320, h=240, seed=0):
    rng = np.random.default_rng(seed)
    small = rng.random((h // 8 + 1, w // 8 + 1, 3)).astype(np.float32)
    big = np.asarray(Image.fromarray((small * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC), np.float32)
    big += rng.normal(0, 4, big.shape)
    return Image.fromarray(np.clip(big, 0, 255).astype(np.uint8))


# --- the Budget itself ----------------------------------------------------------------------------------------------

def test_a_budget_is_spent_by_charging_it():
    b = wmcore.Budget(1.0)
    assert not b.exhausted() and b.remaining() == pytest.approx(1.0)
    b.charge(0.4)
    assert not b.exhausted() and b.remaining() == pytest.approx(0.6) and b.spent == pytest.approx(0.4)
    b.charge(0.6)
    assert b.exhausted() and b.remaining() == 0.0


@pytest.mark.parametrize("limit", [0, 0.0, -1.0])
def test_a_zero_or_negative_budget_is_exhausted_before_anything_is_done(limit):
    assert wmcore.Budget(limit).exhausted()


def test_no_limit_is_never_exhausted_but_still_counts():
    b = wmcore.Budget(None)
    b.charge(1e9)
    assert not b.exhausted() and b.remaining() is None and b.spent == 1e9


def test_a_child_budget_charges_its_parent_and_is_stopped_by_either():
    parent = wmcore.Budget(10.0)
    child = parent.child(4.0)
    child.charge(3.0)
    assert parent.spent == pytest.approx(3.0) and child.spent == pytest.approx(3.0)
    assert child.remaining() == pytest.approx(1.0)                           # its own limit is the tighter one
    parent.charge(6.5)                                                       # the parent's other spending...
    assert child.remaining() == 0.5 and not child.exhausted()                # ...now makes the parent the tighter one
    parent.charge(0.5)
    assert child.exhausted() and parent.exhausted()
    only_child = wmcore.Budget(10.0).child(1.0)
    only_child.charge(1.0)
    assert only_child.exhausted() and not only_child.parent.exhausted()      # the child can run out alone


def test_as_budget_takes_numbers_none_and_budgets():
    assert wmcore.as_budget(3).limit == 3.0
    assert wmcore.as_budget(None).limit is None
    b = wmcore.Budget(2.0)
    assert wmcore.as_budget(b) is b


def test_every_unit_of_work_has_a_positive_cost_that_grows_with_the_work():
    assert budget.cost_prescreen() > 0 and budget.cost_refine_step() > 0
    assert budget.cost_sweep_step(1) < budget.cost_sweep_step(10)
    for cost in (budget.cost_full_read, budget.cost_resample, budget.cost_decode):
        assert 0 < cost(1e5) < cost(1e7)
    assert 0 < budget.cost_rescale_patch(160) < budget.cost_rescale_patch(640)


# --- the searches do not read the clock ------------------------------------------------------------------------------

@pytest.mark.parametrize("rel", ["wmcore/budget.py", "wmcore/resync.py", "wmcore/rescale.py", "wmapp/extraction.py"])
def test_the_search_code_does_not_look_at_the_clock(rel):
    src = open(os.path.join(CLI, rel), encoding="utf-8").read()
    assert "import time" not in src and "monotonic" not in src and "perf_counter" not in src


def _slow_down(monkeypatch, module, name, seconds=0.0008):
    """Make `module.name` slower by `seconds` per call: a slower machine, as far as the clock can tell."""
    real = getattr(module, name)

    def slowed(*args, **kwargs):
        time.sleep(seconds)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, slowed)


def test_the_scale_search_ends_the_same_way_on_a_slower_machine(monkeypatch):
    img = _photo(320, 240)
    keys = [101, 102]
    first = resync.find_spread_spectrum_id_resync_scaled(img, keys, max_seconds=wmcore.Budget(0.6))
    spent = wmcore.Budget(0.6)
    resync.find_spread_spectrum_id_resync_scaled(img, keys, max_seconds=spent)
    assert first.budget_exhausted                                               # (the budget really does cut this search)
    _slow_down(monkeypatch, resync, "_ratio")
    _slow_down(monkeypatch, resync, "_patch_at")
    slow_spent = wmcore.Budget(0.6)
    slow = resync.find_spread_spectrum_id_resync_scaled(img, keys, max_seconds=slow_spent)
    assert slow == first
    assert slow_spent.spent == spent.spent                                      # to the last charge


def test_the_crop_search_reads_exactly_as_many_keys_as_the_budget_pays_for(monkeypatch):
    img = _photo(320, 240, seed=3)
    keys = list(range(500, 520))
    read = budget.cost_full_read(img.width * img.height)
    setup = budget.cost_resample(img.width * img.height)
    tried = []
    real_pattern = resync.key_pattern
    monkeypatch.setattr(resync, "key_pattern", lambda key: (tried.append(key), real_pattern(key))[1])

    # limit = setup + 3.5 reads: the 4th key still starts (3 reads paid, budget not spent), the 5th does not
    limit = setup + 3.5 * read
    r = resync.find_spread_spectrum_id_resync(img, keys, orientations=("none",), prescreen=False, max_seconds=limit)
    assert r.budget_exhausted and len(tried) == 4

    tried.clear()
    _slow_down(monkeypatch, resync, "shift_scores")                              # a slower machine: the same four keys
    r2 = resync.find_spread_spectrum_id_resync(img, keys, orientations=("none",), prescreen=False, max_seconds=limit)
    assert r2.budget_exhausted and len(tried) == 4 and r2 == r


def test_the_budget_never_turns_a_miss_into_a_read():
    img = _photo(320, 240, seed=5)
    r = resync.find_spread_spectrum_id_resync(img, [7], max_seconds=0)
    assert r.text is None and r.budget_exhausted                                # not "no mark here" but "did not look"


# --- --rescale: one budget for everything done to an image ---------------------------------------------------------

def test_the_rescale_budget_is_one_pot_and_the_scale_search_gets_at_most_its_share(tmp_path, monkeypatch):
    from wmapp import extraction
    path = str(tmp_path / "plain.png")
    _photo(320, 240, seed=9).save(path)
    parents, children = [], []

    real_budget = extraction._rescale_budget
    monkeypatch.setattr(extraction, "_rescale_budget", lambda spec: (parents.append(real_budget(spec)), parents[-1])[1])
    real_scaled = wmcore.find_spread_spectrum_id_resync_scaled

    def record(img, keys, **kwargs):
        children.append(kwargs["max_seconds"])
        return real_scaled(img, keys, **kwargs)

    monkeypatch.setattr(wmcore, "find_spread_spectrum_id_resync_scaled", record)

    res = wmapp.extract(path, use_ledger=False, ss_seed=12345, rescale=True, rescale_budget_seconds=2.0)
    assert res.wm_id is None and res.budget_exhausted
    (pot,), (child,) = parents, children
    assert child.parent is pot and child.limit == pytest.approx(2.0 * extraction._SCALE_SEARCH_SHARE)
    assert 0 < child.spent < child.limit + 0.1                                   # (stops within a step of its share)
    assert pot.spent >= 2.0 > child.spent                                        # the established search got the rest, and used it

    again = wmapp.extract(path, use_ledger=False, ss_seed=12345, rescale=True, rescale_budget_seconds=2.0)
    assert (again.budget_exhausted, again.scaled_keys_reached) == (res.budget_exhausted, res.scaled_keys_reached)
    assert parents[1].spent == pot.spent and children[1].spent == child.spent    # the same work, to the last charge
