"""``peaks`` and ``wavelength`` on the synthetic spectrum (B, G, R peaks at columns 80, 160,
240 of a 320-px frame) and from a saved spectrum."""

import json

import pytest
from planktosense_analysis.wavelength import WavelengthCalibration

from gaudi_tests import prompts
from gaudi_tests.commands import peaks, wavelength
from gaudi_tests.run import Run, Status

from .conftest import parse, save_settings


@pytest.fixture
def run_dir(tmp_path, rig):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    run.recommend("GAUDI_ROWS", "50:60", "locate")
    run.recommend("spectrum_extent", "20:300", "locate")
    run.recommend("orientation", "blue left", "locate")
    return run


def args(name, tmp_path, *extra):
    return parse(name, "--results-dir", str(tmp_path), "--frames", "8", *extra)


def test_peaks_live_finds_the_three_channel_peaks(scene, run_dir, tmp_path):
    status = peaks.run(args("peaks", tmp_path, "--prominence", "0.1"), run_dir)
    data = run_dir.summary["commands"]["peaks"]
    found = [f for f in data["features"] if f["kind"] == "peak"]
    assert [round(f["column"] / 10) * 10 for f in found] == [80, 160, 240]
    assert status is Status.INFO
    for name in ("spectrum.csv", "peaks.csv", "peaks.png"):
        assert run_dir.path(name).exists()
    assert "Reference lines" in run_dir.path("report.md").read_text()


def test_wavelength_from_points_on_a_saved_spectrum(scene, run_dir, tmp_path):
    peaks.run(args("peaks", tmp_path), run_dir)
    saved = run_dir.path("spectrum.csv")
    status = wavelength.run(
        args("wavelength", tmp_path, "--input", str(saved), "--points", "80:450,160:550,240:650"),
        run_dir,
    )
    data = run_dir.summary["commands"]["wavelength"]
    assert data["degree"] == 1 and data["rms_residual_nm"] == pytest.approx(0, abs=1e-6)
    assert data["dispersion_nm_per_px"] == pytest.approx(1.25)
    assert data["n_pixels"] == 320
    cal = WavelengthCalibration.load(run_dir.path("wavelength_calibration.json"))
    assert cal.n_pixels == 320 and cal.ascending
    assert "PROVISIONAL" in cal.notes
    rec = run_dir.summary["recommended"]["wavelength_calibration"]
    assert rec["value"].endswith("wavelength_calibration.json")
    assert status is Status.WARN  # 3 points; red end extrapolated beyond 650 nm
    assert any("extrapolated" in w for w in data["warnings"])
    assert run_dir.path("wavelength_points.csv").exists()


def test_wavelength_interactive_with_feature_numbers(scene, run_dir, tmp_path, monkeypatch):
    # confirm camera, Enter at the prompt, then points (features: #1 peak, #2 dip, #3 peak,
    # #4 dip, #5 peak); a bad line and an undo are handled
    answers = iter(
        ["y", "", "#1 450", "nonsense", "#3 Hg546", "u", "#3 550", "#5 650", "300 750", ""]
    )
    monkeypatch.setattr(prompts, "input_fn", lambda _p: next(answers))
    status = wavelength.run(args("wavelength", tmp_path, "--prominence", "0.1"), run_dir)
    data = run_dir.summary["commands"]["wavelength"]
    assert [p["nm"] for p in data["points"]] == [450, 550, 650, 750]
    assert data["degree"] == 2
    assert status in (Status.PASS, Status.WARN)
    assert json.loads(run_dir.path("wavelength_calibration.json").read_text())["n_pixels"] == 320


def test_wavelength_reversed_assignment_warns(scene, run_dir, tmp_path):
    wavelength.run(args("wavelength", tmp_path, "--points", "80:650,160:550,240:450"), run_dir)
    warnings = run_dir.summary["commands"]["wavelength"]["warnings"]
    assert any("reversed" in w for w in warnings)


def test_wavelength_needs_two_points(scene, run_dir, tmp_path):
    status = wavelength.run(args("wavelength", tmp_path, "--points", "80:450"), run_dir)
    assert status is Status.FAIL
    assert not run_dir.path("wavelength_calibration.json").exists()
    assert "wavelength_calibration" not in run_dir.summary["recommended"]


def test_peaks_all_columns_searches_outside_the_main_spectrum(scene, run_dir, tmp_path):
    run_dir.recommend("spectrum_extent", "120:200", "locate")  # only the G peak inside
    peaks.run(args("peaks", tmp_path, "--prominence", "0.1"), run_dir)
    inside = [f for f in run_dir.summary["commands"]["peaks"]["features"] if f["kind"] == "peak"]
    assert [round(f["column"] / 10) * 10 for f in inside] == [160]
    peaks.run(args("peaks", tmp_path, "--prominence", "0.1", "--all-columns"), run_dir)
    every = [f for f in run_dir.summary["commands"]["peaks"]["features"] if f["kind"] == "peak"]
    assert [round(f["column"] / 10) * 10 for f in every] == [80, 160, 240]
