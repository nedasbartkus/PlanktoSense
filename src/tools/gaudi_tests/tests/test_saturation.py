import numpy as np

from gaudi_tests.analysis.saturation import (
    channel_max,
    first_saturation,
    saturated_fraction,
    saturated_mask,
)


def test_single_channel_255_is_saturated():
    f = np.zeros((2, 3, 3), np.uint8)
    f[0, 1, 2] = 255  # R only
    assert saturated_mask(f).tolist() == [[False, True, False], [False, False, False]]


def test_high_sum_without_255_is_not_saturated():
    f = np.full((2, 2, 3), 254, np.uint8)  # B+G+R = 762, close to 765
    assert not saturated_mask(f).any()


def test_rows_restrict_the_check():
    f = np.zeros((4, 2, 3), np.uint8)
    f[0, 0, 1] = 255
    assert saturated_fraction(f) == 1 / 8
    assert saturated_fraction(f, (1, 4)) == 0.0


def test_fraction_on_stack_any_frame():
    s = np.zeros((3, 2, 2, 3), np.uint8)
    s[2, 1, 1, 0] = 255
    assert saturated_fraction(s) == 0.25


def test_channel_max():
    s = np.zeros((2, 4, 2, 3), np.uint8)
    s[1, 2, 0] = (10, 20, 30)
    s[0, 0, 0] = (255, 255, 255)
    assert channel_max(s, (1, 4)) == {"B": 10, "G": 20, "R": 30}


def test_first_saturation():
    assert first_saturation([400, 100, 200, 800], [3, 0, 1, 9]) == 200
    assert first_saturation([100, 200], [0, 0]) is None
