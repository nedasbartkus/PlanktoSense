# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Spectrum data types shared by the service and offline analysis.

* ``AcquisitionSettings``: what the device was told to do for a phase.
* ``AveragedSpectrum``: N raw frames of one phase averaged on the Rock (raw counts, no dark
  subtraction, pixel axis).
* ``Spectrum``: a processed spectrum (dark-subtracted, counts per ms, wavelength axis).
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

import numpy as np
from numpy.typing import NDArray

from .flags import QualityFlag

FloatArray = NDArray[np.float64]


class PhaseRole(StrEnum):
    """What a measurement phase is used for."""

    DARK = "dark"  # light off: offset + dark current, subtracted from the other phases
    SAMPLE = "sample"  # the water being measured
    REFERENCE = "reference"  # clean water: absorbance reference / fluorescence blank


@dataclass(frozen=True)
class AcquisitionSettings:
    integration_time_us: int
    #: Spectrometer light channel driven by the Red Pitaya; 0 = all LEDs off.
    light_channel: int = 0

    def __post_init__(self) -> None:
        if self.integration_time_us <= 0:
            raise ValueError("integration_time_us must be > 0")
        if self.light_channel < 0:
            raise ValueError("light_channel must be >= 0")

    @property
    def integration_time_ms(self) -> float:
        return self.integration_time_us / 1000.0

    def to_dict(self) -> dict[str, int]:
        return {
            "integration_time_us": self.integration_time_us,
            "light_channel": self.light_channel,
        }


@dataclass
class AveragedSpectrum:
    """Mean of ``n_averaged`` raw frames taken with identical settings, in raw ADC counts."""

    phase: str
    role: PhaseRole
    settings: AcquisitionSettings
    mean: FloatArray
    #: Per-pixel sample standard deviation of the raw frames (not of the mean).
    std: FloatArray
    n_averaged: int
    t_start: str
    t_end: str
    n_saturated_frames: int = 0
    n_dropped_frames: int = 0
    settings_id: int = 0
    #: Mean excitation monitor reading, ``None`` when the device has no monitor.
    aux_monitor: float | None = None

    @property
    def n_pixels(self) -> int:
        return int(self.mean.shape[0])

    def metadata(self) -> dict[str, Any]:
        """JSON-friendly metadata (everything but the arrays)."""
        return {
            "phase": self.phase,
            "role": str(self.role),
            "settings": self.settings.to_dict(),
            "n_averaged": self.n_averaged,
            "t_start": self.t_start,
            "t_end": self.t_end,
            "n_saturated_frames": self.n_saturated_frames,
            "n_dropped_frames": self.n_dropped_frames,
            "settings_id": self.settings_id,
            "aux_monitor": self.aux_monitor,
        }

    @classmethod
    def from_metadata(
        cls, meta: dict[str, Any], mean: FloatArray, std: FloatArray
    ) -> "AveragedSpectrum":
        return cls(
            phase=str(meta["phase"]),
            role=PhaseRole(meta["role"]),
            settings=AcquisitionSettings(**meta["settings"]),
            mean=np.asarray(mean, dtype=np.float64),
            std=np.asarray(std, dtype=np.float64),
            n_averaged=int(meta["n_averaged"]),
            t_start=str(meta["t_start"]),
            t_end=str(meta["t_end"]),
            n_saturated_frames=int(meta.get("n_saturated_frames", 0)),
            n_dropped_frames=int(meta.get("n_dropped_frames", 0)),
            settings_id=int(meta.get("settings_id", 0)),
            aux_monitor=meta.get("aux_monitor"),
        )


@dataclass
class Spectrum:
    """Processed spectrum on an ascending wavelength axis, in counts per ms of integration."""

    phase: str
    role: PhaseRole
    wavelength_nm: FloatArray
    values: FloatArray
    #: 1-sigma uncertainty of ``values`` (standard error of the averaged mean).
    noise: FloatArray
    settings: AcquisitionSettings
    n_averaged: int
    flags: set[QualityFlag] = field(default_factory=set)
    unit: str = "counts/ms"
    wavelength_cal_version: str = ""
    #: Excitation intensity (monitor reading) if the device has a monitor.
    excitation_intensity: float | None = None
    t_end: str = ""

    def window_mask(self, lo_nm: float, hi_nm: float) -> NDArray[np.bool_]:
        return (self.wavelength_nm >= lo_nm) & (self.wavelength_nm <= hi_nm)
