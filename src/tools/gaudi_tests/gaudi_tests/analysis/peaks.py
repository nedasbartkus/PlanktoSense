# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Peaks (emission lines) and dips (absorption lines) in a band spectrum, and known reference
lines to calibrate against.

No scipy: prominence and width are computed the usual way. Prominence = height above the
higher of the two lowest points between the peak and the nearest higher point on each side
(or the spectrum end); width = full width at half prominence, linearly interpolated. Positions
are sub-pixel (parabola through the smoothed maximum and its neighbours), in the columns of
the input (full-frame columns for a live spectrum).
"""

from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]


@dataclass(frozen=True)
class ReferenceLine:
    key: str  # short name to type at the prompt, e.g. "D" or "Hg546"
    nm: float
    name: str
    source: str  # where to see it
    kind: str  # "dip" (absorption) or "peak" (emission)
    precise: bool  # False for broad features (LED peak): rough calibration only


#: Lines a hobby setup can see. Fraunhofer lines: daylight (sky, never the sun itself);
#: Hg / Eu / Tb: a compact fluorescent lamp (CFL) or fluorescent tube; LED / LED2: phone torch
#: (first and second diffraction order of the blue LED peak).
REFERENCE_LINES: tuple[ReferenceLine, ...] = (
    ReferenceLine("K", 393.37, "Ca II K", "daylight", "dip", True),
    ReferenceLine("H", 396.85, "Ca II H", "daylight", "dip", True),
    ReferenceLine("Hg405", 404.66, "Hg", "fluorescent lamp", "peak", True),
    ReferenceLine("G", 430.78, "G band (Fe, CH)", "daylight", "dip", True),
    ReferenceLine("Hg436", 435.83, "Hg", "fluorescent lamp", "peak", True),
    ReferenceLine(
        "LED", 450.0, "white LED blue peak (approx., +-10 nm)", "phone torch", "peak", False
    ),
    ReferenceLine("F", 486.13, "H-beta", "daylight", "dip", True),
    ReferenceLine("Tb488", 487.7, "Tb", "fluorescent lamp", "peak", True),
    ReferenceLine("b", 517.27, "Mg b (516.7-518.4)", "daylight", "dip", True),
    ReferenceLine("E", 527.04, "Fe", "daylight", "dip", True),
    ReferenceLine("Tb543", 542.4, "Tb", "fluorescent lamp", "peak", True),
    ReferenceLine("Hg546", 546.07, "Hg", "fluorescent lamp", "peak", True),
    ReferenceLine("D", 589.29, "Na D (589.0 / 589.6)", "daylight", "dip", True),
    ReferenceLine("Eu612", 611.6, "Eu", "fluorescent lamp", "peak", True),
    ReferenceLine("C", 656.28, "H-alpha", "daylight", "dip", True),
    ReferenceLine("B", 686.72, "O2 band (atmosphere)", "daylight", "dip", True),
    ReferenceLine("a", 718.5, "H2O band (atmosphere)", "daylight", "dip", False),
    ReferenceLine("A", 759.37, "O2 band (atmosphere)", "daylight", "dip", True),
    # The grating's second order puts wavelength L where 2 L falls in the first order: the
    # LED peak again, far to the red side (outside the main spectrum: `--all-columns`). With
    # "LED" it gives two points from the torch alone; both scale with the true LED peak.
    ReferenceLine(
        "LED2",
        900.0,
        "white LED blue peak, 2nd order (2 x 450 nm; same +-10 nm x 2)",
        "phone torch",
        "peak",
        False,
    ),
)
REFERENCE_BY_KEY = {ref.key.lower(): ref for ref in REFERENCE_LINES}


@dataclass(frozen=True)
class Feature:
    kind: str  # "peak" or "dip"
    column: float  # sub-pixel position
    value: float  # spectrum value at the feature (unsmoothed, nearest column)
    prominence: float
    fwhm: float  # px, at half prominence

    def to_dict(self) -> dict[str, float | str]:
        return asdict(self)


def smooth(x: NDArray[np.floating], width: int) -> FloatArray:
    """Moving average over ``width`` columns (odd; edges reflected); width <= 1: a copy."""
    s = np.asarray(x, np.float64)
    if width <= 1 or s.size < 3:
        return s.copy()
    w = int(width) | 1
    pad = np.pad(s, w // 2, mode="reflect")
    return np.convolve(pad, np.ones(w) / w, mode="valid")


def _prominence(s: FloatArray, i: int) -> tuple[float, float]:
    """Prominence of the local maximum ``i`` and its reference (base) level."""
    v = s[i]
    left = s[: i + 1][::-1]
    higher = np.flatnonzero(left > v)
    lmin = float(left[: higher[0]].min()) if higher.size else float(left.min())
    right = s[i:]
    higher = np.flatnonzero(right > v)
    rmin = float(right[: higher[0]].min()) if higher.size else float(right.min())
    base = max(lmin, rmin)
    return float(v - base), base


def _half_width(s: FloatArray, i: int, level: float) -> float:
    """Full width (px) where ``s`` crosses ``level`` on both sides of ``i`` (interpolated)."""
    j = i
    while j > 0 and s[j - 1] > level:
        j -= 1
    left = float(j - 1 + (level - s[j - 1]) / (s[j] - s[j - 1])) if j > 0 else 0.0
    k = i
    while k < len(s) - 1 and s[k + 1] > level:
        k += 1
    if k < len(s) - 1:
        right = float(k + (s[k] - level) / (s[k] - s[k + 1]))
    else:
        right = float(len(s) - 1)
    return right - left


def _subpixel(s: FloatArray, i: int) -> float:
    if 0 < i < len(s) - 1:
        a, b, c = s[i - 1], s[i], s[i + 1]
        den = a - 2 * b + c
        if den < 0:
            return i + 0.5 * (a - c) / den
    return float(i)


def find_features(
    spectrum: NDArray[np.floating],
    kind: str = "peak",
    prominence: float = 0.02,
    smooth_width: int = 5,
    cols: tuple[int, int] | None = None,
    min_distance: int = 3,
) -> list[Feature]:
    """Peaks (``kind="peak"``) or dips (``"dip"``) of a spectrum, strongest first.

    ``prominence`` is a fraction of the spectrum's maximum (of the smoothed signal within
    ``cols``); features closer than ``min_distance`` px to a stronger one are dropped. Only
    features inside ``cols`` (start, end exclusive) count; the search uses the whole
    spectrum so that prominence is not cut at the window edge.
    """
    if kind not in ("peak", "dip"):
        raise ValueError(f"kind must be 'peak' or 'dip', not {kind!r}")
    raw = np.asarray(spectrum, np.float64)
    sm = smooth(raw, smooth_width)
    a, b = cols if cols is not None else (0, len(sm))
    scale = float(np.nanmax(np.abs(sm[a:b]))) if b > a else 0.0
    if scale <= 0:
        return []
    s = sm if kind == "peak" else -sm
    out: list[Feature] = []
    for i in range(max(a, 1), min(b, len(s) - 1)):
        if not (s[i] > s[i - 1] and s[i] >= s[i + 1]):
            continue
        prom, base = _prominence(s, i)
        if prom < prominence * scale:
            continue
        fwhm = _half_width(s, i, base + prom / 2)
        out.append(Feature(kind, _subpixel(s, i), float(raw[i]), prom, fwhm))
    out.sort(key=lambda f: -f.prominence)
    kept: list[Feature] = []
    for f in out:
        if all(abs(f.column - k.column) >= min_distance for k in kept):
            kept.append(f)
    return kept


def load_spectrum(path: Path) -> tuple[FloatArray, FloatArray]:
    """``(columns, values)`` from a saved spectrum.

    CSV: a header, then rows whose first two numbers are column and value (``spectrum.csv``
    of ``peaks``/``wavelength``). NPZ: ``spectrum`` (or the mean of ``spectra``) with
    optional ``columns`` (``record``); columns default to 0..W-1.
    """
    path = Path(path)
    if path.suffix.lower() == ".npz":
        with np.load(path) as d:
            if "spectrum" in d:
                values = np.asarray(d["spectrum"], np.float64)
            elif "spectra" in d:
                values = np.asarray(d["spectra"], np.float64).mean(axis=0)
            else:
                raise ValueError(f"{path}: no 'spectrum' or 'spectra' array")
            columns = (
                np.asarray(d["columns"], np.float64)
                if "columns" in d
                else np.arange(values.size, dtype=np.float64)
            )
        return columns, values
    data = np.genfromtxt(path, delimiter=",", skip_header=1, usecols=(0, 1))
    data = np.atleast_2d(data)
    if data.shape[1] < 2 or not np.isfinite(data).all():
        raise ValueError(f"{path}: expected 'column,value' rows")
    return data[:, 0], data[:, 1]
