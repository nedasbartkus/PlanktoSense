"""``locate`` and ``dark`` against a synthetic spectrum on the fake camera."""

import pytest

from gaudi_tests.commands import dark, locate
from gaudi_tests.run import Run, Status

from .conftest import parse, save_settings


@pytest.fixture
def run_dir(tmp_path, rig):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    return run


def args(name, tmp_path, *extra):
    return parse(name, "--results-dir", str(tmp_path), *extra)


def test_locate_finds_band_and_orientation(scene, rig, run_dir, tmp_path):
    status = locate.run(args("locate", tmp_path, "--frames", "4"), run_dir)
    assert status is Status.PASS
    rec = run_dir.summary["recommended"]
    assert rec["GAUDI_ROWS"]["value"] == "50:60"
    assert rec["orientation"]["value"] == "blue left"
    a, b = (int(x) for x in rec["spectrum_extent"]["value"].split(":"))
    assert 20 < a < 60 and 260 < b < 300  # Gaussians at 25 %, 75 % of 320 px, 10 % level
    for f in (
        "locate_frame.png",
        "locate_frame_annotated.png",
        "locate_rows.png",
        "locate_cols.png",
        "locate_rows.csv",
        "locate_cols.csv",
    ):
        assert run_dir.path(f).exists(), f


def test_locate_blue_right(scene, rig, run_dir, tmp_path):
    from .conftest import Scene

    rig.frames_fn = Scene(rig, blue_left=False)
    locate.run(args("locate", tmp_path, "--frames", "4"), run_dir)
    assert run_dir.summary["recommended"]["orientation"]["value"] == "blue right"


def test_locate_lowers_exposure_until_unsaturated(scene, rig, run_dir, tmp_path):
    scene.level = 600.0  # saturates at exposure 100
    status = locate.run(args("locate", tmp_path, "--frames", "3"), run_dir)
    data = run_dir.summary["commands"]["locate"]
    assert data["exposure"] == 50 or data["exposure"] < 100
    assert data["saturated_fraction"] == 0 or status is Status.WARN
    assert any("saturated" in line for line in data["exposure_search"])


def test_locate_raises_exposure_when_dim(scene, rig, run_dir, tmp_path):
    scene.level = 20.0
    locate.run(args("locate", tmp_path, "--frames", "3"), run_dir)
    assert run_dir.summary["commands"]["locate"]["exposure"] > 100


def test_locate_without_light_fails(scene, rig, run_dir, tmp_path):
    scene.covered = True
    assert locate.run(args("locate", tmp_path, "--frames", "3"), run_dir) is Status.FAIL
    assert "No spectrum band found" in run_dir.path("report.md").read_text()


def test_dark_recommends_brightness_that_lifts_zeros(scene, rig, run_dir, tmp_path):
    scene.covered = True
    run_dir.recommend("GAUDI_ROWS", "50:60", "locate")
    status = dark.run(args("dark", tmp_path, "--frames", "16"), run_dir)
    data = run_dir.summary["commands"]["dark"]
    # brightness 0 -> offset 1 DN with 1 DN noise: many zeros; the sweep finds a lift.
    assert data["stats"]["zero_fraction"] > 0.05
    chosen = run_dir.summary["recommended"]["brightness"]["value"]
    assert 0 < chosen <= 32
    sweep = {s["brightness"]: s for s in data["sweep"]}
    assert sweep[chosen]["zero_fraction"] <= dark.MAX_ZERO_FRACTION
    assert status is Status.PASS
    assert rig.v4l2.values["brightness"] == 0  # locked value restored after the sweep
    assert run_dir.path("dark_sweep_zeros.png").exists()


def test_dark_light_leak_and_missing_rows_warn(scene, rig, run_dir, tmp_path):
    scene.covered = False  # "forgot" to cover the fiber
    status = dark.run(args("dark", tmp_path, "--frames", "8", "--no-sweep"), run_dir)
    warnings = run_dir.summary["commands"]["dark"]["warnings"]
    assert status is Status.WARN
    assert any("band rows unknown" in w for w in warnings)


def test_dark_notes_constant_dark_frames(scene, rig, run_dir, tmp_path):
    scene.covered, scene.noise = True, 0.0
    rig.v4l2.values["brightness"] = 16  # offset 5 DN, no noise: perfectly flat
    run_dir.recommend("GAUDI_ROWS", "50:60", "locate")
    dark.run(args("dark", tmp_path, "--frames", "4", "--no-sweep"), run_dir)
    assert "dark frames are constant" in run_dir.path("report.md").read_text()
