# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Drift of a quantity over time (band integral, dark level, spectrum centroid)."""

from collections.abc import Sequence
from dataclasses import asdict, dataclass

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class Drift:
    points: int
    minutes: float
    mean: float
    range_pct: float  # (max - min) / mean
    change_pct: float  # (last - first) / first
    trend_pct_per_10min: float  # linear fit slope / mean, per 10 minutes

    def to_dict(self) -> dict[str, float | int]:
        return asdict(self)


def drift_stats(t_s: Sequence[float], values: Sequence[float]) -> Drift:
    """Drift of ``values`` sampled at times ``t_s`` (seconds), in % of the mean."""
    t = np.asarray(t_s, np.float64)
    v = np.asarray(values, np.float64)
    if len(v) < 2:
        raise ValueError("need at least 2 points")
    mean = float(v.mean())
    scale = abs(mean) if mean != 0 else 1.0
    slope = float(np.polyfit(t, v, 1)[0]) if np.ptp(t) > 0 else 0.0
    return Drift(
        points=int(len(v)),
        minutes=float(np.ptp(t) / 60),
        mean=mean,
        range_pct=float(np.ptp(v) / scale * 100),
        change_pct=float((v[-1] - v[0]) / (abs(v[0]) if v[0] != 0 else scale) * 100),
        trend_pct_per_10min=slope * 600 / scale * 100,
    )


def centroid(
    spectrum: NDArray[np.floating], cols: tuple[int, int] | None = None, offset: float = 0.0
) -> float:
    """Intensity-weighted mean column (in frame columns) of a spectrum."""
    s = np.clip(np.asarray(spectrum, np.float64) - offset, 0, None)
    a, b = cols if cols is not None else (0, len(s))
    w = s[a:b]
    if w.sum() <= 0:
        return float("nan")
    return float(a + (w * np.arange(len(w))).sum() / w.sum())


def schedule(duration_min: float, interval_s: float) -> list[float]:
    """Sample times (s from the start): every ``interval_s`` over ``duration_min``,
    including both ends."""
    if interval_s <= 0:
        raise ValueError("interval must be > 0")
    n = int(np.floor(duration_min * 60 / interval_s + 1e-9)) + 1
    return [k * interval_s for k in range(max(n, 2))]
