import numpy as np
import pytest

from stemlab_fpga.preprocess import average_frames, bin_pixels, subtract_dark


def test_subtract_dark_clips_underflow_and_preserves_uint16():
    actual = subtract_dark(
        np.array([3, 10, 65535], dtype=np.uint16),
        np.array([5, 4, 1], dtype=np.uint16),
    )
    np.testing.assert_array_equal(actual, [0, 6, 65534])
    assert actual.dtype == np.uint16


def test_average_frames_rounds_and_rejects_mismatched_shapes():
    actual = average_frames(
        [np.array([1, 4], dtype=np.uint16), np.array([2, 5], dtype=np.uint16)]
    )
    np.testing.assert_array_equal(actual, [2, 5])
    with pytest.raises(ValueError):
        average_frames([np.array([1]), np.array([1, 2])])


def test_average_frames_rejects_empty_input():
    with pytest.raises(ValueError):
        average_frames([])


def test_bin_pixels_averages_groups_and_checks_divisibility():
    actual = bin_pixels(np.array([1, 2, 4, 5], dtype=np.uint16), bin_size=2)
    np.testing.assert_array_equal(actual, [2, 5])
    assert actual.dtype == np.uint16
    with pytest.raises(ValueError):
        bin_pixels(np.array([1, 2, 3], dtype=np.uint16), bin_size=2)
