import numpy as np
import pytest

from gaudi_tests.analysis.band import (
    band_spectrum,
    centered_rows,
    col_profile,
    detect_band,
    extent,
    full_scale,
    orientation,
    parse_rows,
    row_profile,
)

RNG = np.random.default_rng(3)


def spectrum_image(h=100, w=200, rows=(40, 52), blue_left=True, level=150.0, noise=1.0):
    x = np.arange(w) / w
    centres = (0.25, 0.5, 0.75) if blue_left else (0.75, 0.5, 0.25)
    cols = np.stack([np.exp(-0.5 * ((x - c) / 0.08) ** 2) for c in centres], axis=-1)
    img = np.full((h, w, 3), 3.0)
    img[rows[0] : rows[1]] += level * cols
    img += RNG.normal(0, noise, img.shape)
    return np.clip(np.rint(img), 0, 255).astype(np.uint8)


def test_detect_band_finds_rows():
    img = spectrum_image(rows=(40, 52))
    assert detect_band(row_profile(img)) == (40, 52)


def test_detect_band_with_soft_edges_and_threshold():
    p = np.full(100, 2.0)
    p[30:50] = [
        2,
        5,
        20,
        60,
        100,
        100,
        100,
        100,
        100,
        100,
        100,
        100,
        100,
        100,
        100,
        100,
        60,
        20,
        5,
        2,
    ]
    assert detect_band(p, 0.5) == (33, 47)
    assert detect_band(p, 0.1) == (32, 48)


def test_detect_band_picks_the_peak_run_only():
    p = np.zeros(100)
    p[10:15] = 40  # reflection
    p[60:70] = 100  # spectrum
    assert detect_band(p, 0.3) == (60, 70)


def test_detect_band_rejects_flat_profile():
    with pytest.raises(ValueError, match="no band"):
        detect_band(np.full(50, 7.0) + RNG.normal(0, 0.3, 50))


def test_extent_and_col_profile():
    img = spectrum_image(w=200, rows=(40, 52))
    cols = col_profile(img, (40, 52))
    a, b = extent(cols, 0.1)
    assert 10 < a < 50 and 150 < b < 190
    assert cols.shape == (200,)


@pytest.mark.parametrize(("blue_left", "expected"), [(True, "left"), (False, "right")])
def test_orientation_from_channel_centroids(blue_left, expected):
    img = spectrum_image(blue_left=blue_left)
    o = orientation(img, (40, 52))
    assert o.blue_end == expected
    assert abs(o.separation) == pytest.approx(100, abs=5)  # 0.75 w - 0.25 w


def test_orientation_unknown_for_white_spot():
    img = np.zeros((50, 100, 3), np.uint8)
    img[20:30, 45:55] = 200  # same position in every channel
    assert orientation(img, (20, 30)).blue_end == "unknown"


def test_band_spectrum_modes():
    frame = np.zeros((6, 4, 3), np.uint8)
    frame[2:4, :, 0] = 10  # B
    frame[2:4, :, 1] = 20  # G
    frame[2:4, :, 2] = 30  # R
    rows = (2, 4)
    assert band_spectrum(frame, rows, "B").tolist() == [20.0] * 4
    assert band_spectrum(frame, rows, "R").tolist() == [60.0] * 4
    assert band_spectrum(frame, rows, "sum").tolist() == [120.0] * 4
    assert band_spectrum(frame, rows, "gray").tolist() == [40.0] * 4
    y = np.full((6, 4), 50, np.uint8)
    assert band_spectrum(frame, rows, "Y", y=y).tolist() == [100.0] * 4
    with pytest.raises(ValueError, match="luma"):
        band_spectrum(frame, rows, "Y")
    with pytest.raises(ValueError, match="unknown"):
        band_spectrum(frame, rows, "HSV")


def test_band_spectrum_on_stack():
    stack = np.ones((5, 6, 4, 3), np.uint8)
    assert band_spectrum(stack, (0, 3), "sum").shape == (5, 4)
    assert band_spectrum(stack, (0, 3), "sum")[0, 0] == 9.0


def test_full_scale():
    assert full_scale("R", 10) == 2550
    assert full_scale("sum", 10) == 7650


def test_centered_rows():
    assert centered_rows((40, 52), 4, 100) == (44, 48)
    assert centered_rows((40, 52), 1, 100) == (46, 47)
    assert centered_rows((0, 4), 10, 100) == (0, 10)  # clipped at the top
    assert centered_rows((95, 100), 10, 100) == (90, 100)
    assert centered_rows((40, 52), 500, 100) == (0, 100)


def test_parse_rows():
    assert parse_rows("10:20") == (10, 20)
    with pytest.raises(ValueError):
        parse_rows("20:10")


def test_extent_skips_second_order_and_regions_lists_it():
    from gaudi_tests.analysis.band import regions

    p = np.zeros(300)
    p[50:150] = 100.0  # first order
    p[120:125] = 30.0  # dip inside: still one region
    p[230:250] = 40.0  # second-order blob
    assert regions(p, 0.1) == [(50, 150), (230, 250)]
    assert extent(p, 0.1) == (50, 150)


def test_orientation_ignores_blue_blob_outside_main_spectrum():
    img = spectrum_image(w=400, blue_left=True)
    img[40:52, 330:360, 0] = 120  # second-order blue image far to the right
    with_blob = orientation(img, (40, 52))
    restricted = orientation(img, (40, 52), cols=(0, 320))
    assert restricted.separation > with_blob.separation
    assert restricted.blue_end == "left"
