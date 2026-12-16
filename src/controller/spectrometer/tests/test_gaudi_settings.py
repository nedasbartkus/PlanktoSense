# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Stored settings, wavelength calibration files and CSV export of the Gaudi Labs source."""

import datetime as dt
import tomllib

import numpy as np
import pytest

from planktosense_analysis.wavelength import WavelengthCalibration
from spectrometer import gaudi_settings as gs
from spectrometer.config import GaudiConfig, load_config

NOW = dt.datetime(2026, 12, 15, 17, 1, 36, tzinfo=dt.UTC)
TORCH = [[356.6, 450.0], [1018.5, 900.0]]  # white LED blue peak and its 2nd order
LAMP = [[336.0, 435.8], [498.0, 546.1], [594.0, 611.6], [660.0, 656.3], [760.0, 724.0]]


def test_store_load_and_reset_settings(tmp_path):
    path = tmp_path / "config" / "spectrometer.gaudi.toml"
    changed = GaudiConfig(
        rows=(352, 372),
        extent=(316, 700),
        channel="gray",
        orientation="blue_right",
        integration_time_us=56_800,
        n_average=32,
        live_filter=0.5,
    )
    gs.store_settings(path, changed)
    data = tomllib.loads(path.read_text())
    assert set(data) == {"gaudi"} and set(data["gaudi"]) == set(gs.STORED_KEYS)
    assert not list(path.parent.glob("*.tmp"))  # written atomically

    env = {"SPECTROMETER_SOURCE": "gaudi", "GAUDI_SETTINGS_FILE": str(path)}
    loaded = load_config(env=env).gaudi
    for key in gs.STORED_KEYS:
        assert getattr(loaded, key) == getattr(changed, key), key
    assert loaded.settings_file == str(path)
    # the environment still wins, and other sources never read the file
    assert load_config(env={**env, "GAUDI_ROWS": "10:20"}).gaudi.rows == (10, 20)
    assert load_config(env={**env, "SPECTROMETER_SOURCE": "simulator"}).gaudi.rows == (350, 376)
    assert load_config(env=env, stored=False).gaudi.rows == (350, 376)

    assert gs.reset_settings(path) and not gs.reset_settings(path)
    assert load_config(env=env).gaudi == GaudiConfig(settings_file=str(path))


def test_data_path_sets_the_config_locations():
    cfg = load_config(env={"PLANKTOSENSE_DATA_PATH": "/mnt/nvme"}).gaudi
    assert cfg.settings_file == "/mnt/nvme/config/spectrometer.gaudi.toml"
    assert cfg.calibration_dir == "/mnt/nvme/config/calibration"


def test_two_point_calibration_warns_and_round_trips(tmp_path):
    cal, degree = gs.fit_calibration(TORCH, 1280, source="white LED", now=NOW)
    assert degree == 1 and cal.version == "gaudi-2pt-20261215T170136Z"
    assert cal.rms_residual_nm is None and len(cal.lines) == 2
    wl = cal.wavelengths()
    assert wl[357] == pytest.approx(450.0, abs=0.5) and cal.coefficients[1] == pytest.approx(
        0.6799, abs=1e-3
    )
    warnings = gs.calibration_warnings(cal, (304, 1046))
    assert warnings == [gs.TWO_POINT_WARNING]
    assert "670-700 nm is outside the spectrum extent" in gs.calibration_warnings(cal, (316, 600))

    path = gs.save_calibration(tmp_path, cal, "blue_left", warnings, degree)
    assert path.name == "wavelength_gaudi-2pt-20261215T170136Z.json"
    loaded, extra = gs.load_calibration(path)
    assert loaded == cal and extra["orientation"] == "blue_left"
    assert extra["warnings"] == [gs.TWO_POINT_WARNING]
    assert WavelengthCalibration.load(path) == cal  # an ordinary planktosense calibration file
    with pytest.raises(ValueError, match="exists already"):
        gs.save_calibration(tmp_path, cal, "blue_left", warnings, degree)


def test_n_point_calibration_and_newest_file_wins(tmp_path):
    cal, degree = gs.fit_calibration(LAMP, 1280, now=NOW + dt.timedelta(hours=1))
    assert degree == 3 and cal.rms_residual_nm is not None and cal.rms_residual_nm < 2.0
    assert gs.calibration_warnings(cal, (304, 1046)) == []
    assert len(gs.residuals_nm(cal)) == 5
    assert gs.pixel_of(cal, 546.1) == pytest.approx(498.0, abs=1.0)
    three, degree3 = gs.fit_calibration(LAMP[:3], 1280, now=NOW)
    assert degree3 == 1 and any("3 points" in w for w in gs.calibration_warnings(three, (0, 1280)))

    old, _ = gs.fit_calibration(TORCH, 1280, now=NOW)
    gs.save_calibration(tmp_path, old, "blue_left", [], 1)
    newest = gs.save_calibration(tmp_path, cal, "blue_left", [], degree)
    assert gs.latest_calibration(tmp_path) == newest
    assert gs.latest_calibration(tmp_path / "missing") is None


def test_calibration_rejects_bad_points():
    for points, match in (
        ([[100, 450]], "at least 2"),
        ([[100, 450], [100, 900]], "duplicate"),
        ([[100, 450], [5000, 900]], "outside"),
        ([[100, 450], [200, -1]], "positive"),
        ([[100, 450], [200, 450]], "same wavelength"),
        ([[100, 450], ["x", 5]], "pairs"),
    ):
        with pytest.raises(ValueError, match=match):
            gs.fit_calibration(points, 1280)
    reversed_cal, _ = gs.fit_calibration([[100, 900], [900, 450]], 1280)
    assert any("orientation" in w for w in gs.calibration_warnings(reversed_cal, (0, 1280)))


def test_pixel_identity_means_uncalibrated():
    cal = gs.pixel_identity(320)
    assert not gs.is_calibrated(cal) and not gs.is_calibrated(None)
    assert np.array_equal(cal.wavelengths(), np.arange(320))


def test_spectrum_csv_columns():
    text = gs.spectrum_csv(
        np.arange(10, 13),
        np.array([450.0, 450.68, 451.36]),
        np.array([120.0, 130.5, 140.25]),
        np.array([60.0, 70.5, 80.25]),
        np.array([6.0, 7.05, 8.025]),
        ["a comment"],
    )
    lines = text.splitlines()
    assert lines[0] == "# a comment"
    assert lines[1] == "pixel,wavelength_nm,raw_counts,dark_subtracted_counts,counts_per_ms"
    assert lines[2] == "10,450,120,60,6" and lines[4] == "12,451.36,140.25,80.25,8.025"
    bare = gs.spectrum_csv(np.arange(2), None, np.array([1.0, 2.0]), None, None).splitlines()
    assert bare[1] == "0,,1,," and len(bare) == 3
