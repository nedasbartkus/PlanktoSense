"""Pure software preprocessing helpers for uint16 frames."""

from typing import Iterable

import numpy as np


def _validate_frame(frame: np.ndarray, name: str = "frame") -> np.ndarray:
    array = np.asarray(frame)
    if array.ndim != 1:
        raise ValueError("{} must be one-dimensional".format(name))
    if array.size == 0:
        raise ValueError("{} must not be empty".format(name))
    if not np.issubdtype(array.dtype, np.integer):
        raise TypeError("{} must contain integer pixel values".format(name))
    if np.any(array < 0) or np.any(array > np.iinfo(np.uint16).max):
        raise ValueError("{} values must fit in uint16".format(name))
    return array.astype(np.uint16, copy=False)


def subtract_dark(frame: np.ndarray, dark_frame: np.ndarray) -> np.ndarray:
    """Subtract a dark frame, clipping underflow at zero."""
    signal = _validate_frame(frame)
    dark = _validate_frame(dark_frame, "dark_frame")
    if signal.shape != dark.shape:
        raise ValueError("frame and dark_frame must have the same shape")
    corrected = signal.astype(np.int32) - dark.astype(np.int32)
    return np.maximum(corrected, 0).astype(np.uint16)


def average_frames(frames: Iterable[np.ndarray]) -> np.ndarray:
    """Average a non-empty iterable of same-sized frames, rounding to nearest."""
    total = None
    count = 0
    expected_shape = None
    for frame in frames:
        pixels = _validate_frame(frame)
        if expected_shape is None:
            expected_shape = pixels.shape
            total = pixels.astype(np.uint64)
        else:
            if pixels.shape != expected_shape:
                raise ValueError("all frames must have the same shape")
            total += pixels.astype(np.uint64)
        count += 1
    if count == 0:
        raise ValueError("at least one frame is required")
    return ((total + count // 2) // count).astype(np.uint16)


def bin_pixels(frame: np.ndarray, bin_size: int) -> np.ndarray:
    """Average consecutive pixel groups; the frame length must divide evenly."""
    pixels = _validate_frame(frame)
    if bin_size <= 0:
        raise ValueError("bin_size must be positive")
    if pixels.size == 0 or pixels.size % bin_size:
        raise ValueError("frame length must be divisible by bin_size")
    groups = pixels.reshape(-1, bin_size).astype(np.uint64)
    return (
        (groups.sum(axis=1) + bin_size // 2) // bin_size
    ).astype(np.uint16)
