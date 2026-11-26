# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Chlorophyll from multi-wavelength absorbance (Beer-Lambert against clean water).

For every configured LED channel (defaults 620 / 645 / 660 nm)::

    A_i = -log10( mean(I_sample - I_dark) / mean(I_ref - I_dark) )   over center ± half_width_nm

Dark subtraction and counts/ms normalisation already happened in processing, so the sample
and the clean-water reference may use different integration times. An optional turbidity
channel (e.g. ~750 nm, where chlorophyll barely absorbs) is subtracted from every A_i as a
scattering correction. The estimate is a linear combination::

    value = (intercept + sum_i coefficient_i * A_i) / path_length_cm

PLACEHOLDER COEFFICIENTS
------------------------
The default coefficients are NOT validated for this instrument. They have the shape of the
classic trichromatic equation of Jeffrey & Humphrey (1975)::

    Chl a [µg/mL extract] = 11.85 E664 - 1.54 E647 - 0.08 E630

mapped onto the nearest LEDs (660 / 645 / 620 nm). That equation is for 90 % acetone extracts
measured with a narrow-band spectrophotometer; it does not apply to whole-water (in vivo)
absorbance through ~20 nm wide LEDs. Results carry ``placeholder_coefficients: true`` and the
PLACEHOLDER_COEFFICIENTS flag until real coefficients are set.
TODO(chlorophyll-cal): derive coefficients (or rely on a ChlorophyllCalibration fit) from
measurements with this instrument.

Expect tiny absorbances: in vivo chlorophyll-a absorbs ~0.02 m^-1 per µg/L at 675 nm, i.e.
A ~ 1e-4 per µg/L in a 1 cm cell. Natural water (0.1-20 µg/L) needs a long path length,
pre-concentration or very stable LEDs; the LOW_SNR flag reports when the signal is lost in noise.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..flags import DEFAULT_FATAL_FLAGS, QualityFlag, parse_flags
from ..processing import window_mean
from ..spectrum import Spectrum
from .base import ChlorophyllMethod, RelativeEstimate, inherited_flags

LN10 = math.log(10.0)


@dataclass(frozen=True)
class AbsorbanceChannel:
    name: str
    wavelength_nm: float
    sample_phase: str
    reference_phase: str
    coefficient: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "wavelength_nm": self.wavelength_nm,
            "sample_phase": self.sample_phase,
            "reference_phase": self.reference_phase,
            "coefficient": self.coefficient,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AbsorbanceChannel":
        unknown = set(data) - {
            "name",
            "wavelength_nm",
            "sample_phase",
            "reference_phase",
            "coefficient",
        }
        if unknown:
            raise ValueError(f"unknown absorbance channel settings: {sorted(unknown)}")
        name = str(data["name"])
        return cls(
            name=name,
            wavelength_nm=float(data["wavelength_nm"]),
            sample_phase=str(data.get("sample_phase", f"sample_{name}")),
            reference_phase=str(data.get("reference_phase", f"reference_{name}")),
            coefficient=float(data.get("coefficient", 0.0)),
        )


#: PLACEHOLDER coefficients: Jeffrey & Humphrey (1975) trichromatic shape, see module docstring.
#: TODO(chlorophyll-cal): replace with coefficients valid for this instrument.
PLACEHOLDER_CHANNELS: tuple[AbsorbanceChannel, ...] = (
    AbsorbanceChannel("620", 620.0, "sample_620", "reference_620", -0.08),
    AbsorbanceChannel("645", 645.0, "sample_645", "reference_645", -1.54),
    AbsorbanceChannel("660", 660.0, "sample_660", "reference_660", 11.85),
)


