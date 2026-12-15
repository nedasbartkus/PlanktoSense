import json

from gaudi_tests.camera import CameraSettings, parse_controls
from gaudi_tests.cli import build_parser
from gaudi_tests.commands import controls
from gaudi_tests.commands.controls import evaluate
from gaudi_tests.run import Run, Status
from gaudi_tests.session import open_camera

from .conftest import fixture_text

AVAILABLE = parse_controls(fixture_text("video0_controls.txt"))


def test_evaluate_rows():
    targets = {
        "gamma": (100, "lowest gamma"),
        "sharpness": (0, "no sharpening"),
        "hue": (0, "default"),
    }
    immediate = {"gamma": (100, ""), "sharpness": (93, "reads back 93"), "hue": (0, "")}
    after = {"gamma": 100, "sharpness": 93, "hue": 5}
    rows = {r.name: r for r in evaluate(AVAILABLE, targets, {}, immediate, after, {"gain": "warn"})}
    assert rows["gamma"].status is Status.PASS
    assert rows["sharpness"].status is Status.FAIL and rows["sharpness"].settable == "NO"
    assert rows["hue"].status is Status.FAIL and rows["hue"].sticks == "NO"
    assert rows["hue"].note == "changed while streaming"
    assert rows["gain"].status is Status.WARN and rows["gain"].settable == "absent"
    assert rows["zoom_absolute"].status is Status.INFO  # not in targets -> not managed


def args_for(tmp_path, *extra):
    return build_parser().parse_args(
        ["controls", "--results-dir", str(tmp_path), "--stick-seconds", "0.05", *extra]
    )


def test_controls_command_locks_and_saves(rig, tmp_path):
    run = Run(tmp_path / "results")
    status = controls.run(args_for(tmp_path, "--exposure", "200"), run)
    assert status is Status.WARN  # this camera has no gain control
    assert run.summary["commands"]["controls"]["absent"] == ["gain"]
    s = CameraSettings.load(run.path("camera_settings.json"))
    assert s.controls["auto_exposure"] == 1
    assert s.controls["exposure_time_absolute"] == 200
    assert s.controls["white_balance_automatic"] == 0
    assert s.controls["gamma"] == 100
    assert s.controls["zoom_absolute"] == 0
    assert (s.fourcc, s.width, s.height) == ("YUYV", 1280, 800)
    assert s.integration_time_us == 20000
    assert run.summary["recommended"]["camera_settings"]["value"] == "camera_settings.json"
    report = run.path("report.md").read_text()
    assert "Camera controls: WARN" in report


def test_controls_command_fails_when_a_control_does_not_stick(rig, tmp_path):
    rig.v4l2.ignore.add("sharpness")
    run = Run(tmp_path / "results")
    assert controls.run(args_for(tmp_path), run) is Status.FAIL
    assert not run.path("camera_settings.json").exists()
    rejected = json.loads(run.path("camera_settings_rejected.json").read_text())
    assert rejected["controls"]["sharpness"] == 93
    assert run.summary["commands"]["controls"]["failed"] == ["sharpness"]


def test_controls_command_fails_when_a_control_errors(rig, tmp_path):
    rig.v4l2.fail.add("white_balance_automatic")
    run = Run(tmp_path / "results")
    assert controls.run(args_for(tmp_path), run) is Status.FAIL
    row = run.summary["commands"]["controls"]["controls"]["white_balance_automatic"]
    assert row["status"] == "FAIL"


def test_open_camera_reapplies_settings_and_recommendations(rig, tmp_path):
    first = Run(tmp_path / "results")
    controls.run(args_for(tmp_path), first)
    first.recommend("brightness", 8, "dark")
    first.recommend("exposure", 300, "linearity")
    rig.v4l2.values.update({"gamma": 400, "auto_exposure": 3})  # camera was reset meanwhile

    run = Run(tmp_path / "results")
    args = build_parser().parse_args(["noise", "--results-dir", str(tmp_path)])
    with open_camera(args, run) as cam:
        assert cam.is_open
    v = rig.v4l2.values
    assert (v["gamma"], v["auto_exposure"], v["brightness"]) == (100, 1, 8)
    assert v["exposure_time_absolute"] == 300

    args = build_parser().parse_args(["noise", "--results-dir", str(tmp_path), "--exposure", "150"])
    run2 = Run(tmp_path / "results")
    open_camera(args, run2).close()
    assert rig.v4l2.values["exposure_time_absolute"] == 150
