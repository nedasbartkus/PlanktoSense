# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Temporal noise of frame stacks (memory-friendly: frames are accumulated one at a time)."""

from dataclasses import asdict, dataclass

import numpy as np
from numpy.typing import NDArray

from .saturation import saturated_any

__all__ = ["FrameNoise", "frame_noise", "gray_stack", "saturated_any", "temporal_mean_std"]

FloatArray = NDArray[np.float64]


def temporal_mean_std(stack: NDArray[np.generic]) -> tuple[FloatArray, FloatArray]:
    """Per-pixel mean and sample std over axis 0 (needs >= 2 frames)."""
    n = stack.shape[0]
    if n < 2:
        raise ValueError("need at least 2 frames")
    s = np.zeros(stack.shape[1:], np.float64)
    s2 = np.zeros(stack.shape[1:], np.float64)
    for frame in stack:
        f = frame.astype(np.float64)
        s += f
        s2 += f * f
    mean = s / n
    var = np.maximum(s2 - n * mean * mean, 0.0) / (n - 1)
    return mean, np.sqrt(var)


def gray_stack(bgr_stack: NDArray[np.uint8]) -> NDArray[np.float32]:
    """Mean of B, G, R per pixel (not luma-weighted), as float32."""
    return bgr_stack.mean(axis=-1, dtype=np.float32)


@dataclass(frozen=True)
class FrameNoise:
    frames: int
    mean_all: float
    noise_all: float  # mean temporal std over all unsaturated pixels
    lit_pixels: int  # unsaturated pixels >= lit_fraction of the brightest mean
    mean_lit: float
    noise_lit: float
    snr_lit: float
    saturated_fraction: float

    def to_dict(self) -> dict[str, float | int]:
        return asdict(self)


def frame_noise(bgr_stack: NDArray[np.uint8], lit_fraction: float = 0.2) -> FrameNoise:
    """Frame-to-frame noise of a steady scene on the gray (B+G+R)/3 image."""
    sat = saturated_any(bgr_stack)
    mean, std = temporal_mean_std(gray_stack(bgr_stack))
    ok = ~sat
    lit = ok & (mean >= lit_fraction * float(mean[ok].max() if ok.any() else 0.0))
    lit &= mean > 0
    mean_lit = float(mean[lit].mean()) if lit.any() else 0.0
    noise_lit = float(std[lit].mean()) if lit.any() else 0.0
    return FrameNoise(
        frames=int(bgr_stack.shape[0]),
        mean_all=float(mean[ok].mean()) if ok.any() else 0.0,
        noise_all=float(std[ok].mean()) if ok.any() else 0.0,
        lit_pixels=int(lit.sum()),
        mean_lit=mean_lit,
        noise_lit=noise_lit,
        snr_lit=mean_lit / noise_lit if noise_lit > 0 else float("inf"),
        saturated_fraction=float(sat.mean()),
    )


# ------------------------------------------------------------------------------- dark frames


def hot_pixel_mask(
    mean_img: NDArray[np.floating], sigma: float = 6.0, floor: float = 0.5
) -> NDArray[np.bool_]:
    """Pixels whose dark mean is above median + ``sigma`` robust sigmas (1.4826 x MAD).

    ``floor`` (DN) keeps a near-constant dark image (MAD = 0) from flagging every pixel one
    count above the median.
    """
    m = np.asarray(mean_img, np.float64)
    med = float(np.median(m))
    robust = max(1.4826 * float(np.median(np.abs(m - med))), floor)
    return m > med + sigma * robust


@dataclass(frozen=True)
class DarkStats:
    frames: int
    pixels: int
    mean: dict[str, float]  # per channel B, G, R (DN)
    std: dict[str, float]  # mean temporal std per channel (DN)
    zero_fraction: float  # raw channel values == 0, all channels and frames
    zero_fraction_channel: dict[str, float]
    hot_pixels: int
    hot_fraction: float
    hot_positions: list[tuple[int, int]]  # (row, col) in frame coordinates, first 20
    y_mean: float | None = None
    y_min: int | None = None

    @property
    def gray_mean(self) -> float:
        return float(np.mean(list(self.mean.values())))

    def to_dict(self) -> dict[str, object]:
        return {**asdict(self), "gray_mean": self.gray_mean}


def dark_stats(
    bgr_stack: NDArray[np.uint8],
    rows: tuple[int, int] | None = None,
    hot_sigma: float = 6.0,
    y_stack: NDArray[np.uint8] | None = None,
) -> DarkStats:
    """Dark-frame statistics inside the band rows (whole frame if ``rows`` is None)."""
    a, b = rows if rows is not None else (0, bgr_stack.shape[1])
    band = bgr_stack[:, a:b]
    mean, std = temporal_mean_std(band)  # (h, w, 3)
    zeros = band == 0
    gray_mean = mean.mean(axis=-1)
    hot = hot_pixel_mask(gray_mean, hot_sigma)
    hot_rc = [(int(r) + a, int(c)) for r, c in np.argwhere(hot)[:20]]
    y_mean = y_min = None
    if y_stack is not None:
        yb = y_stack[:, a:b]
        y_mean, y_min = float(yb.mean()), int(yb.min())
    return DarkStats(
        frames=int(bgr_stack.shape[0]),
        pixels=int(gray_mean.size),
        mean={c: float(mean[..., i].mean()) for i, c in enumerate("BGR")},
        std={c: float(std[..., i].mean()) for i, c in enumerate("BGR")},
        zero_fraction=float(zeros.mean()),
        zero_fraction_channel={c: float(zeros[..., i].mean()) for i, c in enumerate("BGR")},
        hot_pixels=int(hot.sum()),
        hot_fraction=float(hot.mean()),
        hot_positions=hot_rc,
        y_mean=y_mean,
        y_min=y_min,
    )


def sweep_values(lo: int, hi: int, default: int, n: int = 9, step: int = 1) -> list[int]:
    """``n`` evenly spaced control values from ``lo`` to ``hi`` plus the default."""
    vals = {int(round(v / step) * step) for v in np.linspace(lo, hi, n)}
    vals.add(int(default))
    return sorted(v for v in vals if lo <= v <= hi)


def choose_black_level(
    sweep: list[tuple[int, float, float]], max_zero_fraction: float = 0.001
) -> int | None:
    """From ``(setting, zero fraction, dark mean)``: the setting that lifts the dark level off
    0 (zero fraction <= limit) with the smallest dark mean; None if no setting does."""
    ok = [s for s in sweep if s[1] <= max_zero_fraction]
    if not ok:
        return None
    return min(ok, key=lambda s: (s[2], s[0]))[0]


def refine_between(
    coarse: list[tuple[int, float]],
    max_zero_fraction: float = 0.001,
    step: int = 1,
    n: int = 8,
) -> list[int]:
    """Settings strictly between the highest clipped and the next unclipped coarse setting
    (``(setting, zero fraction)``, sorted by setting), at most ``n``; [] if there is no gap."""
    pts = sorted(coarse)
    for (v0, z0), (v1, z1) in zip(pts, pts[1:], strict=False):
        if z0 > max_zero_fraction >= z1:
            inner = range(v0 + step, v1, step)
            if len(inner) <= n:
                return list(inner)
            return sorted({inner[int(round(i))] for i in np.linspace(0, len(inner) - 1, n)})
    return []
