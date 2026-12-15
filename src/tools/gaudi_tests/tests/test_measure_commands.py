"""``noise``, ``linearity`` and ``channels`` against a synthetic spectrum on the fake camera."""

import pytest

from gaudi_tests.commands import channels, linearity, noise
from gaudi_tests.run import Run, Status

from .conftest import Scene, parse, save_settings


@pytest.fixture
def run_dir(tmp_path, rig):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    run.recommend("GAUDI_ROWS", "50:60", "locate")
    run.recommend("spectrum_extent", "20:300", "locate")
    return run


def args(name, tmp_path, *extra):
    return parse(name, "--results-dir", str(tmp_path), *extra)


def test_noise_recommends_rows_and_average(scene, run_dir, tmp_path):
    status = noise.run(args("noise", tmp_path, "--frames", "128", "--averages", "1,4,16"), run_dir)
    data = run_dir.summary["commands"]["noise"]
    snr = {int(k): v for k, v in data["snr_vs_rows"].items()}
    # The synthetic band is 10 rows (50:60): SNR grows to 10 rows, then only noise is added.
    assert snr[10] > snr[5] > snr[1]
    assert snr[40] < snr[10]
    assert data["n_rows"] == 10
    assert data["n_average"] == 16  # white noise only: averaging keeps paying off
    rec = run_dir.summary["recommended"]
    assert rec["GAUDI_ROWS"]["value"] == "50:60" and rec["GAUDI_ROWS"]["from"] == "noise"
    assert status is Status.PASS
    assert run_dir.path("noise_average.png").exists()


def test_noise_fails_without_light(scene, run_dir, tmp_path):
    scene.covered = True
    assert noise.run(args("noise", tmp_path, "--frames", "16"), run_dir) is Status.FAIL


def test_noise_needs_band_rows(scene, rig, tmp_path):
    from gaudi_tests.session import MissingPrerequisite

    run = Run(tmp_path / "results")
    save_settings(run, rig)
    with pytest.raises(MissingPrerequisite, match="locate"):
        noise.run(args("noise", tmp_path), run)


def test_linearity_linear_camera(scene, rig, run_dir, tmp_path):
    scene.level = 10.0  # peak 10 DN per exposure 100: saturates above ~2500
    status = linearity.run(
        args("linearity", tmp_path, "--frames", "3", "--no-gamma-repeat"), run_dir
    )
    data = run_dir.summary["commands"]["linearity"]
    assert data["exposures"] == [50, 100, 200, 400, 800, 1600, 3200, 6400]
    fits = [f for f in data["fits"]["gamma 100"].values() if f]
    assert fits and all(f["r2"] > 0.999 and abs(f["exponent"] - 1) < 0.05 for f in fits)
    assert data["first_saturation"] == 3200
    work = run_dir.summary["recommended"]["exposure"]["value"]
    assert 1300 < work < 1700  # peak 0.1 DN/unit -> 153 DN at ~1530
    assert run_dir.summary["recommended"]["integration_time_us"]["value"] == work * 100
    assert run_dir.summary["recommended"]["saturation_threshold"]["value"] == 255
    assert status is Status.PASS
    assert rig.v4l2.values["gamma"] == 100


def test_linearity_gamma_repeat_detects_nonlinear_setting(rig, run_dir, tmp_path):
    rig.frames_fn = Scene(rig, level=10.0, gamma_from_control=True)
    linearity.run(args("linearity", tmp_path, "--frames", "3", "--alt-gamma", "220"), run_dir)
    data = run_dir.summary["commands"]["linearity"]
    assert set(data["fits"]) == {"gamma 100", "gamma 220"}
    p_alt = [f["exponent"] for f in data["fits"]["gamma 220"].values() if f]
    assert p_alt and all(abs(p - 1 / 2.2) < 0.08 for p in p_alt)
    assert rig.v4l2.values["gamma"] == 100  # restored
    assert run_dir.path("linearity_gamma.png").exists()


