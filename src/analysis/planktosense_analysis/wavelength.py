# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Pixel -> wavelength calibration (polynomial), stored as a versioned JSON file.

File format (``kind: wavelength_calibration``, ``schema_version: 1``)::

    {
      "kind": "wavelength_calibration", "schema_version": 1,
      "version": "s11639-sn1234-2026-12-01",
      "created": "2026-12-01T10:00:00Z",
      "n_pixels": 2048,
      "coefficients": [c0, c1, c2, c3],   # nm = c0 + c1*p + c2*p^2 + ...   (p = pixel index)
      "rms_residual_nm": 0.12,
      "lines": [[pixel, nm], ...],        # reference lines used for the fit
      "source": "Hg-Ar lamp", "notes": ""
    }
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from numpy.polynomial import Polynomial

from .calfile import read_calibration_json, utc_now_iso, write_json_atomic
from .spectrum import FloatArray

KIND = "wavelength_calibration"
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class WavelengthCalibration:
    coefficients: tuple[float, ...]
    n_pixels: int
    version: str
    created: str = ""
    rms_residual_nm: float | None = None
    lines: tuple[tuple[float, float], ...] = ()
    source: str = ""
    notes: str = ""
    _cache: dict[str, FloatArray] = field(default_factory=dict, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.n_pixels < 2:
            raise ValueError("n_pixels must be >= 2")
        if not self.coefficients:
            raise ValueError("coefficients must not be empty")
        check_monotonic(self.wavelengths_unsorted())

    def wavelengths_unsorted(self) -> FloatArray:
        pixels = np.arange(self.n_pixels, dtype=np.float64)
        return np.asarray(Polynomial(self.coefficients)(pixels), dtype=np.float64)

    def wavelengths(self) -> FloatArray:
        """Wavelength (nm) of every pixel, in pixel order (cached)."""
        if "wl" not in self._cache:
            self._cache["wl"] = self.wavelengths_unsorted()
        return self._cache["wl"]

    @property
    def ascending(self) -> bool:
        wl = self.wavelengths()
        return bool(wl[-1] > wl[0])

    # ------------------------------------------------------------------ build

    @classmethod
    def linear(
        cls, start_nm: float, end_nm: float, n_pixels: int, version: str, source: str = ""
    ) -> "WavelengthCalibration":
        slope = (end_nm - start_nm) / (n_pixels - 1)
        return cls((float(start_nm), float(slope)), n_pixels, version, source=source)

    @classmethod
    def fit(
        cls,
        lines: Sequence[tuple[float, float]],
        n_pixels: int,
        version: str,
        degree: int = 3,
        source: str = "",
        notes: str = "",
    ) -> "WavelengthCalibration":
        """Least-squares polynomial fit of reference lines ``(pixel, nm)``.

        Raises ``ValueError`` if there are too few lines or if the result is not strictly
        monotonic over the whole sensor (a bad line assignment usually shows up this way).
        """
        if degree < 1:
            raise ValueError("degree must be >= 1")
        pts = np.asarray(lines, dtype=np.float64)
        if pts.ndim != 2 or pts.shape[1] != 2:
            raise ValueError("lines must be a sequence of (pixel, nm) pairs")
        if len(pts) < degree + 2:
            raise ValueError(
                f"need at least {degree + 2} reference lines for degree {degree} "
                f"(one more than the number of coefficients, to estimate the residual)"
            )
        if len(np.unique(pts[:, 0])) != len(pts):
            raise ValueError("duplicate pixel positions in reference lines")
        if pts[:, 0].min() < 0 or pts[:, 0].max() > n_pixels - 1:
            raise ValueError("reference line pixel outside the sensor")
        poly = Polynomial.fit(pts[:, 0], pts[:, 1], degree).convert()
        residual = pts[:, 1] - poly(pts[:, 0])
        rms = float(np.sqrt(np.mean(residual**2)))
        return cls(
            tuple(float(c) for c in poly.coef),
            n_pixels,
            version,
            created=utc_now_iso(),
            rms_residual_nm=rms,
            lines=tuple((float(p), float(w)) for p, w in pts),
            source=source,
            notes=notes,
        )

    # -------------------------------------------------------------- persist

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": KIND,
            "schema_version": SCHEMA_VERSION,
            "version": self.version,
            "created": self.created,
            "n_pixels": self.n_pixels,
            "coefficients": list(self.coefficients),
            "rms_residual_nm": self.rms_residual_nm,
            "lines": [list(line) for line in self.lines],
            "source": self.source,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "WavelengthCalibration":
        return cls(
            coefficients=tuple(float(c) for c in data["coefficients"]),
            n_pixels=int(data["n_pixels"]),
            version=str(data["version"]),
            created=str(data.get("created", "")),
            rms_residual_nm=data.get("rms_residual_nm"),
            lines=tuple((float(p), float(w)) for p, w in data.get("lines", [])),
            source=str(data.get("source", "")),
            notes=str(data.get("notes", "")),
        )

    def save(self, path: str | Path) -> None:
        write_json_atomic(path, self.to_dict())

    @classmethod
    def load(cls, path: str | Path) -> "WavelengthCalibration":
        return cls.from_dict(read_calibration_json(path, KIND, SCHEMA_VERSION))


def check_monotonic(wavelengths: FloatArray) -> None:
    diffs = np.diff(wavelengths)
    if not (np.all(diffs > 0) or np.all(diffs < 0)):
        raise ValueError("wavelength calibration is not strictly monotonic over the sensor")


#: Simulator default: linear 200-1000 nm over 2048 pixels (S11639-01 nominal range).
#: TODO(spectrometer-hw): replace with a fitted calibration of the real sensor.
SIMULATOR_DEFAULT = WavelengthCalibration.linear(
    200.0, 1000.0, 2048, version="sim-linear-200-1000-v1", source="simulator default"
)


def default_calibration(n_pixels: int) -> WavelengthCalibration:
    if n_pixels == SIMULATOR_DEFAULT.n_pixels:
        return SIMULATOR_DEFAULT
    return WavelengthCalibration.linear(
        200.0, 1000.0, n_pixels, version=f"sim-linear-200-1000-{n_pixels}px-v1"
    )
