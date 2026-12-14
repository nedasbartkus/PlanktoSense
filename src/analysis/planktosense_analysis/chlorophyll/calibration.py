# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Relative value (RFU / AU) -> chlorophyll-a µg/L, fitted from a dilution series.

File format (``kind: chlorophyll_calibration``, ``schema_version: 1``)::

    {
      "kind": "chlorophyll_calibration", "schema_version": 1,
      "version": "fluo-2026-12-01", "created": "...",
      "method": "fluorescence", "input_unit": "RFU", "output_unit": "ug/L",
      "slope": 0.0123, "intercept": -0.05,       # ug/L = slope * measured + intercept
      "blank": 4.1,                              # mean measured value of the 0 µg/L standard
      "valid_range": [4.1, 812.0],               # measured values covered by the standards
      "r2": 0.9993, "n_points": 7,
      "points": [[known_ug_per_l, measured], ...],
      "source": "dilution series, Chl-a standard lot X", "notes": ""
    }

TODO(chlorophyll-cal): no chlorophyll standards exist yet; every result is UNCALIBRATED until a
dilution series is measured with the real instrument and fitted with
``python -m planktosense_analysis.cli.fit_chlorophyll_calibration``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..calfile import read_calibration_json, utc_now_iso, write_json_atomic

KIND = "chlorophyll_calibration"
SCHEMA_VERSION = 1
UG_PER_L = "ug/L"


@dataclass(frozen=True)
class ChlorophyllCalibration:
    version: str
    method: str
    input_unit: str
    slope: float
    intercept: float
    valid_range: tuple[float, float]
    r2: float | None = None
    n_points: int = 0
    blank: float | None = None
    points: tuple[tuple[float, float], ...] = ()
    created: str = ""
    source: str = ""
    notes: str = ""

    def __post_init__(self) -> None:
        if not self.slope > 0:
            raise ValueError("calibration slope must be > 0 (more signal = more chlorophyll)")
        if not self.valid_range[0] <= self.valid_range[1]:
            raise ValueError("valid_range must be [lo, hi] with lo <= hi")

    def apply(self, measured: float) -> float:
        return self.slope * measured + self.intercept

    def check_compatible(self, method: str, input_unit: str) -> None:
        if self.method != method or self.input_unit != input_unit:
            raise ValueError(
                f"calibration {self.version!r} is for {self.method}/{self.input_unit}, "
                f"not {method}/{input_unit}"
            )

    @classmethod
    def fit(
        cls,
        known_ug_per_l: Sequence[float],
        measured: Sequence[float],
        method: str,
        input_unit: str,
        version: str,
        source: str = "",
        notes: str = "",
    ) -> "ChlorophyllCalibration":
        """Ordinary least squares ``known = slope * measured + intercept``.

        Needs at least 3 points with at least 2 distinct measured values. The valid range is the
        span of measured values of the standards.
        """
        x = np.asarray(measured, dtype=np.float64)
        y = np.asarray(known_ug_per_l, dtype=np.float64)
        if x.shape != y.shape or x.ndim != 1:
            raise ValueError("known and measured must be 1-D sequences of equal length")
        if len(x) < 3:
            raise ValueError("need at least 3 calibration points")
        if not np.all(np.isfinite(x)) or not np.all(np.isfinite(y)):
            raise ValueError("calibration points must be finite")
        if np.ptp(x) == 0:
            raise ValueError("measured values are all equal")
        if np.any(y < 0):
            raise ValueError("known concentrations must be >= 0")
        slope, intercept = np.polyfit(x, y, 1)
        pred = slope * x + intercept
        ss_res = float(np.sum((y - pred) ** 2))
        ss_tot = float(np.sum((y - y.mean()) ** 2))
        r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 1.0
        zero = x[y == 0]
        return cls(
            version=version,
            method=method,
            input_unit=input_unit,
            slope=float(slope),
            intercept=float(intercept),
            valid_range=(float(x.min()), float(x.max())),
            r2=r2,
            n_points=len(x),
            blank=float(zero.mean()) if len(zero) else None,
            points=tuple((float(a), float(b)) for a, b in zip(y, x, strict=True)),
            created=utc_now_iso(),
            source=source,
            notes=notes,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": KIND,
            "schema_version": SCHEMA_VERSION,
            "version": self.version,
            "created": self.created,
            "method": self.method,
            "input_unit": self.input_unit,
            "output_unit": UG_PER_L,
            "slope": self.slope,
            "intercept": self.intercept,
            "blank": self.blank,
            "valid_range": list(self.valid_range),
            "r2": self.r2,
            "n_points": self.n_points,
            "points": [list(p) for p in self.points],
            "source": self.source,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ChlorophyllCalibration":
        lo, hi = data["valid_range"]
        return cls(
            version=str(data["version"]),
            method=str(data["method"]),
            input_unit=str(data["input_unit"]),
            slope=float(data["slope"]),
            intercept=float(data["intercept"]),
            valid_range=(float(lo), float(hi)),
            r2=data.get("r2"),
            n_points=int(data.get("n_points", 0)),
            blank=data.get("blank"),
            points=tuple((float(a), float(b)) for a, b in data.get("points", [])),
            created=str(data.get("created", "")),
            source=str(data.get("source", "")),
            notes=str(data.get("notes", "")),
        )

    def save(self, path: str | Path) -> None:
        write_json_atomic(path, self.to_dict())

    @classmethod
    def load(cls, path: str | Path) -> "ChlorophyllCalibration":
        return cls.from_dict(read_calibration_json(path, KIND, SCHEMA_VERSION))
