# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Exposure linearity: straight-line fit, deviation, response exponent (gamma), working
exposure.

A linear camera gives signal = offset + k x exposure. A gamma-encoded camera gives
signal = offset + k x exposure^p with p = 1 / gamma (e.g. p ~ 0.45 for sRGB-like encoding).
"""

from collections.abc import Sequence
from dataclasses import asdict, dataclass

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]


def exposure_steps(lo: int, hi: int, n: int = 8) -> list[int]:
    """At least ``n`` exposures from ``lo``, roughly doubling (geometric if the range is
    shorter than ``n`` doublings), never above ``hi``."""
    if n < 2 or lo < 1 or hi <= lo:
        raise ValueError("need n >= 2 and 1 <= lo < hi")
    ratio = 2.0 if hi / lo >= 2 ** (n - 1) else (hi / lo) ** (1 / (n - 1))
    vals = sorted({int(round(lo * ratio**k)) for k in range(n)})
    return [min(v, hi) for v in vals]


@dataclass(frozen=True)
class LinearFit:
    points: int
    offset: float
    slope: float  # DN per exposure unit
    r2: float
    max_deviation_pct: float  # max |measured - fit| / fit, over fitted points
    exponent: float  # p in offset + k x t^p
    gamma: float  # 1 / p

    def to_dict(self) -> dict[str, float | int]:
        return asdict(self)


def r_squared(y: FloatArray, fit: FloatArray) -> float:
    ss_res = float(((y - fit) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    return 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0


def fit_power(t: FloatArray, y: FloatArray) -> tuple[float, float, float]:
    """Best ``(offset, k, p)`` for y = offset + k t^p (grid over p, least squares for the
    rest)."""
    best: tuple[float, float, float, float] | None = None
    for p in np.arange(0.20, 2.0001, 0.005):
        a = np.column_stack([np.ones_like(t), t**p])
        coef, *_ = np.linalg.lstsq(a, y, rcond=None)
        res = float(((a @ coef - y) ** 2).sum())
        if best is None or res < best[0]:
            best = (res, float(coef[0]), float(coef[1]), float(p))
    assert best is not None
    return best[1], best[2], best[3]


def fit_linearity(
    exposures: Sequence[float],
    signal: Sequence[float],
    saturated: Sequence[bool],
    min_signal: float = 5.0,
) -> LinearFit | None:
    """Straight line through the unsaturated points; None with fewer than 3 usable points."""
    t = np.asarray(exposures, np.float64)
    y = np.asarray(signal, np.float64)
    use = ~np.asarray(saturated, bool)
    t, y = t[use], y[use]
    if len(t) < 3:
        return None
    slope, offset = np.polyfit(t, y, 1)
    fit = offset + slope * t
    sig = fit - offset > min_signal  # deviation in % only where there is signal
    dev = np.abs(y - fit)[sig] / np.maximum(fit[sig], 1e-9) * 100 if sig.any() else np.zeros(1)
    _, _, p = fit_power(t, y)
    return LinearFit(
        points=int(len(t)),
        offset=float(offset),
        slope=float(slope),
        r2=r_squared(y, fit),
        max_deviation_pct=float(dev.max()),
        exponent=p,
        gamma=1.0 / p,
    )


def working_exposure(
    exposures: Sequence[float],
    peak: Sequence[float],
    saturated: Sequence[bool],
    target: float = 0.6,
    full_scale: float = 255.0,
    lo: int = 1,
    hi: int = 10000,
) -> int | None:
    """Exposure that puts the brightest band pixel at ``target`` x full scale.

    Interpolates the unsaturated (exposure, peak) points (log-log, so a gamma curve works
    too); extrapolates from the last two points if needed. None with < 2 usable points.
    """
    t = np.asarray(exposures, np.float64)
    y = np.asarray(peak, np.float64)
    use = ~np.asarray(saturated, bool) & (y > 0)
    t, y = t[use], y[use]
    if len(t) < 2:
        return None
    order = np.argsort(t)
    lt, ly = np.log(t[order]), np.log(y[order])
    goal = np.log(target * full_scale)
    if ly[0] <= goal <= ly[-1]:
        value = float(np.exp(np.interp(goal, ly, lt)))
    else:
        i, j = (0, 1) if goal < ly[0] else (-2, -1)
        slope = (ly[j] - ly[i]) / (lt[j] - lt[i]) if lt[j] != lt[i] else 1.0
        value = float(np.exp(lt[j] + (goal - ly[j]) / slope)) if slope > 0 else float(t[-1])
    return int(min(max(round(value), lo), hi))


def plateau_start(
    exposures: Sequence[float],
    signal: Sequence[float],
    min_level: float = 50.0,
    min_gain_exponent: float = 0.15,
) -> int | None:
    """Index (in the given order, exposures ascending) of the first point that stopped rising.

    A point stopped rising if ``signal`` grew by less than ``(t_i / t_{i-1}) ** 0.15`` (8 %
    for a doubling; even gamma 2.2 encoding still gives 37 %) from a previous value of at least
    ``min_level``. That is clipping below 255, e.g. B or R limited by the camera's chroma range
    in YUYV, which a 255 saturation test misses. None if every point still rises.
    """
    t = np.asarray(exposures, np.float64)
    y = np.asarray(signal, np.float64)
    for i in range(1, len(y)):
        if y[i - 1] >= min_level and t[i] > t[i - 1]:
            if y[i] < y[i - 1] * (t[i] / t[i - 1]) ** min_gain_exponent:
                return i
    return None


def clip_level(
    exposures: Sequence[float], max_raw: Sequence[float], rel: float = 0.01
) -> float | None:
    """Raw value where the brightest pixel stops rising with exposure, or None if it never
    stops. 255 = normal clipping; lower (e.g. 235 for limited-range YUV) means pixels clip
    before 255, so the saturation threshold must be that value, not 255."""
    order = np.argsort(np.asarray(exposures, np.float64))
    m = np.asarray(max_raw, np.float64)[order]
    if m.size and m[-1] >= 255:
        return 255.0
    for i in range(1, m.size):
        if m[i] <= m[i - 1] * (1 + rel) and np.all(m[i:] <= m[i - 1] * (1 + rel)):
            return float(m[i - 1 :].max())
    return None


def place_windows(
    profile: NDArray[np.floating], width: int = 5, cols: tuple[int, int] | None = None
) -> dict[str, tuple[int, int]]:
    """Three pixel windows (columns), one at the peak of each channel B, G, R.

    ``profile`` is the (W, 3) mean column profile of the band (BGR); ``cols`` limits the
    search to the main spectrum. Windows are ``width`` columns, ``end`` exclusive.
    """
    p = np.asarray(profile, np.float64)
    a0, b0 = cols if cols is not None else (0, p.shape[0])
    out: dict[str, tuple[int, int]] = {}
    for i, c in enumerate("BGR"):
        j = a0 + int(np.argmax(p[a0:b0, i]))
        start = min(max(j - width // 2, 0), p.shape[0] - width)
        out[f"{c} peak (col {j})"] = (start, start + width)
    return out
