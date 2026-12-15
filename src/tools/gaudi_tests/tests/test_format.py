import json

import pytest

from gaudi_tests.camera import CameraError, CameraSettings, ControlError
from gaudi_tests.commands import fmt
from gaudi_tests.commands.fmt import ModeResult, recommend_format
from gaudi_tests.run import Run, Status


def m(fourcc, w, h, fps, measured, error=""):
    return ModeResult(fourcc, w, h, fps, measured, error)


def test_widest_yuyv_with_enough_fps():
    results = [
        m("YUYV", 1280, 800, 10, 9.9),
        m("YUYV", 1280, 720, 10, 10.0),
        m("YUYV", 640, 480, 30, 30.0),
        m("MJPG", 1280, 800, 30, 30.0),
    ]
    best, status, _ = recommend_format(results, min_fps=10)
    assert (best.width, best.height, status) == (1280, 800, Status.PASS)


def test_too_slow_widest_is_skipped():
    results = [m("YUYV", 1280, 800, 10, 7.7), m("YUYV", 848, 480, 15, 15.0)]
    best, status, _ = recommend_format(results, min_fps=10)
    assert best.width == 848 and status is Status.PASS


def test_no_yuyv_fast_enough_warns_with_fastest():
    results = [m("YUYV", 1280, 800, 10, 5.0), m("YUYV", 640, 480, 30, 8.0)]
    best, status, why = recommend_format(results, min_fps=10)
    assert best.width == 640 and status is Status.WARN and "fastest" in why


def test_mjpg_never_recommended_and_errors_skipped():
    results = [m("MJPG", 1280, 800, 30, 30.0), m("YUYV", 1280, 800, 10, 0, error="busy")]
    best, status, _ = recommend_format(results, min_fps=10)
    assert best is None and status is Status.FAIL


def save_settings(run, rig):
    controls = {n: v for n, v in rig.v4l2.values.items() if rig.v4l2.controls[n].settable}
    controls |= {"auto_exposure": 1, "white_balance_automatic": 0, "gamma": 100}
    CameraSettings(
        str(rig.link), "/dev/video0", "HD Camera", "YUYV", 1280, 800, 10.0, controls
    ).save(run.path("camera_settings.json"))


def args_for(name, tmp_path, *extra):
    from gaudi_tests.cli import build_parser

    return build_parser().parse_args([name, "--results-dir", str(tmp_path), *extra])


def test_format_command_with_fake_camera(rig, tmp_path):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    args = args_for("format", tmp_path, "--frames", "4", "--formats", "YUYV")
    status = fmt.run(args, run)
    assert status is Status.PASS
    rec = run.summary["recommended"]["format"]["value"]
    assert rec == {"fourcc": "YUYV", "width": 1280, "height": 800, "fps": 10.0}
    assert len(run.summary["commands"]["format"]["modes"]) == 8
    assert run.path("format_fps.png").stat().st_size > 1000
    assert run.path("format.csv").read_text().startswith("mode,")
    # Controls were re-applied for every mode with the 10 ms test exposure.
    assert rig.v4l2.values["exposure_time_absolute"] == fmt.FORMAT_EXPOSURE
    assert rig.v4l2.values["gamma"] == 100


def test_format_fails_if_a_control_does_not_stick(rig, tmp_path):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    rig.v4l2.ignore.add("gamma")
    with pytest.raises(ControlError):
        fmt.run(args_for("format", tmp_path, "--frames", "2"), run)


def test_format_needs_camera_settings(rig, tmp_path):
    run = Run(tmp_path / "results")
    with pytest.raises(CameraError, match="run `controls` first"):
        fmt.run(args_for("format", tmp_path), run)
    assert json.loads(run.path("summary.json").read_text())["commands"] == {}


def test_dark_scene_warns(tmp_path, camera_node, monkeypatch):
    import numpy as np

    DARK_YUYV = np.full((800, 1280, 2), 128, np.uint8)  # neutral chroma
    DARK_YUYV[..., 0] = 16  # black in limited-range YUV

    from .conftest import FakeRig

    dark = FakeRig(camera_node, frames_fn=lambda i: DARK_YUYV)
    import gaudi_tests.session as session
    from gaudi_tests import prompts

    dev = dark.device()
    dev.formats = [
        f for f in dev.formats if f.fourcc == "YUYV" and f.width == 1280 and f.height == 800
    ]
    monkeypatch.setattr(session.choose_device, "__defaults__", (lambda: [dev],))
    monkeypatch.setattr(fmt, "Camera", dark.camera)
    monkeypatch.setattr(prompts, "input_fn", lambda _prompt: "y")
    run = Run(tmp_path / "results")
    save_settings(run, dark)
    status = fmt.run(args_for("format", tmp_path, "--frames", "3", "--formats", "YUYV"), run)
    assert status is Status.WARN
    assert "too dark" in run.path("report.md").read_text()
