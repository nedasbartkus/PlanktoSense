# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Processing of averaged spectra: dark subtraction, normalisation, wavelength axis, blank.

Order (per non-dark phase):

1. dark subtraction with the dark phase of the same integration time (``NO_DARK`` otherwise),
2. normalisation to counts per ms of integration time,
3. pixel -> nm with the wavelength calibration (output always on an ascending axis),
4. optional blank / reference subtraction (``subtract_blank``), done by the methods that need it.
"""

from collections.abc import Iterable, Mapping
from dataclasses import replace

import numpy as np

from .flags import QualityFlag
from .spectrum import AveragedSpectrum, FloatArray, PhaseRole, Spectrum
from .wavelength import WavelengthCalibration


def match_dark(
    darks: Iterable[AveragedSpectrum], sample: AveragedSpectrum
) -> AveragedSpectrum | None:
    """First dark with the same integration time as ``sample`` (dark current scales with it)."""
    for dark in darks:
        if dark.settings.integration_time_us == sample.settings.integration_time_us:
            if dark.n_pixels != sample.n_pixels:
                raise ValueError(f"dark {dark.phase!r} and {sample.phase!r} differ in pixels")
            return dark
    return None


def process_phase(
    sample: AveragedSpectrum,
    dark: AveragedSpectrum | None,
    wavelength_cal: WavelengthCalibration,
) -> Spectrum:
    if sample.n_pixels != wavelength_cal.n_pixels:
        raise ValueError(
            f"{sample.phase!r} has {sample.n_pixels} pixels, wavelength calibration "
            f"{wavelength_cal.version!r} has {wavelength_cal.n_pixels}"
        )
    if sample.n_averaged < 1:
        raise ValueError(f"{sample.phase!r} has no frames")
    flags: set[QualityFlag] = set()
    sem2 = sample.std**2 / sample.n_averaged
    if dark is None:
        counts = sample.mean.copy()
        flags.add(QualityFlag.NO_DARK)
    else:
        counts = sample.mean - dark.mean
        sem2 = sem2 + dark.std**2 / max(dark.n_averaged, 1)
        if dark.n_saturated_frames:
            flags.add(QualityFlag.SATURATED)
        if dark.n_dropped_frames:
            flags.add(QualityFlag.FRAMES_DROPPED)
    if sample.n_saturated_frames:
        flags.add(QualityFlag.SATURATED)
    if sample.n_dropped_frames:
        flags.add(QualityFlag.FRAMES_DROPPED)

    t_ms = sample.settings.integration_time_ms
    values = counts / t_ms
    noise = np.sqrt(sem2) / t_ms
    wl = wavelength_cal.wavelengths()
    if not wavelength_cal.ascending:
        wl, values, noise = wl[::-1], values[::-1], noise[::-1]
    return Spectrum(
        phase=sample.phase,
        role=sample.role,
        wavelength_nm=np.ascontiguousarray(wl),
        values=np.ascontiguousarray(values),
        noise=np.ascontiguousarray(noise),
        settings=sample.settings,
        n_averaged=sample.n_averaged,
        flags=flags,
        wavelength_cal_version=wavelength_cal.version,
        excitation_intensity=sample.aux_monitor,
        t_end=sample.t_end,
    )


def process_measurement(
    averaged: Iterable[AveragedSpectrum],
    wavelength_cal: WavelengthCalibration,
    fallback_darks: Iterable[AveragedSpectrum] = (),
) -> dict[str, Spectrum]:
    """Process every non-dark phase; returns ``{phase name: Spectrum}``.

    Darks of the measurement itself win over ``fallback_darks`` (e.g. from ``capture-dark``).
    """
    phases = list(averaged)
    names = [p.phase for p in phases]
    if len(set(names)) != len(names):
        raise ValueError(f"duplicate phase names: {names}")
    darks = [p for p in phases if p.role is PhaseRole.DARK] + list(fallback_darks)
    return {
        p.phase: process_phase(p, match_dark(darks, p), wavelength_cal)
        for p in phases
        if p.role is not PhaseRole.DARK
    }


def subtract_blank(sample: Spectrum, blank: Spectrum) -> Spectrum:
    """``sample - blank`` (both already in counts/ms), e.g. removes water Raman and LED leak."""
    if sample.wavelength_nm.shape != blank.wavelength_nm.shape or not np.allclose(
        sample.wavelength_nm, blank.wavelength_nm
    ):
        raise ValueError("blank and sample are on different wavelength axes")
    return replace(
        sample,
        values=sample.values - blank.values,
        noise=np.sqrt(sample.noise**2 + blank.noise**2),
        flags=sample.flags | blank.flags,
    )


# ----------------------------------------------------------------- band helpers


def window_mean(spectrum: Spectrum, center_nm: float, half_width_nm: float) -> tuple[float, float]:
    """Mean and its standard error over ``center ± half_width`` nm."""
    mask = spectrum.window_mask(center_nm - half_width_nm, center_nm + half_width_nm)
    n = int(mask.sum())
    if n == 0:
        raise ValueError(f"no pixels in {center_nm} ± {half_width_nm} nm")
    mean = float(spectrum.values[mask].mean())
    sem = float(np.sqrt(np.sum(spectrum.noise[mask] ** 2)) / n)
    return mean, sem


def integrate(wavelength_nm: FloatArray, values: FloatArray) -> float:
    """Trapezoidal integral over the wavelength axis (unit: value unit x nm)."""
    if len(values) < 2:
        return 0.0
    return float(np.trapezoid(values, wavelength_nm))


def linear_baseline(
    spectrum: Spectrum, windows: Iterable[tuple[float, float]]
) -> tuple[FloatArray, float]:
    """Straight line fitted through the pixels of ``windows``.

    Returns the baseline over the whole axis and the RMS residual of the fit (an estimate of
    the per-pixel noise in the shoulders).
    """
    mask = np.zeros_like(spectrum.wavelength_nm, dtype=bool)
    for lo, hi in windows:
        mask |= spectrum.window_mask(lo, hi)
    if int(mask.sum()) < 3:
        raise ValueError("baseline windows contain fewer than 3 pixels")
    x, y = spectrum.wavelength_nm[mask], spectrum.values[mask]
    coef = np.polyfit(x, y, 1)
    residual = y - np.polyval(coef, x)
    rms = float(np.sqrt(np.sum(residual**2) / max(len(x) - 2, 1)))
    return np.asarray(np.polyval(coef, spectrum.wavelength_nm), dtype=np.float64), rms


def spectra_by_role(spectra: Mapping[str, Spectrum], role: PhaseRole) -> list[Spectrum]:
    return [s for s in spectra.values() if s.role is role]
