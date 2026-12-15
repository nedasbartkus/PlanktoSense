# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Saturation on raw uint8 channels: a pixel is saturated if ANY channel is 255.

Never judge saturation from channel sums or averages: B+G+R = 400 can hide a clipped R.
"""

from collections.abc import Sequence

import numpy as np
from numpy.typing import NDArray

FULL_SCALE = 255


def saturated_mask(
    frame: NDArray[np.uint8], rows: tuple[int, int] | None = None
) -> NDArray[np.bool_]:
    """(H, W) (or band rows) mask of pixels with any channel at 255. Accepts (H, W) or
    (H, W, C)."""
    f = frame if rows is None else frame[rows[0] : rows[1]]
    hit = f >= FULL_SCALE
    return hit.any(axis=-1) if f.ndim == 3 else hit


def saturated_any(
    stack: NDArray[np.uint8], rows: tuple[int, int] | None = None
) -> NDArray[np.bool_]:
    """Mask of pixels saturated in any channel of any frame of an (N, H, W[, C]) stack."""
    mask: NDArray[np.bool_] | None = None
    for frame in stack:
        m = saturated_mask(frame, rows)
        mask = m if mask is None else (mask | m)
    if mask is None:
        raise ValueError("empty stack")
    return mask


def saturated_fraction(
    stack_or_frame: NDArray[np.uint8], rows: tuple[int, int] | None = None
) -> float:
    a = stack_or_frame
    if a.ndim == 4 or (a.ndim == 3 and a.shape[-1] not in (3, 4)):
        return float(saturated_any(a, rows).mean())
    return float(saturated_mask(a, rows).mean())


def channel_max(
    frame_or_stack: NDArray[np.uint8], rows: tuple[int, int] | None = None
) -> dict[str, int]:
    """Highest raw value per channel (B, G, R) inside the rows."""
    a = frame_or_stack
    band = a[..., rows[0] : rows[1], :, :] if rows is not None else a
    return {c: int(band[..., i].max()) for i, c in enumerate("BGR")}


def first_saturation(exposures: Sequence[float], saturated_counts: Sequence[int]) -> float | None:
    """The lowest exposure with at least one saturated pixel (sweeps go up; None if none)."""
    order = np.argsort(np.asarray(exposures, float))
    for i in order:
        if saturated_counts[i] > 0:
            return float(exposures[i])
    return None
