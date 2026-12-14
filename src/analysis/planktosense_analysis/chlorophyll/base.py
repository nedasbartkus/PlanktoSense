# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``ChlorophyllMethod`` interface and ``ChlorophyllResult``.

A method turns processed spectra into a *relative* value (RFU for fluorescence, AU for
absorbance) plus flags and diagnostics (``measure``). ``estimate`` then applies the optional
``ChlorophyllCalibration`` (relative -> µg/L), the range / sign flags and the ``ok`` decision,
the same way for every method.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar, Protocol

from ..flags import QualityFlag
from ..spectrum import Spectrum
from .calibration import UG_PER_L, ChlorophyllCalibration


class MethodConfig(Protocol):
    @property
    def fatal_flags(self) -> frozenset[QualityFlag]: ...

    def to_dict(self) -> dict[str, Any]: ...


@dataclass
class RelativeEstimate:
    """What a method measures before calibration."""

    value: float | None
    flags: set[QualityFlag] = field(default_factory=set)
    diagnostics: dict[str, float] = field(default_factory=dict)
    wavelength_cal_version: str = ""
    placeholder_coefficients: bool = False


@dataclass
class ChlorophyllResult:
    method: str
    #: Calibrated (µg/L) if a calibration is loaded, else the relative value. ``None`` when the
    #: estimate cannot be computed (e.g. no reference); ``ok`` is then false.
    value: float | None
    unit: str
    relative_value: float | None
    relative_unit: str
    flags: set[QualityFlag]
    ok: bool
    diagnostics: dict[str, float]
    calibration_version: str | None
    wavelength_cal_version: str
    placeholder_coefficients: bool = False

    def sorted_flags(self) -> list[str]:
        return sorted(str(f) for f in self.flags)

    def to_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "value": self.value,
            "unit": self.unit,
            "relative_value": self.relative_value,
            "relative_unit": self.relative_unit,
            "flags": self.sorted_flags(),
            "ok": self.ok,
            "diagnostics": dict(self.diagnostics),
            "calibration_version": self.calibration_version,
            "wavelength_cal_version": self.wavelength_cal_version,
            "placeholder_coefficients": self.placeholder_coefficients,
        }


class ChlorophyllMethod[C: MethodConfig](ABC):
    #: Name used in config, MQTT (``method``) and calibration files.
    name: ClassVar[str]
    #: Unit of the uncalibrated value.
    relative_unit: ClassVar[str]

    @classmethod
    @abstractmethod
    def default_config(cls) -> C: ...

    @classmethod
    @abstractmethod
    def config_from_dict(cls, data: Mapping[str, Any]) -> C: ...

    @abstractmethod
    def measure(self, spectra: Mapping[str, Spectrum], config: C) -> RelativeEstimate:
        """Compute the relative estimate from processed spectra keyed by phase name."""

    def estimate(
        self,
        spectra: Mapping[str, Spectrum],
        config: C | None = None,
        calibration: ChlorophyllCalibration | None = None,
    ) -> ChlorophyllResult:
        config = config if config is not None else self.default_config()
        raw = self.measure(spectra, config)
        flags = set(raw.flags)
        if raw.placeholder_coefficients:
            flags.add(QualityFlag.PLACEHOLDER_COEFFICIENTS)

        value = raw.value
        unit = self.relative_unit
        cal_version = None
        if calibration is None:
            flags.add(QualityFlag.UNCALIBRATED)
        else:
            calibration.check_compatible(self.name, self.relative_unit)
            cal_version = calibration.version
            unit = UG_PER_L
            if raw.value is not None:
                value = calibration.apply(raw.value)
                lo, hi = calibration.valid_range
                if raw.value > hi:
                    flags.add(QualityFlag.ABOVE_CALIBRATION_RANGE)
                elif raw.value < lo:
                    flags.add(QualityFlag.BELOW_CALIBRATION_RANGE)
        if value is not None and value < 0:
            flags.add(QualityFlag.NEGATIVE)

        ok = value is not None and not (flags & config.fatal_flags)
        return ChlorophyllResult(
            method=self.name,
            value=value,
            unit=unit,
            relative_value=raw.value,
            relative_unit=self.relative_unit,
            flags=flags,
            ok=ok,
            diagnostics=raw.diagnostics,
            calibration_version=cal_version,
            wavelength_cal_version=raw.wavelength_cal_version,
            placeholder_coefficients=raw.placeholder_coefficients,
        )


def inherited_flags(*spectra: Spectrum) -> set[QualityFlag]:
    """Acquisition flags of the spectra a result was computed from."""
    out: set[QualityFlag] = set()
    for s in spectra:
        out |= s.flags
    return out


def pair(value: object, name: str) -> tuple[float, float]:
    """Parse a ``[lo, hi]`` pair from config."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise ValueError(f"{name} must be [lo, hi], got {value!r}")
    lo, hi = float(value[0]), float(value[1])
    if not lo < hi:
        raise ValueError(f"{name}: lo must be < hi, got {value!r}")
    return lo, hi
