# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import json

import numpy as np
import pytest

from planktosense_analysis.wavelength import (
    SIMULATOR_DEFAULT,
    WavelengthCalibration,
    default_calibration,
)


def test_simulator_default_is_linear_200_1000():
    wl = SIMULATOR_DEFAULT.wavelengths()
    assert wl.shape == (2048,)
    assert wl[0] == pytest.approx(200.0)
    assert wl[-1] == pytest.approx(1000.0)
    assert SIMULATOR_DEFAULT.ascending
    assert default_calibration(2048) is SIMULATOR_DEFAULT
    assert default_calibration(1024).wavelengths()[-1] == pytest.approx(1000.0)


def test_fit_recovers_cubic_and_round_trips(tmp_path):
    true = np.polynomial.Polynomial([300.0, 0.35, 2e-5, -4e-9])
    pixels = np.array([50, 300, 610, 900, 1200, 1500, 1800, 2000], dtype=float)
    lines = list(zip(pixels, true(pixels), strict=True))
    cal = WavelengthCalibration.fit(lines, 2048, version="test-v1", degree=3, source="Hg-Ar")
    assert cal.rms_residual_nm is not None and cal.rms_residual_nm < 1e-6
    np.testing.assert_allclose(cal.wavelengths(), true(np.arange(2048)), atol=1e-6)

    path = tmp_path / "wl.json"
    cal.save(path)
    assert json.loads(path.read_text())["kind"] == "wavelength_calibration"
    loaded = WavelengthCalibration.load(path)
    assert loaded == cal
    np.testing.assert_allclose(loaded.wavelengths(), cal.wavelengths())


def test_fit_rejects_non_monotonic():
    # A wrong line assignment folds the polynomial back on itself.
    lines = [(0, 200.0), (500, 700.0), (1000, 900.0), (1500, 700.0), (2000, 300.0)]
    with pytest.raises(ValueError, match="monotonic"):
        WavelengthCalibration.fit(lines, 2048, version="bad", degree=2)


def test_fit_needs_enough_lines():
    with pytest.raises(ValueError, match="at least"):
        WavelengthCalibration.fit([(0, 200.0), (1000, 600.0), (2000, 990.0)], 2048, "x", 3)


def test_descending_calibration_is_allowed():
    cal = WavelengthCalibration.linear(1000.0, 200.0, 2048, version="rev")
    assert not cal.ascending


def test_load_checks_kind(tmp_path):
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"kind": "chlorophyll_calibration", "schema_version": 1}))
    with pytest.raises(ValueError, match="kind"):
        WavelengthCalibration.load(path)
