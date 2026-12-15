# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import numpy as np
import pytest
from helpers import WL, averaged, gaussian, spectrum

from planktosense_analysis.flags import QualityFlag
from planktosense_analysis.processing import (
    integrate,
    linear_baseline,
    process_measurement,
    subtract_blank,
    window_mean,
)
from planktosense_analysis.spectrum import PhaseRole
from planktosense_analysis.wavelength import SIMULATOR_DEFAULT, WavelengthCalibration

DARK_LEVEL = 600.0


def test_dark_subtraction_and_normalisation():
    signal = gaussian(685, 10, 2000.0)  # counts at 10 ms
    phases = [
        averaged("dark", PhaseRole.DARK, np.full_like(WL, DARK_LEVEL)),
        averaged("sample", PhaseRole.SAMPLE, DARK_LEVEL + signal, light_channel=1),
    ]
    out = process_measurement(phases, SIMULATOR_DEFAULT)
    assert set(out) == {"sample"}  # darks are consumed, not returned
    s = out["sample"]
    np.testing.assert_allclose(s.values, signal / 10.0, atol=1e-9)  # counts per ms
    assert s.unit == "counts/ms"
    assert not s.flags
    # noise = sqrt(5²/100 + 5²/100) / 10 ms
    np.testing.assert_allclose(s.noise, np.sqrt(0.5) / 10.0)


def test_dark_must_match_integration_time():
    phases = [
        averaged("dark", PhaseRole.DARK, np.full_like(WL, DARK_LEVEL), integration_time_us=5000),
        averaged("sample", PhaseRole.SAMPLE, np.full_like(WL, 700.0)),
    ]
    s = process_measurement(phases, SIMULATOR_DEFAULT)["sample"]
    assert QualityFlag.NO_DARK in s.flags
    np.testing.assert_allclose(s.values, 70.0)  # raw counts / 10 ms, not dark-subtracted


def test_fallback_dark_is_used():
    fallback = averaged("dark", PhaseRole.DARK, np.full_like(WL, DARK_LEVEL))
    sample = averaged("sample", PhaseRole.SAMPLE, np.full_like(WL, 700.0))
    s = process_measurement([sample], SIMULATOR_DEFAULT, fallback_darks=[fallback])["sample"]
    assert QualityFlag.NO_DARK not in s.flags
    np.testing.assert_allclose(s.values, 10.0)


def test_flags_propagate():
    phases = [
        averaged("dark", PhaseRole.DARK, np.full_like(WL, DARK_LEVEL)),
        averaged(
            "sample",
            PhaseRole.SAMPLE,
            np.full_like(WL, 700.0),
            n_saturated_frames=3,
            n_dropped_frames=1,
        ),
    ]
    flags = process_measurement(phases, SIMULATOR_DEFAULT)["sample"].flags
    assert flags == {QualityFlag.SATURATED, QualityFlag.FRAMES_DROPPED}


def test_descending_calibration_gives_ascending_output():
    cal = WavelengthCalibration.linear(1000.0, 200.0, 2048, version="rev")
    ramp = np.arange(2048, dtype=float)
    s = process_measurement([averaged("sample", PhaseRole.SAMPLE, ramp)], cal)["sample"]
    assert s.wavelength_nm[0] < s.wavelength_nm[-1]
    assert s.values[0] == pytest.approx(2047 / 10.0)  # pixel 2047 is 200 nm


def test_pixel_count_mismatch_raises():
    sample = averaged("sample", PhaseRole.SAMPLE, np.zeros(2048))
    with pytest.raises(ValueError, match="pixels"):
        process_measurement([sample], WavelengthCalibration.linear(200, 1000, 1024, "x"))


def test_duplicate_phase_names_raise():
    a = averaged("sample", PhaseRole.SAMPLE, np.zeros(2048))
    with pytest.raises(ValueError, match="duplicate"):
        process_measurement([a, a], SIMULATOR_DEFAULT)


def test_blank_subtraction():
    sample = spectrum("sample", PhaseRole.SAMPLE, gaussian(685, 10, 5.0) + 1.0)
    blank = spectrum("blank", PhaseRole.REFERENCE, np.full_like(WL, 1.0))
    out = subtract_blank(sample, blank)
    np.testing.assert_allclose(out.values, gaussian(685, 10, 5.0), atol=1e-12)
    np.testing.assert_allclose(out.noise, np.sqrt(2) * 0.01)


def test_band_helpers():
    s = spectrum("s", PhaseRole.SAMPLE, 2.0 + 0.01 * WL + gaussian(685, 5, 10.0))
    baseline, rms = linear_baseline(s, [(640, 655), (715, 730)])
    np.testing.assert_allclose(baseline, 2.0 + 0.01 * WL, atol=1e-3)
    assert rms < 1e-3
    mask = s.window_mask(600, 770)
    area = integrate(s.wavelength_nm[mask], (s.values - baseline)[mask])
    assert area == pytest.approx(10.0 * 5 * np.sqrt(2 * np.pi), rel=1e-3)
    mean, sem = window_mean(s, 400.0, 5.0)
    assert mean == pytest.approx(6.0, abs=0.01)
    assert sem > 0
