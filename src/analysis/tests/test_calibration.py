# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import json

import numpy as np
import pytest

from planktosense_analysis.chlorophyll import ChlorophyllCalibration
from planktosense_analysis.cli import fit_chlorophyll_calibration, fit_wavelength_calibration
from planktosense_analysis.wavelength import WavelengthCalibration


def test_fit_and_round_trip(tmp_path):
    known = [0, 1, 2, 5, 10, 20]
    measured = [4.0 + 12.0 * k for k in known]
    cal = ChlorophyllCalibration.fit(known, measured, "fluorescence", "RFU", "v1")
    assert cal.slope == pytest.approx(1 / 12)
    assert cal.apply(4.0 + 12.0 * 7.5) == pytest.approx(7.5)
    assert cal.r2 == pytest.approx(1.0)
    assert cal.blank == pytest.approx(4.0)
    assert cal.valid_range == (4.0, 244.0)
    path = tmp_path / "cal.json"
    cal.save(path)
    assert ChlorophyllCalibration.load(path) == cal


@pytest.mark.parametrize(
    ("known", "measured", "match"),
    [
        ([0, 1], [1, 2], "at least 3"),
        ([0, 1, 2], [5, 5, 5], "all equal"),
        ([0, -1, 2], [1, 2, 3], ">= 0"),
        ([0, 1, 2], [3, 2, 1], "slope"),
    ],
)
def test_fit_rejects_bad_input(known, measured, match):
    with pytest.raises(ValueError, match=match):
        ChlorophyllCalibration.fit(known, measured, "fluorescence", "RFU", "x")


def test_chlorophyll_cli(tmp_path, capsys):
    rng = np.random.default_rng(0)
    csv = tmp_path / "series.csv"
    rows = ["# dilution series", "known_ug_per_l,measured"]
    for k in [0, 0.5, 1, 2, 5, 10]:
        rows.append(f"{k},{3 + 40 * k + rng.normal(0, 0.5):.3f}")
    csv.write_text("\n".join(rows) + "\n")
    out = tmp_path / "cal.json"
    rc = fit_chlorophyll_calibration.main(
        [str(csv), "--method", "fluorescence", "--version", "v1", "-o", str(out)]
    )
    assert rc == 0
    data = json.loads(out.read_text())
    assert data["input_unit"] == "RFU" and data["n_points"] == 6
    assert data["slope"] == pytest.approx(1 / 40, rel=0.01)
    assert "r2=" in capsys.readouterr().out


def test_chlorophyll_cli_bad_csv(tmp_path):
    csv = tmp_path / "bad.csv"
    csv.write_text("conc,signal\n1,2\n")
    with pytest.raises(SystemExit):
        fit_chlorophyll_calibration.main(
            [str(csv), "--method", "fluorescence", "--version", "v", "-o", str(tmp_path / "o")]
        )


def test_wavelength_cli(tmp_path):
    csv = tmp_path / "lines.csv"
    lines = [(100, 239.1), (400, 356.4), (800, 512.5), (1200, 668.8), (1600, 824.9), (2000, 981.0)]
    csv.write_text("pixel,nm\n" + "\n".join(f"{p},{n}" for p, n in lines) + "\n")
    out = tmp_path / "wl.json"
    rc = fit_wavelength_calibration.main(
        [str(csv), "--version", "wl1", "--degree", "2", "-o", str(out)]
    )
    assert rc == 0
    cal = WavelengthCalibration.load(out)
    assert cal.version == "wl1" and len(cal.coefficients) == 3


def test_wavelength_cli_rejects_non_monotonic(tmp_path):
    csv = tmp_path / "lines.csv"
    csv.write_text("pixel,nm\n0,200\n500,700\n1000,900\n1500,700\n2000,300\n")
    rc = fit_wavelength_calibration.main(
        [str(csv), "--version", "x", "--degree", "2", "-o", str(tmp_path / "o.json")]
    )
    assert rc == 1
