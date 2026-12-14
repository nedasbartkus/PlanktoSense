# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Small synthetic spectra for unit tests (the full simulator lives in the controller)."""

import numpy as np

from planktosense_analysis.spectrum import (
    AcquisitionSettings,
    AveragedSpectrum,
    FloatArray,
    PhaseRole,
    Spectrum,
)
from planktosense_analysis.wavelength import SIMULATOR_DEFAULT

WL = SIMULATOR_DEFAULT.wavelengths()
T0, T1 = "2026-11-26T12:00:00.000Z", "2026-11-26T12:00:01.000Z"


def gaussian(center: float, sigma: float, amplitude: float = 1.0) -> FloatArray:
    return amplitude * np.exp(-0.5 * ((WL - center) / sigma) ** 2)


def averaged(
    phase: str,
    role: PhaseRole,
    mean: FloatArray,
    integration_time_us: int = 10_000,
    light_channel: int = 0,
    n: int = 100,
    std: float = 5.0,
    **kw: object,
) -> AveragedSpectrum:
    return AveragedSpectrum(
        phase=phase,
        role=role,
        settings=AcquisitionSettings(integration_time_us, light_channel),
        mean=np.asarray(mean, dtype=np.float64),
        std=np.full_like(WL, std),
        n_averaged=n,
        t_start=T0,
        t_end=T1,
        **kw,  # type: ignore[arg-type]
    )


def spectrum(
    phase: str,
    role: PhaseRole,
    values: FloatArray,
    noise: float = 0.01,
    integration_time_us: int = 10_000,
    light_channel: int = 0,
) -> Spectrum:
    return Spectrum(
        phase=phase,
        role=role,
        wavelength_nm=WL.copy(),
        values=np.asarray(values, dtype=np.float64),
        noise=np.full_like(WL, noise),
        settings=AcquisitionSettings(integration_time_us, light_channel),
        n_averaged=100,
        wavelength_cal_version=SIMULATOR_DEFAULT.version,
    )