@dataclass(frozen=True)
class AbsorbanceConfig:
    channels: tuple[AbsorbanceChannel, ...] = PLACEHOLDER_CHANNELS
    #: Scattering correction channel (its absorbance is subtracted from every channel).
    turbidity: AbsorbanceChannel | None = None
    half_width_nm: float = 5.0
    intercept: float = 0.0
    path_length_cm: float = 1.0
    #: True while the coefficients are the unvalidated defaults. Set false only for real ones.
    placeholder: bool = True
    min_snr: float = 3.0
    fatal_flags: frozenset[QualityFlag] = DEFAULT_FATAL_FLAGS

    def __post_init__(self) -> None:
        if not self.channels:
            raise ValueError("absorbance needs at least one channel")
        if self.path_length_cm <= 0:
            raise ValueError("path_length_cm must be > 0")
        if self.half_width_nm <= 0:
            raise ValueError("half_width_nm must be > 0")

    def to_dict(self) -> dict[str, Any]:
        return {
            "channels": [c.to_dict() for c in self.channels],
            "turbidity": None if self.turbidity is None else self.turbidity.to_dict(),
            "half_width_nm": self.half_width_nm,
            "intercept": self.intercept,
            "path_length_cm": self.path_length_cm,
            "placeholder": self.placeholder,
            "min_snr": self.min_snr,
            "fatal_flags": sorted(str(f) for f in self.fatal_flags),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "AbsorbanceConfig":
        d = cls()
        unknown = set(data) - set(d.to_dict())
        if unknown:
            raise ValueError(f"unknown absorbance settings: {sorted(unknown)}")
        channels = (
            tuple(AbsorbanceChannel.from_dict(c) for c in data["channels"])
            if "channels" in data
            else d.channels
        )
        turbidity = data.get("turbidity")
        return cls(
            channels=channels,
            turbidity=AbsorbanceChannel.from_dict(turbidity) if turbidity else None,
            half_width_nm=float(data.get("half_width_nm", d.half_width_nm)),
            intercept=float(data.get("intercept", d.intercept)),
            path_length_cm=float(data.get("path_length_cm", d.path_length_cm)),
            placeholder=bool(data.get("placeholder", d.placeholder)),
            min_snr=float(data.get("min_snr", d.min_snr)),
            fatal_flags=parse_flags(data["fatal_flags"])
            if "fatal_flags" in data
            else d.fatal_flags,
        )


class AbsorbanceMultiWavelength(ChlorophyllMethod[AbsorbanceConfig]):
    name = "absorbance"
    relative_unit = "AU"

    @classmethod
    def default_config(cls) -> AbsorbanceConfig:
        return AbsorbanceConfig()

    @classmethod
    def config_from_dict(cls, data: Mapping[str, Any]) -> AbsorbanceConfig:
        return AbsorbanceConfig.from_dict(data)

    def _absorbance(
        self,
        spectra: Mapping[str, Spectrum],
        channel: AbsorbanceChannel,
        config: AbsorbanceConfig,
        flags: set[QualityFlag],
    ) -> tuple[float, float] | None:
        """``(A, sigma_A)`` for one channel, or ``None`` (flags explain why)."""
        sample = spectra.get(channel.sample_phase)
        if sample is None:
            raise ValueError(f"absorbance needs phase {channel.sample_phase!r}")
        reference = spectra.get(channel.reference_phase)
        if reference is None:
            flags.add(QualityFlag.NO_REFERENCE)
            return None
        flags |= inherited_flags(sample, reference)
        i_s, s_s = window_mean(sample, channel.wavelength_nm, config.half_width_nm)
        i_r, s_r = window_mean(reference, channel.wavelength_nm, config.half_width_nm)
        if i_s <= 0 or i_r <= 0:
            flags.add(QualityFlag.LOW_SNR)
            return None
        a = -math.log10(i_s / i_r)
        sigma = math.hypot(s_s / i_s, s_r / i_r) / LN10
        return a, sigma

    def measure(
        self, spectra: Mapping[str, Spectrum], config: AbsorbanceConfig
    ) -> RelativeEstimate:
        flags: set[QualityFlag] = set()
        diagnostics: dict[str, float] = {"path_length_cm": config.path_length_cm}
        turb = (0.0, 0.0)
        computable = True
        if config.turbidity is not None:
            got = self._absorbance(spectra, config.turbidity, config, flags)
            if got is None:
                computable = False
            else:
                turb = got
                diagnostics[f"absorbance_{config.turbidity.name}"] = got[0]

        total, var = config.intercept, 0.0
        wl_version = ""
        for channel in config.channels:
            got = self._absorbance(spectra, channel, config, flags)
            wl_version = wl_version or spectra[channel.sample_phase].wavelength_cal_version
            if got is None:
                computable = False
                continue
            a = got[0] - turb[0]
            sigma2 = got[1] ** 2 + turb[1] ** 2
            diagnostics[f"absorbance_{channel.name}"] = a
            total += channel.coefficient * a
            var += channel.coefficient**2 * sigma2

        if not computable:
            return RelativeEstimate(
                value=None,
                flags=flags,
                diagnostics=diagnostics,
                wavelength_cal_version=wl_version,
                placeholder_coefficients=config.placeholder,
            )
        value = total / config.path_length_cm
        sigma = math.sqrt(var) / config.path_length_cm
        snr = abs(value) / sigma if sigma > 0 else float("inf")
        diagnostics["sigma"] = sigma
        diagnostics["snr"] = round(snr, 3) if math.isfinite(snr) else 1e9
        if snr < config.min_snr:
            flags.add(QualityFlag.LOW_SNR)
        return RelativeEstimate(
            value=value,
            flags=flags,
            diagnostics=diagnostics,
            wavelength_cal_version=wl_version,
            placeholder_coefficients=config.placeholder,
        )
