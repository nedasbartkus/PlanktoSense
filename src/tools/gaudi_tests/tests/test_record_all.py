"""``record`` on the fake camera; ``all`` orchestration with stand-in commands."""

import json

import numpy as np
import pytest

from gaudi_tests import cli
from gaudi_tests.analysis.peaks import load_spectrum
from gaudi_tests.camera import CameraError
from gaudi_tests.commands import peaks, record
from gaudi_tests.run import Run, Status

from .conftest import parse, save_settings


@pytest.fixture
def run_dir(tmp_path, rig):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    run.recommend("GAUDI_ROWS", "50:60", "locate")
    run.recommend("spectrum_extent", "20:300", "locate")
    return run


def test_record_saves_frames_spectra_and_settings(scene, run_dir, tmp_path):
    status = record.run(
        parse("record", "--results-dir", str(tmp_path), "--frames", "6", "--label", "blank"),
        run_dir,
    )
    assert status is Status.INFO
    with np.load(run_dir.path("recording.npz")) as d:
        assert d["frames"].shape == (6, 120, 320, 3) and d["frames"].dtype == np.uint8
        assert d["spectra"].shape == (6, 320)
        assert np.allclose(d["spectrum"], d["spectra"].mean(axis=0))
        assert d["rows"].tolist() == [50, 60] and str(d["label"]) == "blank"
        settings = json.loads(str(d["settings"]))
        assert settings["controls"]["exposure_time_absolute"] == 100
        assert json.loads(str(d["recommended"]))["GAUDI_ROWS"] == "50:60"
    cols, values = load_spectrum(run_dir.path("recording.npz"))
    assert cols.size == 320 and values.argmax() in range(70, 250)
    # a recording is valid input for peaks
    assert (
        peaks.run(
            parse(
                "peaks",
                "--results-dir",
                str(tmp_path),
                "--input",
                str(run_dir.path("recording.npz")),
            ),
            run_dir,
        )
        is Status.INFO
    )


def test_record_without_band_rows_warns(scene, rig, tmp_path):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    status = record.run(parse("record", "--results-dir", str(tmp_path), "--frames", "2"), run)
    assert status is Status.WARN
    with np.load(run.path("recording.npz")) as d:
        assert d["rows"].tolist() == [0, 120]


@pytest.fixture
def fake_commands(monkeypatch):
    calls = []
    outcome = {"locate": Status.WARN, "dark": CameraError("camera unplugged")}

    real = cli.load_command

    def loader(name):
        if name == "all":
            return real(name)

        def run(args, run):
            calls.append((name, args))
            result = outcome.get(name, Status.PASS)
            if isinstance(result, Exception):
                raise result
            if result is KeyboardInterrupt:
                raise KeyboardInterrupt
            run.section(name, name, result, "ok")
            return result

        return run

    monkeypatch.setattr(cli, "load_command", loader)
    return calls, outcome


def test_all_runs_in_order_and_continues_after_a_fail(fake_commands, tmp_path):
    calls, _ = fake_commands
    code = cli.main(
        [
            "all",
            "--results-dir",
            str(tmp_path),
            "--countdown",
            "0",
            "--skip",
            "format",
            "--drift-duration",
            "0.5",
            "--set",
            "saturation=10",
        ]
    )
    names = [n for n, _ in calls]
    assert names == [c for c in cli.ALL_SEQUENCE if c != "format"]
    args = dict(calls)
    assert args["drift"].duration == 0.5 and args["drift"].interval == 10.0
    assert args["controls"].set == [("saturation", 10)]
    assert args["noise"].frames == 512  # each command keeps its own defaults
    assert all(a.results_dir == tmp_path and a.countdown == 0 for a in args.values())
    run_dir = next(tmp_path.iterdir())
    summary = json.loads((run_dir / "summary.json").read_text())
    data = summary["commands"]["all"]
    status = {r["command"]: r["status"] for r in data["results"]}
    assert status["dark"] == "FAIL" and status["locate"] == "WARN" and status["noise"] == "PASS"
    assert data["skipped"] == ["format"]
    assert "camera unplugged" in (run_dir / "report.md").read_text()
    assert code == 1  # overall FAIL


def test_all_stops_on_ctrl_c(fake_commands, tmp_path):
    calls, outcome = fake_commands
    outcome.clear()
    outcome["dark"] = KeyboardInterrupt
    cli.main(["all", "--results-dir", str(tmp_path), "--countdown", "0"])
    assert [n for n, _ in calls][-1] == "dark"
    run_dir = next(tmp_path.iterdir())
    results = json.loads((run_dir / "summary.json").read_text())["commands"]["all"]["results"]
    assert results[-1] == {
        "command": "dark",
        "status": "FAIL",
        "note": "stopped (Ctrl-C / aborted)",
    }
    assert "not run" in (run_dir / "report.md").read_text()


def test_all_rejects_unknown_skip(fake_commands, tmp_path):
    with pytest.raises(SystemExit):
        cli.main(["all", "--results-dir", str(tmp_path), "--skip", "nope"])
