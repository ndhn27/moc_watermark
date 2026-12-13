"""Test helper: stamp a picture with the layout an ID had BEFORE the lattice existed (raster order over the picture),
to check that such pictures are still read, and to keep tests whose premise is about the raster layout (the plain decoder
cannot read a left/right trim; a width with a factor in common with 112 loses bits) on the layout where it holds."""

import contextlib

from wmcore import spread


@contextlib.contextmanager
def raster_layout():
    """Inside the block, embed_spread_spectrum() writes a watermark ID in raster order, as every version before the lattice did
    (in this process only: a subprocess stamps with the lattice)."""
    real = spread._payload_sign_grid
    spread._payload_sign_grid = lambda text, bh, bw, lattice=True: real(text, bh, bw, lattice=False)
    try:
        yield
    finally:
        spread._payload_sign_grid = real


def layout_context(name):
    """raster_layout() for "raster", a no-op for "lattice" (the layout of the current code)."""
    if name == "raster":
        return raster_layout()
    if name == "lattice":
        return contextlib.nullcontext()
    raise ValueError(name)