def test_linearity_too_bright_fails(scene, run_dir, tmp_path):
    scene.level = 2000.0  # saturated even at the shortest exposure
    status = linearity.run(
        args("linearity", tmp_path, "--frames", "2", "--no-gamma-repeat"), run_dir
    )
    assert status is Status.FAIL
    assert any("dim the light" in w for w in run_dir.summary["commands"]["linearity"]["warnings"])
    assert "exposure" not in run_dir.summary["recommended"]  # nothing from a failed sweep


def test_channels_prefers_red_channel_at_red_end(rig, run_dir, tmp_path):
    run_dir.summary["recommended"].pop("spectrum_extent")
    scene = Scene(rig, level=60.0, noise=2.0, yuyv=True)
    rig.frames_fn = scene
    save_settings(run_dir, rig, fourcc="YUYV")
    status = channels.run(args("channels", tmp_path, "--frames", "32"), run_dir)
    data = run_dir.summary["commands"]["channels"]
    modes = {m["mode"]: m for m in data["modes"]}
    assert set(modes) == {"R", "G", "B", "gray", "sum", "Y"}
    assert data["red_columns"] > 10
    assert data["recommended"] == "R"
    assert modes["R"]["snr_red"] > modes["sum"]["snr_red"]
    assert modes["gray"]["snr"] == pytest.approx(modes["sum"]["snr"], rel=1e-6)
    assert run_dir.summary["recommended"]["GAUDI_CHANNELS"]["value"] == "R"
    assert status is Status.PASS, data["warnings"]


def test_noise_and_channels_refuse_recommendations_when_too_dim(rig, run_dir, tmp_path):
    rig.frames_fn = Scene(rig, level=0.15, noise=0.6)  # like the phone screen: a few DN
    assert noise.run(args("noise", tmp_path, "--frames", "64"), run_dir) is Status.FAIL
    assert channels.run(args("channels", tmp_path, "--frames", "16"), run_dir) is Status.FAIL
    rec = run_dir.summary["recommended"]
    assert "n_average" not in rec and "GAUDI_CHANNELS" not in rec
    assert "too dim" in run_dir.path("report.md").read_text()


def test_light_reports_levels(scene, run_dir, tmp_path, capsys):
    from gaudi_tests.commands import light

    assert light.run(args("light", tmp_path, "--seconds", "0.01"), run_dir) is Status.INFO
    out = capsys.readouterr().out
    assert "max" in out and "OK" in out  # synthetic peak ~120 DN at 10 ms
    assert light.verdict(255, 0.01).startswith("SATURATED")
    assert light.verdict(10, 0).startswith("too dim")


def test_channels_warns_when_colour_processing_clips_at_zero(rig, run_dir, tmp_path):
    run_dir.summary["recommended"].pop("spectrum_extent")
    # like saturation 64: chroma boosted, weaker channels pushed below black
    rig.frames_fn = Scene(rig, level=60.0, noise=2.0, yuyv=True, chroma_gain=2.0)
    save_settings(run_dir, rig, fourcc="YUYV")
    assert channels.run(args("channels", tmp_path, "--frames", "16"), run_dir) is Status.WARN
    data = run_dir.summary["commands"]["channels"]
    assert min(data["clipped_at_zero"].values()) > 0.3
    assert "--set saturation=0" in run_dir.path("report.md").read_text()


def test_channels_grey_image_recommends_luma(rig, run_dir, tmp_path):
    run_dir.summary["recommended"].pop("spectrum_extent")
    # saturation 0: no chroma at all, R = G = B
    rig.frames_fn = Scene(rig, level=60.0, noise=2.0, yuyv=True, chroma_gain=0.0)
    save_settings(run_dir, rig, fourcc="YUYV")
    status = channels.run(args("channels", tmp_path, "--frames", "16"), run_dir)
    data = run_dir.summary["commands"]["channels"]
    assert data["grey"] and data["recommended"] == "Y"
    assert run_dir.summary["recommended"]["GAUDI_CHANNELS"]["value"] == "Y"
    assert status is Status.PASS, data["warnings"]
