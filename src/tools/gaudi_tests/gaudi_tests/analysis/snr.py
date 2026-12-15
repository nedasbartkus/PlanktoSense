# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Signal-to-noise of band spectra: per column, against band height and frames averaged.

SNR of a column = (temporal mean - offset) / temporal std over a steady recording. A spectrum's
SNR is the median over its *signal columns* (bright enough and never saturated), so a few
dim or clipped columns do not dominate.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]


def column_snr(
    spectra: NDArray[np.floating], offset: float = 0.0, drift_free: bool = True
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """``(mean, noise, snr)`` per column of an (N, W) stack of spectra (N >= 2).

    ``drift_free`` (default): noise from successive differences, std(s[i+1] - s[i]) / sqrt(2),
    which cancels changes slower than a frame or two (light drift) and leaves the
    frame-to-frame noise. Otherwise the plain std over the stack (drift included).
    """
    s = np.asarray(spectra, np.float64)
    if s.ndim != 2 or s.shape[0] < 2:
        raise ValueError("need an (N >= 2, W) stack of spectra")
    mean = s.mean(axis=0) - offset
    if drift_free:
        d = np.diff(s, axis=0)
        std = d.std(axis=0, ddof=1) / np.sqrt(2) if d.shape[0] >= 2 else np.abs(d[0]) / np.sqrt(2)
    else:
        std = s.std(axis=0, ddof=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        snr = np.where(std > 0, mean / std, np.inf)
    return mean, std, snr


def drift_fraction(
    spectra: NDArray[np.floating], mask: NDArray[np.bool_], offset: float = 0.0
) -> float:
    """Slow variation during the recording (total std beyond the frame-to-frame noise) as a
    fraction of the signal: median over the masked columns. NaN if no columns."""
    mean, fast, _ = column_snr(spectra, offset, drift_free=True)
    _, total, _ = column_snr(spectra, offset, drift_free=False)
    slow = np.sqrt(np.maximum(total**2 - fast**2, 0.0))
    with np.errstate(divide="ignore", invalid="ignore"):
        vals = (slow / mean)[mask]
    vals = vals[np.isfinite(vals)]
    return float(np.median(vals)) if vals.size else float("nan")


def signal_columns(
    mean: FloatArray,
    saturated: NDArray[np.bool_] | None = None,
    fraction: float = 0.2,
    cols: tuple[int, int] | None = None,
    min_contrast: float = 5.0,
    noise: float | None = None,
) -> NDArray[np.bool_]:
    """Columns at >= ``fraction`` of the way from the background (10th percentile) to the
    peak, not saturated, inside ``cols`` if given.

    None at all if the peak stands less than ``min_contrast`` (DN), or 5 x ``noise`` (the
    typical single-frame temporal std), above the background: then it is only noise.
    """
    m = np.asarray(mean, np.float64)
    base = float(np.percentile(m, 10))
    needed = max(min_contrast, 5.0 * noise) if noise is not None else min_contrast
    if float(m.max()) - base < needed:
        return np.zeros(m.shape, bool)
    mask = m - base >= fraction * (float(m.max()) - base)
    if saturated is not None:
        mask &= ~np.asarray(saturated, bool)
    if cols is not None:
        keep = np.zeros_like(mask)
        keep[cols[0] : cols[1]] = True
        mask &= keep
    return mask


def median_snr(
    spectra: NDArray[np.floating], mask: NDArray[np.bool_], offset: float = 0.0
) -> float:
    """Median SNR over the masked columns (finite values only); NaN if none."""
    _, _, snr = column_snr(spectra, offset)
    vals = snr[mask]
    vals = vals[np.isfinite(vals)]
    return float(np.median(vals)) if vals.size else float("nan")


def block_average(spectra: NDArray[np.floating], n: int) -> FloatArray:
    """Mean of consecutive, non-overlapping blocks of ``n`` spectra: (N // n, W)."""
    s = np.asarray(spectra, np.float64)
    blocks = s.shape[0] // n
    if blocks < 1:
        raise ValueError(f"need at least {n} spectra")
    return s[: blocks * n].reshape(blocks, n, -1).mean(axis=1)


@dataclass(frozen=True)
class AveragePoint:
    n: int
    blocks: int
    snr: float
    ideal: float  # SNR(1) x sqrt(n): pure white noise


def snr_vs_average(
    spectra: NDArray[np.floating], ns: Sequence[int], mask: NDArray[np.bool_], offset: float = 0.0
) -> list[AveragePoint]:
    """SNR of n-frame averages (noise between successive non-overlapping blocks); n with < 3
    blocks skipped (needs 2 block differences)."""
    s = np.asarray(spectra, np.float64)
    base = median_snr(s, mask, offset)
    out = []
    for n in ns:
        blocks = s.shape[0] // n
        if blocks < 3:
            continue
        snr = base if n == 1 else median_snr(block_average(s, n), mask, offset)
        out.append(AveragePoint(int(n), int(blocks), snr, base * float(np.sqrt(n))))
    return out


def recommend_rows(snr_by_rows: Mapping[int, float], tolerance: float = 0.05) -> int:
    """Most rows whose SNR is within ``tolerance`` of the best: when extra rows cost no SNR,
    a taller band is more robust to a small vertical shift of the spectrum."""
    finite = {n: v for n, v in snr_by_rows.items() if np.isfinite(v)}
    if not finite:
        raise ValueError("no finite SNR values")
    best = max(finite.values())
    return max(n for n, v in finite.items() if v >= (1 - tolerance) * best)


def recommend_average(points: Sequence[AveragePoint], tolerance: float = 0.05) -> int:
    """Fewest frames whose measured SNR is within ``tolerance`` of the best measured SNR.

    With white noise that is the largest n; once slow wander (light, camera) or fixed-pattern
    noise dominates, longer averages stop gaining or even lose, and a shorter one is chosen.
    """
    finite = [p for p in points if np.isfinite(p.snr)]
    if not finite:
        return 1
    best = max(p.snr for p in finite)
    return min(p.n for p in finite if p.snr >= (1 - tolerance) * best)


def baseline_offset(mean: FloatArray, mask: NDArray[np.bool_]) -> float:
    """Dark offset estimate: median of the columns outside the signal (0 if none)."""
    outside = np.asarray(mean, np.float64)[~mask]
    return float(np.median(outside)) if outside.size else 0.0


def red_end_columns(
    profile: NDArray[np.floating],
    saturated: NDArray[np.bool_] | None = None,
    cols: tuple[int, int] | None = None,
    fraction: float = 0.2,
) -> NDArray[np.bool_]:
    """Columns where R dominates: R > G and R > B and R >= ``fraction`` of its peak.

    ``profile`` is the (W, 3) BGR mean column profile of the band.
    """
    p = np.asarray(profile, np.float64)
    b, g, r = p[:, 0], p[:, 1], p[:, 2]
    mask = (r > g) & (r > b) & (r >= fraction * float(r.max()))
    if saturated is not None:
        mask &= ~np.asarray(saturated, bool)
    if cols is not None:
        keep = np.zeros_like(mask)
        keep[cols[0] : cols[1]] = True
        mask &= keep
    return mask


@dataclass(frozen=True)
class ModeStats:
    mode: str
    peak: float  # brightest column mean (offset removed)
    noise: float  # median temporal std over the signal columns
    snr: float  # median SNR over the signal columns
    snr_red: float  # median SNR over the red-end columns
    full_scale: float

    def to_dict(self) -> dict[str, float | str]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


def mode_stats(
    mode: str,
    spectra: NDArray[np.floating],
    mask: NDArray[np.bool_],
    red: NDArray[np.bool_],
    full_scale: float,
) -> ModeStats:
    mean0 = np.asarray(spectra, np.float64).mean(axis=0)
    offset = baseline_offset(mean0, mask)
    mean, std, snr = column_snr(spectra, offset)

    def med(a: FloatArray, m: NDArray[np.bool_]) -> float:
        v = a[m]
        v = v[np.isfinite(v)]
        return float(np.median(v)) if v.size else float("nan")

    return ModeStats(
        mode,
        float(mean[mask].max()) if mask.any() else 0.0,
        med(std, mask),
        med(snr, mask),
        med(snr, red),
        full_scale,
    )


def best_red_mode(stats: Sequence[ModeStats]) -> ModeStats | None:
    finite = [s for s in stats if np.isfinite(s.snr_red)]
    return max(finite, key=lambda s: s.snr_red) if finite else None


def clipped_at_zero(
    profile: NDArray[np.floating],
    cols: tuple[int, int] | None = None,
    lit: float = 20.0,
    zero: float = 0.5,
) -> dict[str, float]:
    """Per channel (B, G, R): fraction of the lit columns (some channel >= ``lit``) where the
    channel's mean is at most ``zero``, i.e. clipped at 0 although the dark level is above 0.

    The camera's colour processing (saturation, colour matrix) subtracts the other channels
    and clips the result at 0: such a channel is not linear there and its dark offset cannot
    be subtracted. ``profile`` is the (W, 3) BGR mean column profile of the band.
    """
    p = np.asarray(profile, np.float64)
    a, b = cols if cols is not None else (0, p.shape[0])
    p = p[a:b]
    lit_cols = p.max(axis=1) >= lit
    if not lit_cols.any():
        return {c: 0.0 for c in "BGR"}
    return {c: float(np.mean(p[lit_cols, i] <= zero)) for i, c in enumerate("BGR")}
