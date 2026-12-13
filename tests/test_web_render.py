"""The static page's grid, rendered in a real (headless) Chromium: with "Jitter each tile" off it is a regular lattice, with it on (the
default) it is not, and the pattern is reproducible from the seed. Skipped without Playwright and a Chromium it can launch."""

import base64
import io
import os

import numpy as np
import pytest
from PIL import Image

sync_api = pytest.importorskip("playwright.sync_api")

PAGE = os.path.join(os.path.dirname(__file__), "..", "web", "index.html")
SPACING = 200
SEEDED = "(() => { let s = %d; Math.random = () => { s = (s * 1664525 + 1013904223) >>> 0; return s / 4294967296; }; })();"


def _render(image_path, jitter, seed=None):
    """The canvas the page draws for `image_path`, as an RGB array. angle 0 so that the lattice is axis-aligned."""
    try:
        with sync_api.sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_context(viewport={"width": 1400, "height": 1000}).new_page()
            if seed is not None:
                page.add_init_script(SEEDED % seed)
            page.goto("file://" + os.path.abspath(PAGE))
            page.set_input_files("#file-input", image_path)
            page.wait_for_function("document.getElementById('canvas').width > 300")
            page.evaluate(
                "(() => { for (const [id, v] of [['wm-angle', 0], ['wm-spacing', %d], ['wm-fontsize', 30]]) {"
                " const e = document.getElementById(id); e.value = v; e.dispatchEvent(new Event('input')); } })()" % SPACING)
            (page.check if jitter else page.uncheck)("#wm-jitter")
            page.wait_for_timeout(300)
            url = page.evaluate("document.getElementById('canvas').toDataURL('image/png')")
            browser.close()
    except sync_api.Error as e:                                      # no browser binary, sandbox refusal...
        pytest.skip(f"Chromium not usable here: {str(e)[:120]}")
    return np.asarray(Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")).astype(int)


@pytest.fixture(scope="module")
def gray(tmp_path_factory):
    path = tmp_path_factory.mktemp("web") / "gray.png"
    Image.new("RGB", (900, 600), (90, 90, 90)).save(path)
    return str(path)


def _mark(render):
    """The ink the page drew over the flat picture (0 where nothing was drawn)."""
    return np.abs(render - 90).max(axis=2)


def _repeats_under_a_shift(mark):
    """Among the interior pixels that carry ink in either place, the share where the ink at (y, x) equals the ink at (y, x + 2 * SPACING):
    the lattice repeats every SPACING px along a row and every second row is staggered, so a shift of two tiles must map ink onto identical
    ink. (Pixels with no ink in both places are left out: they are most of the picture and would make any grid look regular.)"""
    s = 2 * SPACING
    a, b = mark[:, 150:-150 - s], mark[:, 150 + s:-150]
    ink = (a > 2) | (b > 2)
    return float(np.mean(np.abs(a - b)[ink] <= 2))


def test_without_jitter_the_grid_is_a_regular_lattice(gray):
    mark = _mark(_render(gray, jitter=False))
    assert (mark > 0).mean() > 0.02                                    # something was drawn
    assert _repeats_under_a_shift(mark) > 0.97


def test_with_jitter_the_grid_is_not_regular_and_has_about_the_same_ink(gray):
    plain = _mark(_render(gray, jitter=False))
    jittered = _mark(_render(gray, jitter=True, seed=7))
    assert _repeats_under_a_shift(jittered) < 0.5
    ratio = (jittered > 8).mean() / (plain > 8).mean()
    assert 0.8 < ratio < 1.25, ratio                                   # same text, same count of tiles: about the same ink


def test_the_jittered_pattern_is_reproducible_from_the_seed_and_differs_between_seeds(gray):
    a, b = _render(gray, jitter=True, seed=7), _render(gray, jitter=True, seed=7)
    c = _render(gray, jitter=True, seed=8)
    assert np.array_equal(a, b)
    assert not np.array_equal(a, c)
