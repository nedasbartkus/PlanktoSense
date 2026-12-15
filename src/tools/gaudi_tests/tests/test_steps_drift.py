"""Step / settling detection and drift helpers on synthetic signals."""

import numpy as np
import pytest

from gaudi_tests.analysis.band import off_band_rows
from gaudi_tests.analysis.drift import centroid, drift_stats, schedule
from gaudi_tests.analysis.steps import detect_steps, settle_after, settle_by_diff


def square(levels, n=20, noise=0.0, seed=0):
    s = np.concatenate([np.full(n, v, float) for v in levels])
    return s + np.random.default_rng(seed).normal(0, noise, s.size)


def test_detect_steps_finds_edges_with_hysteresis():
    s = square([100, 0, 100, 0], noise=2.0)
    assert detect_steps(s) == [(20, "down"), (40, "up"), (60, "down")]


def test_detect_steps_ignores_flat_signal():
    assert detect_steps(np.full(50, 7.0) + np.random.default_rng(1).normal(0, 0.1, 50)) == []


def test_settle_after_instant_step():
    s = square([10, 110])
    x = settle_after(s, 20)
    assert (x.onset, x.settled, x.latency, x.total) == (20, 20, 0, 0)
    assert (x.old_level, x.new_level) == (10, 110)


def test_settle_after_latency_and_ramp():
    # change commanded at 20, first changed frame 22 (2 stale), ramps over 3 frames
    s = np.r_[np.full(22, 10.0), 40, 80, 105, np.full(20, 110.0)]
    x = settle_after(s, 20)
    assert x.latency == 2
    assert x.settled == 25  # 105 is 5 % of the step away: not settled yet
    assert x.frames == 3 and x.total == 5


def test_settle_after_search_back_and_short_segments():
    s = np.r_[np.full(18, 100.0), 60, np.full(20, 0.0)]
    x = settle_after(s, 19, search_back=5)  # the hand started before the mid crossing
    assert x.onset == 18 and x.latency == -1
    assert settle_after(s, 0) is None
    assert settle_after(s, 37) is None
    assert settle_after(np.full(30, 5.0), 10) is None


def test_drift_stats():
    d = drift_stats([0, 300, 600], [100, 101, 102])
    assert d.points == 3 and d.minutes == pytest.approx(10)
    assert d.range_pct == pytest.approx(2 / 101 * 100)
    assert d.change_pct == pytest.approx(2)
    assert d.trend_pct_per_10min == pytest.approx(2 / 101 * 100)
    with pytest.raises(ValueError):
        drift_stats([0], [1])


def test_centroid():
    s = np.zeros(100)
    s[40] = s[42] = 1
    assert centroid(s) == pytest.approx(41)
    assert centroid(s + 5, (30, 60), offset=5) == pytest.approx(41)
    assert np.isnan(centroid(np.zeros(10)))


def test_schedule():
    assert schedule(1, 20) == [0, 20, 40, 60]
    assert schedule(0, 10) == [0, 10]
    with pytest.raises(ValueError):
        schedule(1, 0)


def test_off_band_rows():
    assert off_band_rows((349, 375), 800) == (289, 309)
    assert off_band_rows((50, 60), 120) == (100, 120)
    with pytest.raises(ValueError):
        off_band_rows((50, 60), 100)


def test_settle_after_ignores_steps_below_min_step():
    s = square([1.0, 1.01], noise=0.0)
    assert settle_after(s, 20) is not None
    assert settle_after(s, 20, min_step=1.0) is None


def test_settle_by_diff_on_drifting_light():
    # measured: light creeping up; exposure doubled at frame 20, 2 stale frames, instant jump
    rng = np.random.default_rng(3)
    s = np.r_[np.linspace(6.5, 7.2, 22), np.linspace(12.3, 15.0, 30)] + rng.normal(0, 0.02, 52)
    x = settle_by_diff(s, 20)
    assert (x.latency, x.frames, x.total) == (2, 0, 2)
    assert x.new_level == pytest.approx(12.4, abs=0.2)
    old = settle_after(s, 20)  # final-level method: the creep looks like slow settling
    assert old.total > 10


def test_settle_by_diff_ramp_quantized_and_none():
    s = np.r_[np.full(20, 2.0), 30, 60, 90, np.full(20, 100.0)]  # flat, noise-free (clamped)
    x = settle_by_diff(s, 19)
    assert (x.onset, x.settled, x.total) == (20, 23, 4)  # 100 from frame 23
    assert settle_by_diff(np.full(40, 2.0), 20) is None
    assert settle_by_diff(s, 19, min_step=200) is None
    assert settle_by_diff(s, 1) is None
