# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Chlorophyll-a fluorescence: band integral at ~685 nm above a linear baseline.

The excitation LED (~450 nm) makes chlorophyll-a emit around 685 nm. The method:

1. optionally subtracts a clean-water blank (removes water Raman, LED leak and stray light),
2. fits a straight baseline through two shoulder windows (default 640-655 and 715-730 nm),
3. integrates ``spectrum - baseline`` over the emission band (default 670-700 nm),
4. divides by the excitation intensity relative to ``excitation_reference`` when the device
   reports one (no monitor photodiode is planned, so this is normally off).

The spectra are already in counts per ms, so the result does not depend on integration time.
Unit: RFU, defined here as baseline-corrected counts·nm per ms of integration.

SNR = integral / (shoulder RMS residual · pixel spacing · sqrt(pixels in band)).
PEAK_SHIFTED: the highest point of the baseline-corrected spectrum (peak search window) is
outside ``expected_peak_nm`` while standing at least 5 shoulder-RMS above the baseline.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..flags import DEFAULT_FATAL_FLAGS, QualityFlag, parse_flags
from ..processing import integrate, linear_baseline, subtract_blank
from ..spectrum import Spectrum
from .base import ChlorophyllMethod, RelativeEstimate, inherited_flags, pair

#: A peak this many shoulder-noise RMS above the baseline is "clear" (PEAK_SHIFTED check).
PEAK_PROMINENCE = 5.0


@dataclass(frozen=True)
class FluorescenceConfig:
    sample_phase: str = "sample"
    #: Clean-water blank phase (from ``capture-reference``); ``""`` = no blank subtraction.
    blank_phase: str = ""
    band_nm: tuple[float, float] = (670.0, 700.0)
    shoulders_nm: tuple[tuple[float, float], ...] = ((640.0, 655.0), (715.0, 730.0))
    #: The emission peak must fall in here, otherwise PEAK_SHIFTED.
    expected_peak_nm: tuple[float, float] = (675.0, 695.0)
    #: Where to look for the peak.
    peak_search_nm: tuple[float, float] = (655.0, 715.0)
    min_snr: float = 10.0
    #: Excitation monitor reading that corresponds to 1.0 (``None`` = no normalisation).
    excitation_reference: float | None = None
    fatal_flags: frozenset[QualityFlag] = DEFAULT_FATAL_FLAGS

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_phase": self.sample_phase,
            "blank_phase": self.blank_phase,
            "band_nm": list(self.band_nm),
            "shoulders_nm": [list(s) for s in self.shoulders_nm],
            "expected_peak_nm": list(self.expected_peak_nm),
            "peak_search_nm": list(self.peak_search_nm),
            "min_snr": self.min_snr,
            "excitation_reference": self.excitation_reference,
            "fatal_flags": sorted(str(f) for f in self.fatal_flags),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "FluorescenceConfig":
        d = cls()
        unknown = set(data) - set(d.to_dict())
        if unknown:
            raise ValueError(f"unknown fluorescence settings: {sorted(unknown)}")
        shoulders = data.get("shoulders_nm", d.shoulders_nm)
        if not isinstance(shoulders, (list, tuple)) or len(shoulders) < 1:
            raise ValueError("shoulders_nm must be a list of [lo, hi] windows")
        ref = data.get("excitation_reference", d.excitation_reference)
        return cls(
            sample_phase=str(data.get("sample_phase", d.sample_phase)),
            blank_phase=str(data.get("blank_phase", d.blank_phase)),
            band_nm=pair(data.get("band_nm", d.band_nm), "band_nm"),
            shoulders_nm=tuple(pair(s, "shoulders_nm") for s in shoulders),
            expected_peak_nm=pair(
                data.get("expected_peak_nm", d.expected_peak_nm), "expected_peak_nm"
            ),
            peak_search_nm=pair(data.get("peak_search_nm", d.peak_search_nm), "peak_search_nm"),
            min_snr=float(data.get("min_snr", d.min_snr)),
            # TOML has no null: false (or 0) also means "no normalisation".
            excitation_reference=None if ref is None or ref is False or ref == 0 else float(ref),
            fatal_flags=parse_flags(data["fatal_flags"])
            if "fatal_flags" in data
            else d.fatal_flags,
        )


class FluorescenceBandIntegral(ChlorophyllMethod[FluorescenceConfig]):
    name = "fluorescence"
    relative_unit = "RFU"

    @classmethod
    def default_config(cls) -> FluorescenceConfig:
        return FluorescenceConfig()

    @classmethod
    def config_from_dict(cls, data: Mapping[str, Any]) -> FluorescenceConfig:
        return FluorescenceConfig.from_dict(data)

    def measure(
        self, spectra: Mapping[str, Spectrum], config: FluorescenceConfig
    ) -> RelativeEstimate:
        sample = spectra.get(config.sample_phase)
        if sample is None:
            raise ValueError(f"fluorescence needs phase {config.sample_phase!r}")
        flags = inherited_flags(sample)
        if config.blank_phase:
            blank = spectra.get(config.blank_phase)
            if blank is None:
                flags.add(QualityFlag.NO_REFERENCE)
            else:
                sample = subtract_blank(sample, blank)
                flags |= blank.flags

        baseline, shoulder_rms = linear_baseline(sample, config.shoulders_nm)
        corrected = sample.values - baseline
        band = sample.window_mask(*config.band_nm)
        n_band = int(band.sum())
        if n_band < 2:
            raise ValueError(f"emission band {config.band_nm} has fewer than 2 pixels")
        wl = sample.wavelength_nm
        integral = integrate(wl[band], corrected[band])
        spacing = float(np.mean(np.diff(wl[band])))
        noise = shoulder_rms * spacing * np.sqrt(n_band)
        snr = abs(integral) / noise if noise > 0 else float("inf")

        search = sample.window_mask(*config.peak_search_nm)
        i_peak = int(np.argmax(corrected[search]))
        peak_nm = float(wl[search][i_peak])
        peak_height = float(corrected[search][i_peak])
        prominence = peak_height / shoulder_rms if shoulder_rms > 0 else float("inf")

        diagnostics = {
            "band_integral": integral,
            "snr": round(snr, 3) if np.isfinite(snr) else 1e9,
            "peak_nm": peak_nm,
            "peak_prominence": round(prominence, 3) if np.isfinite(prominence) else 1e9,
            "shoulder_rms": shoulder_rms,
            "baseline_at_685nm": float(np.interp(685.0, wl, baseline)),
        }
        if snr < config.min_snr:
            flags.add(QualityFlag.LOW_SNR)
        # Checked whenever a clear peak stands out (not only at high band SNR): a peak shifted
        # into a shoulder window spoils the baseline and the SNR, and must still be reported.
        in_window = config.expected_peak_nm[0] <= peak_nm <= config.expected_peak_nm[1]
        if prominence >= PEAK_PROMINENCE and not in_window:
            flags.add(QualityFlag.PEAK_SHIFTED)

        value = integral
        if config.excitation_reference is not None and sample.excitation_intensity:
            factor = sample.excitation_intensity / config.excitation_reference
            value = integral / factor
            diagnostics["excitation_factor"] = factor

        return RelativeEstimate(
            value=float(value),
            flags=flags,
            diagnostics=diagnostics,
            wavelength_cal_version=sample.wavelength_cal_version,
        )
