import numpy as np
import pytest

from gaudi_tests.analysis.linearity import (
    clip_level,
    exposure_steps,
    fit_linearity,
    fit_power,
    place_windows,
    working_exposure,
)

T = np.array([50, 100, 200, 400, 800, 1600, 3200, 6400], float)


def test_exposure_steps_doubling_for_this_camera():
    assert exposure_steps(50, 10000, 8) == [50, 100, 200, 400, 800, 1600, 3200, 6400]


def test_exposure_steps_geometric_when_range_is_short():
    steps = exposure_steps(10, 300, 8)
    assert steps[0] == 10 and steps[-1] == 300 and len(steps) == 8
    ratios = np.diff(np.log(steps))
    assert np.allclose(ratios, ratios[0], atol=0.05)
    with pytest.raises(ValueError):
        exposure_steps(100, 50)


def test_linear_response_passes():
    y = 2.0 + 0.05 * T
    f = fit_linearity(T, y, [False] * 8)
    assert f.points == 8 and f.r2 == pytest.approx(1.0)
    assert f.max_deviation_pct < 0.1
    assert f.exponent == pytest.approx(1.0, abs=0.01)
    assert f.offset == pytest.approx(2.0, abs=1e-6)


def test_saturated_points_are_excluded():
    y = np.minimum(1.0 + 0.1 * T, 255.0)
    sat = y >= 255
    f = fit_linearity(T, y, sat)
    assert f.points == int((~sat).sum())
    assert f.r2 == pytest.approx(1.0)


def test_gamma_encoded_response_detected():
    y = 1.0 + 255 * (T / T.max() * 0.9) ** (1 / 2.2)
    f = fit_linearity(T, y, [False] * 8)
    assert f.exponent == pytest.approx(1 / 2.2, abs=0.02)
    assert f.gamma == pytest.approx(2.2, rel=0.05)
    assert f.max_deviation_pct > 10


def test_too_few_points():
    assert fit_linearity(T[:3], [1, 2, 3], [False, False, True]) is None


def test_fit_power_recovers_exponent():
    off, k, p = fit_power(T, 3 + 0.5 * T**0.7)
    assert p == pytest.approx(0.7, abs=0.01) and off == pytest.approx(3, abs=0.5)


def test_working_exposure_interpolates_to_60_percent():
    peak = 0.1 * T  # 153 DN at exposure 1530
    sat = peak >= 255
    assert working_exposure(T, peak, sat, 0.6) == 1530
    assert working_exposure(T, peak, sat, 0.5) == 1275


def test_working_exposure_extrapolates_and_clamps():
    peak = 0.01 * T  # never reaches 60 %: extrapolate
    assert working_exposure(T, peak, [False] * 8, 0.6, hi=10000) == 10000
    assert working_exposure(T[:1], peak[:1], [False]) is None


def test_clip_level():
    assert clip_level(T, [5, 10, 20, 40, 80, 160, 255, 255]) == 255
    assert clip_level(T, [5, 10, 20, 40, 80, 160, 235, 235]) == 235  # limited range
    assert clip_level(T, [1, 2, 4, 8, 16, 32, 64, 128]) is None


def test_place_windows_at_channel_peaks():
    w = 100
    x = np.arange(w)
    prof = np.stack([np.exp(-0.5 * ((x - c) / 5) ** 2) for c in (20, 50, 80)], axis=-1)
    win = place_windows(prof, 5)
    assert list(win.values()) == [(18, 23), (48, 53), (78, 83)]
    assert list(win)[0] == "B peak (col 20)"
    # Restricted to the main spectrum (e.g. ignoring a second-order blob on the right).
    prof[95, 0] = 10
    assert place_windows(prof, 5, cols=(0, 90))["B peak (col 20)"] == (18, 23)
    # Peak at the very edge: the window stays inside the profile.
    edge = np.zeros((10, 3))
    edge[0, 0] = edge[9, 2] = edge[5, 1] = 1
    assert place_windows(edge, 5)["B peak (col 0)"] == (0, 5)
    assert place_windows(edge, 5)["R peak (col 9)"] == (5, 10)


def test_plateau_start_finds_clipping_below_255():
    from gaudi_tests.analysis.linearity import plateau_start

    t = [50, 100, 200, 400]
    assert plateau_start(t, [183, 229, 231.3, 255]) == 2  # measured B: chroma clip ~230
    assert plateau_start(t, [20, 40, 80, 160]) is None  # linear
    assert plateau_start(t, [60, 82, 112, 154]) is None  # gamma 2.2 still rises 37 %
    assert plateau_start(t, [10, 10.5, 11, 11]) is None  # too dim to judge
