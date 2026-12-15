import numpy as np
import pytest

from gaudi_tests.analysis.noise import frame_noise, saturated_any, temporal_mean_std

RNG = np.random.default_rng(42)


def test_temporal_mean_std_matches_numpy():
    stack = RNG.integers(0, 256, (20, 6, 7, 3), dtype=np.uint8)
    mean, std = temporal_mean_std(stack)
    np.testing.assert_allclose(mean, stack.mean(axis=0))
    np.testing.assert_allclose(std, stack.std(axis=0, ddof=1), rtol=1e-9)


def test_temporal_mean_std_needs_two_frames():
    with pytest.raises(ValueError):
        temporal_mean_std(np.zeros((1, 2, 2)))


def test_saturation_uses_raw_channels_not_sums():
    stack = np.full((3, 2, 2, 3), 80, np.uint8)
    stack[1, 0, 0, 1] = 255  # only G, only one frame: sum 80+255+80 is not "3 x 255"
    stack[:, 1, 1] = (85, 85, 85)  # sum 255 but nothing saturated
    mask = saturated_any(stack)
    assert mask.tolist() == [[True, False], [False, False]]


def test_frame_noise_on_synthetic_steady_scene():
    n, h, w = 64, 20, 30
    base = np.zeros((h, w), np.float64)
    base[5:15, 5:25] = 120.0  # lit band
    noise = RNG.normal(0, 2.0, (n, h, w))
    gray = np.clip(np.rint(base + noise), 0, 255).astype(np.uint8)
    stack = np.repeat(gray[..., None], 3, axis=-1)  # same value in B, G, R
    stack[:, 0, 0] = 255  # one saturated pixel
    fn = frame_noise(stack)
    assert fn.frames == n
    assert fn.lit_pixels == 10 * 20
    assert fn.mean_lit == pytest.approx(120, abs=0.2)
    assert fn.noise_lit == pytest.approx(2.0, rel=0.1)
    assert fn.snr_lit == pytest.approx(60, rel=0.1)
    assert fn.saturated_fraction == pytest.approx(1 / (h * w))


# ---------------------------------------------------------------------------- dark helpers

from gaudi_tests.analysis.noise import (  # noqa: E402
    choose_black_level,
    dark_stats,
    hot_pixel_mask,
    sweep_values,
)


def test_hot_pixel_mask_robust_and_floored():
    m = np.full((10, 10), 2.0)
    m[3, 4] = 40.0
    mask = hot_pixel_mask(m, sigma=6)
    assert mask.sum() == 1 and mask[3, 4]
    # Constant image with one pixel 1 DN up: MAD = 0, the 0.5 DN floor prevents a false hit.
    m2 = np.full((10, 10), 2.0)
    m2[0, 0] = 3.0
    assert not hot_pixel_mask(m2, sigma=6).any()


def test_dark_stats_zero_clipping_and_hot_pixel():
    n, h, w = 32, 10, 40
    raw = RNG.normal(0.5, 1.0, (n, h, w, 3))
    stack = np.clip(np.rint(raw), 0, 255).astype(np.uint8)
    stack[:, 6, 17] = 60  # hot pixel inside the rows
    stack[:, 0, 0] = 90  # outside the rows: ignored
    y = np.full((n, h, w), 16, np.uint8)
    s = dark_stats(stack, rows=(4, 8), hot_sigma=6, y_stack=y)
    assert s.pixels == 4 * 40
    assert 0.4 < s.zero_fraction < 0.6  # N(0.5, 1) rounds to <= 0 half the time
    assert s.hot_pixels == 1 and s.hot_positions == [(6, 17)]
    assert s.y_min == 16
    assert set(s.mean) == {"B", "G", "R"}


def test_sweep_values():
    assert sweep_values(-64, 64, 0, n=9) == [-64, -48, -32, -16, 0, 16, 32, 48, 64]
    assert sweep_values(0, 10, 3, n=3) == [0, 3, 5, 10]
    assert sweep_values(0, 100, 50, n=3, step=20) == [0, 40, 50, 100]


def test_choose_black_level_smallest_offset_without_zeros():
    sweep = [(-16, 0.40, 0.4), (0, 0.10, 1.2), (8, 0.0005, 3.1), (16, 0.0, 5.0)]
    assert choose_black_level(sweep, 0.001) == 8
    assert choose_black_level(sweep[:2], 0.001) is None


def test_refine_between_clipped_and_clean():
    from gaudi_tests.analysis.noise import refine_between

    coarse = [(-16, 1.0), (0, 1.0), (16, 0.0), (32, 0.0)]
    assert refine_between(coarse, 0.001, n=8) == [1, 3, 5, 7, 9, 11, 13, 15]
    assert refine_between([(0, 1.0), (4, 0.0)], 0.001) == [1, 2, 3]
    assert refine_between([(0, 0.0), (16, 0.0)], 0.001) == []  # never clipped
    assert refine_between([(0, 1.0), (16, 0.5)], 0.001) == []  # never clean
