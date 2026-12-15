# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Where the spectrum is on the sensor: band rows, horizontal extent, orientation, and the
band spectrum for each channel mode.

Frames are BGR (OpenCV order). Column index = full-frame column (no flipping): the wavelength
calibration handles a spectrum whose wavelength falls with the column index.
"""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]
CHANNEL_INDEX = {"B": 0, "G": 1, "R": 2}
CHANNEL_MODES = ("R", "G", "B", "gray", "sum", "Y")


def _baseline(profile: FloatArray) -> float:
    """Background level of a profile: its 10th percentile (robust to the band itself)."""
    return float(np.percentile(profile, 10))


def as_float(img: NDArray[np.generic]) -> FloatArray:
    return np.asarray(img, dtype=np.float64)


def intensity(img: NDArray[np.generic]) -> FloatArray:
    """B+G+R per pixel for a colour image, the image itself if 2-D."""
    a = as_float(img)
    return a.sum(axis=-1) if a.ndim == 3 else a


def row_profile(img: NDArray[np.generic]) -> FloatArray:
    """Mean intensity of every row (H,)."""
    return intensity(img).mean(axis=1)


def col_profile(img: NDArray[np.generic], rows: tuple[int, int] | None = None) -> FloatArray:
    """Mean intensity of every column (W,), within ``rows`` if given."""
    a = intensity(img)
    if rows is not None:
        a = a[rows[0] : rows[1]]
    return a.mean(axis=0)


def detect_band(
    profile: FloatArray, threshold: float = 0.5, min_contrast: float = 3.0
) -> tuple[int, int]:
    """Rows above ``threshold`` of the way from background to maximum, around the peak.

    Returns ``(start, end)`` with ``end`` exclusive (``GAUDI_ROWS=start:end``). Raises
    ``ValueError`` if the peak stands less than ``min_contrast`` above the background.
    """
    p = as_float(profile)
    base = _baseline(p)
    peak_i = int(np.argmax(p))
    height = float(p[peak_i]) - base
    if height < min_contrast:
        raise ValueError(f"no band: peak only {height:.2f} above the background")
    above = p >= base + threshold * height
    start = peak_i
    while start > 0 and above[start - 1]:
        start -= 1
    end = peak_i + 1
    while end < len(p) and above[end]:
        end += 1
    return start, end


def regions(
    profile: FloatArray, threshold: float = 0.1, max_gap: int = 10
) -> list[tuple[int, int]]:
    """Column runs above ``threshold`` of the way from background to maximum (``end``
    exclusive); runs separated by at most ``max_gap`` columns are merged."""
    p = as_float(profile)
    base = _baseline(p)
    idx = np.flatnonzero(p >= base + threshold * (float(p.max()) - base))
    if idx.size == 0:
        return []
    runs: list[list[int]] = [[int(idx[0]), int(idx[0]) + 1]]
    for i in idx[1:]:
        if i - runs[-1][1] <= max_gap:
            runs[-1][1] = int(i) + 1
        else:
            runs.append([int(i), int(i) + 1])
    return [(a, b) for a, b in runs]


def extent(profile: FloatArray, threshold: float = 0.1, max_gap: int = 10) -> tuple[int, int]:
    """The main spectrum: the region (see :func:`regions`) that contains the maximum.

    Separate weaker regions (e.g. the second diffraction order of the blue LED peak) are left
    out; list them with :func:`regions`.
    """
    runs = regions(profile, threshold, max_gap)
    if not runs:
        return 0, 0
    peak = int(np.argmax(as_float(profile)))
    return next((r for r in runs if r[0] <= peak < r[1]), runs[0])


def centered_rows(band: tuple[int, int], n: int, height: int) -> tuple[int, int]:
    """``n`` rows centred on the band, shifted to stay inside the frame."""
    if n < 1:
        raise ValueError("n must be >= 1")
    n = min(n, height)
    centre = (band[0] + band[1]) / 2
    start = int(round(centre - n / 2))
    start = min(max(start, 0), height - n)
    return start, start + n


@dataclass(frozen=True)
class Orientation:
    blue_end: str  # "left", "right" or "unknown"
    centroid_b: float
    centroid_r: float
    separation: float  # R - B centroid (px)

    def to_dict(self) -> dict[str, float | str]:
        return {
            "blue_end": self.blue_end,
            "centroid_b": self.centroid_b,
            "centroid_r": self.centroid_r,
            "separation": self.separation,
        }


def channel_centroid(
    img: NDArray[np.generic],
    channel: str,
    rows: tuple[int, int],
    cols: tuple[int, int] | None = None,
) -> float:
    """Intensity-weighted mean column of one channel (background-subtracted, clipped at 0),
    within ``cols`` if given (frame column coordinates)."""
    prof = as_float(img)[rows[0] : rows[1], :, CHANNEL_INDEX[channel]].mean(axis=0)
    w = np.clip(prof - _baseline(prof), 0, None)
    if cols is not None:
        w[: cols[0]] = 0
        w[cols[1] :] = 0
    if w.sum() <= 0:
        return float("nan")
    return float((w * np.arange(len(w))).sum() / w.sum())


def orientation(
    img: NDArray[np.generic],
    rows: tuple[int, int],
    min_separation: float = 5.0,
    cols: tuple[int, int] | None = None,
) -> Orientation:
    """Which end of the band is blue: compare the B and R channel centroids (within ``cols``,
    the main spectrum, so a second-order image does not pull the B centroid)."""
    cb = channel_centroid(img, "B", rows, cols)
    cr = channel_centroid(img, "R", rows, cols)
    sep = cr - cb
    if not np.isfinite(sep) or abs(sep) < min_separation:
        end = "unknown"
    else:
        end = "left" if sep > 0 else "right"
    return Orientation(end, cb, cr, float(sep))


def band_spectrum(
    frame: NDArray[np.uint8],
    rows: tuple[int, int],
    mode: str,
    y: NDArray[np.uint8] | None = None,
) -> FloatArray:
    """Spectrum of one frame (W,): the band rows summed, per channel mode.

    ``R``/``G``/``B``: one channel; ``gray``: (B+G+R)/3; ``sum``: B+G+R; ``Y``: the YUYV luma
    plane (``y`` required). Works on stacks too: (N, H, W, 3) -> (N, W).
    """
    a, b = rows
    if mode == "Y":
        if y is None:
            raise ValueError("channel mode Y needs the luma plane (YUYV capture)")
        return as_float(y[..., a:b, :]).sum(axis=-2)
    band = as_float(frame[..., a:b, :, :])
    if mode in CHANNEL_INDEX:
        return band[..., CHANNEL_INDEX[mode]].sum(axis=-2)
    if mode == "sum":
        return band.sum(axis=-1).sum(axis=-2)
    if mode == "gray":
        return band.mean(axis=-1).sum(axis=-2)
    raise ValueError(f"unknown channel mode {mode!r} (one of {', '.join(CHANNEL_MODES)})")


def full_scale(mode: str, n_rows: int) -> float:
    """Largest possible band-spectrum value: 255 x rows (x 3 for ``sum``)."""
    return 255.0 * n_rows * (3 if mode == "sum" else 1)


def parse_rows(text: str) -> tuple[int, int]:
    a, b = (int(x) for x in str(text).split(":"))
    if not 0 <= a < b:
        raise ValueError(f"bad rows {text!r}")
    return a, b


def off_band_rows(
    band: tuple[int, int], height: int, gap: int = 40, n: int = 20
) -> tuple[int, int]:
    """``n`` rows at least ``gap`` rows away from the band (above it if there is room, else
    below): a dark-level proxy that can be watched while the light is on."""
    if band[0] - gap - n >= 0:
        return band[0] - gap - n, band[0] - gap
    if band[1] + gap + n <= height:
        return band[1] + gap, band[1] + gap + n
    raise ValueError("no room for off-band rows")
