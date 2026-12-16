# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Frame -> line: band sum, orientation, extent, saturation before summing, auto band, JPEG."""

import base64
import io

import numpy as np
import pytest

from spectrometer.config import GaudiConfig, parse_span
from spectrometer.sources.gaudi_band import (
    MAX_JPEG_B64,
    Band,
    auto_band,
    encode_jpeg,
    extract_line,
    full_scale,
    view_crop,
)

from .gaudi_fakes import BLUE, EXTENT, HEIGHT, ROWS, WIDTH, scene


def band(**kw):
    return Band(**{"rows": ROWS, "extent": EXTENT, **kw})


def test_band_rows_are_summed_to_a_uint16_line():
    line, plane = extract_line(scene(level=100, dark=5), None, band())
    n_rows = ROWS[1] - ROWS[0]
    assert line.counts.dtype == np.uint16 and line.counts.shape == (WIDTH,)
    assert line.counts[BLUE] == 100 * n_rows
    assert line.counts[0] == 5 * n_rows  # outside the extent: still summed (full width)
    assert line.max_pixel == 100 and not line.saturated
    assert plane.shape == (HEIGHT, WIDTH)
    assert full_scale("Y", n_rows) == 255 * n_rows and full_scale("sum", n_rows) == 765 * n_rows


def test_flip_puts_the_blue_end_at_index_zero():
    mirrored = scene()[:, ::-1]  # camera with the blue end on the right
    line, plane = extract_line(mirrored, None, band(flip=True))
    assert line.counts[BLUE] == line.counts.max() and line.counts[BLUE - 3] < line.counts[BLUE]
    assert np.array_equal(plane, scene())


def test_saturation_is_judged_on_raw_pixels_inside_rows_and_extent():
    img = scene(level=100)
    img[ROWS[0], 150] = 235  # one clipped pixel among 12 summed rows
    line, _ = extract_line(img, None, band())
    n_rows = ROWS[1] - ROWS[0]
    assert line.saturated and line.saturated_pixels == 1 and line.max_pixel == 235
    assert line.counts[150] < 0.2 * 255 * n_rows  # invisible in the sum
    width = EXTENT[1] - EXTENT[0]
    assert line.saturated_pct == pytest.approx(100 / (n_rows * width))

    outside = scene(level=100)
    outside[ROWS[0], 5] = 255  # left of the extent
    outside[2, 150] = 255  # above the band
    assert not extract_line(outside, None, band())[0].saturated


def test_colour_channels_use_255_and_the_bgr_image():
    y = scene(level=240)
    bgr = np.repeat(y[..., None], 3, axis=-1)
    assert extract_line(y, None, band())[0].saturated  # Y: limited range, 235 = clipped
    red = extract_line(y, bgr, band(channel="R"))[0]
    assert not red.saturated and red.counts[BLUE] == 240 * 12
    assert extract_line(y, bgr, band(channel="sum"))[0].counts[BLUE] == 3 * 240 * 12
    assert extract_line(y, bgr, band(channel="gray"))[0].counts[BLUE] == 240 * 12
    with pytest.raises(ValueError, match="BGR"):
        extract_line(y, None, band(channel="G"))


def test_band_limits():
    band().check(WIDTH, HEIGHT)
    with pytest.raises(ValueError, match="rows"):
        band(rows=(90, 120)).check(WIDTH, HEIGHT)
    with pytest.raises(ValueError, match="extent"):
        band(extent=(0, 400)).check(WIDTH, HEIGHT)
    with pytest.raises(ValueError, match="16 bits"):
        Band((0, 300), (0, 10)).check(1280, 800)
    with pytest.raises(ValueError, match="16 bits"):
        GaudiConfig(rows=(0, 300))
    assert parse_span("350:376", "rows") == (350, 376) and parse_span([1, 4], "x") == (1, 4)
    for bad in ("5", "9:3", "a:b"):
        with pytest.raises(ValueError):
            parse_span(bad, "rows")


def test_auto_band_finds_the_brightest_rows():
    rows = auto_band(scene(), EXTENT)
    assert rows == ROWS
    shifted = np.roll(scene(), 7, axis=0)
    assert auto_band(shifted, EXTENT) == (ROWS[0] + 7, ROWS[1] + 7)
    with pytest.raises(ValueError, match="no band"):
        auto_band(np.full((HEIGHT, WIDTH), 5, np.uint8), EXTENT)


def test_view_crop_and_jpeg():
    from PIL import Image

    view = view_crop(scene(), ROWS, margin=20)
    assert view.row0 == ROWS[0] - 20 and view.image.shape == (ROWS[1] - ROWS[0] + 40, WIDTH)
    assert view_crop(scene(), (2, 10), margin=50).row0 == 0
    text, scale = encode_jpeg(view.image)
    assert scale == 1 and len(text) <= MAX_JPEG_B64
    img = Image.open(io.BytesIO(base64.b64decode(text)))
    assert img.size == (WIDTH, view.image.shape[0])
    noise = np.random.default_rng(0).integers(0, 255, (400, 1280), dtype=np.uint8)
    text, scale = encode_jpeg(noise)  # incompressible: must shrink to fit
    assert len(text) <= MAX_JPEG_B64 and scale > 1
