"""A search budget that does not depend on the machine.

The crop / resize searches (resync.py, rescale.py) used to stop at a wall-clock deadline. That made the RESULT depend on
the machine: the same copy of the same image read on a fast CPU and came back "inconclusive" on a slow one (or the other
way round, with a busy CPU, a debugger, a laptop on battery). A test that raced a real 1.2 s budget against a 6-key sweep
round passed in the sandbox and failed on a faster CI runner.

A `Budget` counts **reference seconds** instead: every unit of work the searches do (one sweep step, one refinement step,
one full-image read, ...) is charged a fixed cost from the model below, and the search stops when the sum reaches the
limit. The model is calibrated once (`bench/results/LATVAT-NOTES.md` has the measurement), so one reference second is about
one real second on the machine it was calibrated on (a plain single-core cloud container), and a faster or slower machine
simply finishes the same amount of work sooner or later. The same input, keys and budget always do the same work and end
the same way, whatever the machine and whatever else it is doing.

What this does NOT do: bound the real running time. On a machine twice as slow a 20-reference-second search takes about
40 s. The estimate also ignores things the model does not know about (the time to load the picture, a bigger or smaller
image than the calibration range, memory pressure); it is a model, not a stopwatch.

A budget running out only ever ends the search early. It never relaxes what a read has to satisfy, so it can turn a real
mark into "inconclusive", never into a wrong ID (the same guarantee the wall-clock budget gave).
"""

from typing import Optional

# --- the cost model: reference seconds per unit of work ---------------------------------------------------------------
# Measured with bench-style micro-timings (best of several runs) on the calibration machine and rounded UP a little, so
# that a model error errs towards "stops a bit sooner" rather than "runs far past the budget". See LATVAT-NOTES.md.
_FULL_READ_FIXED = 0.013          # one (key, grid offsets) read of a luma plane: fixed part...
_FULL_READ_PER_MP = 0.0045        # ...and per megapixel (15-18 ms at 1 MP, 31 ms at 4 MP, 67 ms at 12 MP)
_PRESCREEN = 0.0004               # the 320 px pre-screen of one (key, orientation)
_SWEEP_STEP_FIXED = 0.0003        # one candidate scale of the sweep: resampling the patch (0.05-0.7 ms)...
_SWEEP_STEP_PER_KEY = 0.0005      # ...and filtering it for each key (0.5-0.6 ms at 384 px)
_REFINE_STEP = 0.002              # one refinement step (a 512 px patch: 1.3-1.9 ms)
_RESAMPLE_PER_MP = 0.0015         # resampling a whole luma plane (1.2-1.5 ms per source megapixel)
_RESCALE_PATCH_PER_MP = 0.11      # rescale.py's statistic on a patch: ~0.11 s per MEGAPIXEL OF PATCH (3 ms at 160 px,
                                  # 12-13 ms at 320 px, 40-44 ms at 640 px, 88-90 ms at 960 px)
_DECODE_PER_MP = 0.0075           # resize to a trial width + block correlations + decode: 6.4-7.9 ms per megapixel


class Budget:
    """`Budget(seconds)`: `seconds` reference seconds (None: unlimited). `charge()` what was done, `exhausted()` before
    doing more. A budget made with `child()` also charges its parent, and is exhausted when either is.

    Exhausted means "spent >= limit", so a limit of 0 (or less) is exhausted before anything is done, which is how
    "do not search at all" is spelled."""

    __slots__ = ("limit", "spent", "parent")

    def __init__(self, seconds: Optional[float], parent: "Budget" = None):
        self.limit = None if seconds is None else float(seconds)
        self.spent = 0.0
        self.parent = parent

    def child(self, seconds: Optional[float]) -> "Budget":
        """A sub-budget of at most `seconds` of its own, whose spending also counts against this one."""
        return Budget(seconds, parent=self)

    def charge(self, cost: float) -> None:
        b = self
        while b is not None:
            b.spent += cost
            b = b.parent

    def exhausted(self) -> bool:
        b = self
        while b is not None:
            if b.limit is not None and b.spent >= b.limit:
                return True
            b = b.parent
        return False

    def remaining(self) -> Optional[float]:
        """Reference seconds left (the tightest limit up the chain; never negative); None when nothing limits it."""
        left = None
        b = self
        while b is not None:
            if b.limit is not None:
                left = max(0.0, b.limit - b.spent) if left is None else min(left, max(0.0, b.limit - b.spent))
            b = b.parent
        return left

    def __repr__(self):
        return f"Budget(limit={self.limit}, spent={self.spent:.4f})"


def as_budget(max_seconds) -> Budget:
    """The `max_seconds` argument of the search functions: a number of reference seconds, None (unlimited), or a Budget
    to spend from (shared with the caller, which can read `.spent` afterwards)."""
    return max_seconds if isinstance(max_seconds, Budget) else Budget(max_seconds)


# --- what each unit of work costs ---------------------------------------------------------------------------------------

def cost_full_read(pixels: float) -> float:
    """One (key, orientation) read of a luma plane of `pixels` pixels over the candidate block-grid offsets."""
    return _FULL_READ_FIXED + _FULL_READ_PER_MP * pixels / 1e6


def cost_prescreen() -> float:
    return _PRESCREEN


def cost_sweep_step(keys: int) -> float:
    """One candidate scale of resync.py's sweep, filtered for `keys` keys."""
    return _SWEEP_STEP_FIXED + _SWEEP_STEP_PER_KEY * keys


def cost_refine_step() -> float:
    return _REFINE_STEP


def cost_resample(pixels: float) -> float:
    """Resampling a luma plane of `pixels` source pixels."""
    return _RESAMPLE_PER_MP * pixels / 1e6


def cost_rescale_patch(patch: int) -> float:
    """rescale.py's statistic on one `patch` x `patch` window (one candidate scale)."""
    return _RESCALE_PATCH_PER_MP * patch * patch / 1e6


def cost_decode(pixels: float) -> float:
    """rescale.py's full-image decode at one trial width: `pixels` = the resized image's pixels."""
    return _DECODE_PER_MP * pixels / 1e6
