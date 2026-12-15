# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Provisional pixel -> wavelength fit for the Gaudi camera, using
:class:`planktosense_analysis.wavelength.WavelengthCalibration` (the file the frame source
loads). Pixel = full-frame column (0 .. width-1), not flipped.
"""

from dataclasses import dataclass

import numpy as np
from numpy.polynomial import Polynomial
from planktosense_analysis.wavelength import WavelengthCalibration

from .peaks import REFERENCE_BY_KEY

#: Chlorophyll-a fluorescence band the instrument must cover.
REQUIRED_RANGE_NM = (670.0, 730.0)


@dataclass(frozen=True)
class Point:
    pixel: float
    nm: float
    label: str = ""


def parse_nm(text: str) -> tuple[float, str]:
    """A wavelength in nm, or a reference-line key (``D``, ``F``, ``Hg546``, ``LED``...)."""
    t = text.strip()
    ref = REFERENCE_BY_KEY.get(t.lower())
    if ref is not None:
        return ref.nm, f"{ref.key} ({ref.name})"
    try:
        nm = float(t)
    except ValueError:
        raise ValueError(f"{text!r} is neither a wavelength nor a known line") from None
    if not 200 <= nm <= 1200:
        raise ValueError(f"{nm} nm is outside 200-1200 nm")
    return nm, ""


def parse_points(text: str) -> list[Point]:
    """``PIXEL:NM,PIXEL:NM,...`` (NM may be a line key, e.g. ``512.3:D``)."""
    points = []
    for item in filter(None, (x.strip() for x in text.split(","))):
        pixel, sep, nm = item.partition(":")
        if not sep:
            raise ValueError(f"{item!r}: expected PIXEL:NM")
        value, label = parse_nm(nm)
        points.append(Point(float(pixel), value, label))
    return points


def fit_points(
    points: list[Point],
    n_pixels: int,
    version: str,
    max_degree: int = 3,
    source: str = "",
    notes: str = "",
) -> tuple[WavelengthCalibration, int]:
    """Calibration through ``points``: a straight line through 2 points; with more, a
    least-squares polynomial of degree ``min(max_degree, 3, n - 2)`` (one spare point for the
    residual), lowered until the result is monotonic over the whole sensor.

    Raises ``ValueError`` with fewer than 2 points, duplicate pixels, or no monotonic fit.
    """
    if len(points) < 2:
        raise ValueError("need at least 2 points")
    pix = [p.pixel for p in points]
    if len(set(pix)) != len(pix):
        raise ValueError("duplicate pixel positions")
    if len(points) == 2:
        (p0, w0), (p1, w1) = ((p.pixel, p.nm) for p in points)
        slope = (w1 - w0) / (p1 - p0)
        cal = WavelengthCalibration(
            (w0 - slope * p0, slope),
            n_pixels,
            version,
            created=_now(),
            rms_residual_nm=None,  # 2 points: no residual
            lines=tuple((p.pixel, p.nm) for p in points),
            source=source,
            notes=notes,
        )
        return cal, 1
    lines = [(p.pixel, p.nm) for p in points]
    error: ValueError | None = None
    for degree in range(min(max_degree, 3, len(points) - 2), 0, -1):
        try:
            return (
                WavelengthCalibration.fit(lines, n_pixels, version, degree, source, notes),
                degree,
            )
        except ValueError as e:  # usually: not monotonic over the sensor
            error = e
    raise ValueError(f"no monotonic fit: {error}")


def _now() -> str:
    from planktosense_analysis.calfile import utc_now_iso

    return utc_now_iso()


def residuals(cal: WavelengthCalibration, points: list[Point]) -> list[float]:
    poly = Polynomial(cal.coefficients)
    return [float(p.nm - poly(p.pixel)) for p in points]


def nm_at(cal: WavelengthCalibration, pixel: float) -> float:
    return float(Polynomial(cal.coefficients)(pixel))


def nm_per_px(cal: WavelengthCalibration, pixel: float) -> float:
    return float(Polynomial(cal.coefficients).deriv()(pixel))


def pixel_of(cal: WavelengthCalibration, nm: float) -> float | None:
    """Column (fractional) where the calibration gives ``nm``; None if not on the sensor."""
    wl = cal.wavelengths()
    order = np.argsort(wl)
    if not wl.min() <= nm <= wl.max():
        return None
    return float(np.interp(nm, wl[order], np.arange(len(wl), dtype=np.float64)[order]))


def covers(cal: WavelengthCalibration, cols: tuple[int, int], band: tuple[float, float]) -> bool:
    """Whether columns ``cols`` (start, end exclusive) span the wavelengths ``band``."""
    a, b = sorted((nm_at(cal, cols[0]), nm_at(cal, cols[1] - 1)))
    return a <= band[0] and b >= band[1]
