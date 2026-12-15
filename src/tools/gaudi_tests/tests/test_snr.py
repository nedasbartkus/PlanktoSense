import numpy as np
import pytest

from gaudi_tests.analysis.snr import (
    AveragePoint,
    baseline_offset,
    best_red_mode,
    block_average,
    column_snr,
    median_snr,
    mode_stats,
    recommend_average,
    recommend_rows,
    red_end_columns,
    signal_columns,
    snr_vs_average,
)

RNG = np.random.default_rng(7)


def white(n=512, w=50, level=100.0, sigma=2.0):
    return level + RNG.normal(0, sigma, (n, w))


def test_column_snr_known_noise():
    mean, std, snr = column_snr(white())
    assert np.allclose(mean, 100, atol=0.5)
    assert np.allclose(std, 2, rtol=0.15)
    assert np.median(snr) == pytest.approx(50, rel=0.1)


def test_column_snr_offset_and_validation():
    mean, _, _ = column_snr(white(level=110), offset=10)
    assert np.allclose(mean, 100, atol=0.5)
    with pytest.raises(ValueError):
        column_snr(np.ones((1, 4)))


def test_signal_columns_threshold_saturation_and_range():
    mean = np.array([0, 10, 50, 100, 80, 30])
    sat = np.array([False, False, False, True, False, False])
    assert signal_columns(mean, sat, 0.2).tolist() == [False, False, True, False, True, True]
    # Only noise: no column counts as signal.
    assert not signal_columns(np.array([1.0, 2.0, 1.5, 3.0, 2.0]), None, 0.2).any()
    # 20 DN contrast is a spectrum if frames vary by 1 DN, noise if they vary by 10 DN.
    m = np.array([100.0, 100, 120, 100, 100])
    assert signal_columns(m, None, 0.2, noise=1.0).sum() == 1
    assert not signal_columns(m, None, 0.2, noise=10.0).any()
    assert signal_columns(mean, None, 0.2, cols=(0, 4)).tolist() == [
        False,
        False,
        True,
        True,
        False,
        False,
    ]


def test_white_noise_averages_like_sqrt_n():
    s = white(n=512)
    mask = np.ones(50, bool)
    points = snr_vs_average(s, [1, 4, 16, 64], mask)
    assert [p.n for p in points] == [1, 4, 16, 64]
    assert [p.blocks for p in points] == [512, 128, 32, 8]
    for p in points:
        assert p.snr == pytest.approx(p.ideal, rel=0.3)
    assert recommend_average(points) == 64


def test_drift_limits_averaging():
    n = 512
    drift = np.linspace(0, 8, n)[:, None]  # slow light drift dominates long averages
    s = white(n=n) + drift
    points = snr_vs_average(s, [1, 4, 16, 64], np.ones(50, bool))
    assert recommend_average(points) < 64


def test_snr_vs_average_skips_too_few_blocks():
    points = snr_vs_average(white(n=10), [1, 4, 16], np.ones(50, bool))
    assert [p.n for p in points] == [1, 4]


def test_block_average():
    s = np.arange(10, dtype=float)[:, None]
    assert block_average(s, 4)[:, 0].tolist() == [1.5, 5.5]
    with pytest.raises(ValueError):
        block_average(s, 11)


def test_recommend_rows_fewest_within_tolerance():
    assert recommend_rows({1: 20.0, 5: 45.0, 10: 60.0, 20: 62.0, 40: 50.0}) == 10
    assert recommend_rows({1: 20.0, 5: 45.0}) == 5
    with pytest.raises(ValueError):
        recommend_rows({1: float("nan")})


def test_recommend_average_falls_back_to_one():
    pts = [AveragePoint(1, 100, 10, 10), AveragePoint(4, 25, 11, 20)]
    assert recommend_average(pts) == 1


def test_median_snr_and_offset():
    s = white(level=105)
    mask = np.ones(50, bool)
    mask[:5] = False
    mean = s.mean(axis=0)
    mean[:5] = 5
    assert baseline_offset(mean, mask) == pytest.approx(5)
    assert median_snr(s, mask, 5) == pytest.approx(50, rel=0.1)
    assert np.isnan(median_snr(s, np.zeros(50, bool)))


def test_red_end_columns():
    prof = np.zeros((6, 3))
    prof[:, 2] = [0, 10, 50, 100, 80, 5]  # R
    prof[:, 1] = [0, 40, 60, 20, 10, 0]  # G
    red = red_end_columns(prof, cols=(0, 6))
    assert red.tolist() == [False, False, False, True, True, False]


def test_mode_stats_and_best_red_mode():
    w = 40
    red = np.zeros(w, bool)
    red[20:30] = True
    mask = np.zeros(w, bool)
    mask[5:35] = True
    level = np.where(mask, 100.0, 2.0)  # dark outside the spectrum (offset 2 DN)
    r_only = level + RNG.normal(0, 1, (256, w))
    noisy = level + RNG.normal(0, 3, (256, w))
    a = mode_stats("R", r_only, mask, red, 255.0)
    b = mode_stats("sum", noisy, mask, red, 765.0)
    assert a.snr_red > b.snr_red
    assert best_red_mode([b, a]) is a
    assert best_red_mode([]) is None
