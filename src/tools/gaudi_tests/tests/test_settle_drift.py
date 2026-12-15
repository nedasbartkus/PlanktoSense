"""``settle`` and ``drift`` against the synthetic spectrum on the fake camera."""

from collections import deque

import pytest

from gaudi_tests import prompts
from gaudi_tests.commands import drift, settle
from gaudi_tests.run import Run, Status

from .conftest import parse, save_settings


@pytest.fixture
def run_dir(tmp_path, rig):
    run = Run(tmp_path / "results")
    save_settings(run, rig)
    run.recommend("GAUDI_ROWS", "50:60", "locate")
    run.recommend("spectrum_extent", "20:300", "locate")
    return run


def args(name, tmp_path, *extra):
    return parse(name, "--results-dir", str(tmp_path), *extra)


class Lagged:
    """Deliver each frame ``lag`` reads late (frames still queued in the driver)."""

    def __init__(self, frames_fn, lag):
        self.frames_fn, self.queue = frames_fn, deque()
        self.lag = lag

    def __call__(self, i):
        self.queue.append(self.frames_fn(i))
        while len(self.queue) <= self.lag:
            self.queue.appendleft(self.queue[0])
        return self.queue.popleft()


@pytest.fixture
def hand(scene, monkeypatch):
    """Follow the timed prompts: COVER / UNCOVER toggle the synthetic light."""

    def instruct(msg):
        if msg.startswith("COVER"):
            scene.covered = True
        elif msg.startswith("UNCOVER"):
            scene.covered = False

    monkeypatch.setattr(prompts, "instruct", instruct)
    return scene


def test_settle_measures_latency_of_exposure_changes(hand, rig, run_dir, tmp_path):
    rig.frames_fn = Lagged(hand, 2)
    status = settle.run(args("settle", tmp_path, "--phase-seconds", "0.5"), run_dir)
    data = run_dir.summary["commands"]["settle"]
    assert [e["exposure"] for e in data["exposure_changes"]] == [50, 100]
    assert all(e["latency"] == 2 and e["total"] == 2 for e in data["exposure_changes"])
    assert [s["direction"] for s in data["light_steps"]] == ["down", "up"] * 3
    rec = run_dir.summary["recommended"]
    assert rec["settle_frames"]["value"] == 2 and rec["flush_frames"]["value"] == 2
    assert status is Status.PASS
    assert run_dir.path("settle_signal.png").exists()


def test_settle_warns_when_prompts_not_followed(scene, rig, run_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(prompts, "instruct", lambda msg: None)  # nobody covers the fiber
    status = settle.run(args("settle", tmp_path, "--phase-seconds", "0.5"), run_dir)
    assert status is Status.WARN
    assert "found 0 light steps" in run_dir.path("report.md").read_text()


def test_settle_fails_without_signal(hand, rig, run_dir, tmp_path, monkeypatch):
    hand.level = 0.0
    status = settle.run(args("settle", tmp_path, "--phase-seconds", "0.5"), run_dir)
    assert status is Status.FAIL
    assert "settle_frames" not in run_dir.summary["recommended"]


@pytest.fixture
def fiber(scene, monkeypatch):
    """Cover the fiber when asked to (dark frames), uncover on release."""
    real_wait = prompts.wait_enter

    def wait_enter(msg):
        if msg.startswith("Cover the fiber"):
            scene.covered = True
        real_wait(msg)

    def release(msg):
        scene.covered = False

    monkeypatch.setattr(prompts, "wait_enter", wait_enter)
    monkeypatch.setattr(prompts, "release", release)
    monkeypatch.setattr(drift, "sleep_fn", lambda s: None)
    return scene


def test_drift_stable_scene_passes(fiber, run_dir, tmp_path):
    status = drift.run(
        args("drift", tmp_path, "--duration", "0.05", "--interval", "1", "--frames", "4"),
        run_dir,
    )
    data = run_dir.summary["commands"]["drift"]
    assert data["integral"]["points"] == 4
    assert data["integral"]["range_pct"] < 1
    assert abs(data["dark_change_dn"]) < 0.5
    assert data["centroid_range_px"] < 0.5
    assert status is Status.PASS
    for name in ("drift.csv", "drift_integral.png", "drift_dark.png", "drift_centroid.png"):
        assert run_dir.path(name).exists()
    assert "phone light may drift" in run_dir.path("report.md").read_text()


def test_drift_detects_dimming_light(fiber, run_dir, tmp_path, monkeypatch):
    def dim(_s):
        fiber.level *= 0.95

    monkeypatch.setattr(drift, "sleep_fn", dim)
    status = drift.run(
        args("drift", tmp_path, "--duration", "0.05", "--interval", "1", "--frames", "4"),
        run_dir,
    )
    data = run_dir.summary["commands"]["drift"]
    assert data["integral"]["change_pct"] == pytest.approx(-14.3, abs=1)
    assert status is Status.WARN


def test_drift_fails_without_light(fiber, run_dir, tmp_path, monkeypatch):
    fiber.level = 0.0
    status = drift.run(
        args("drift", tmp_path, "--duration", "0.05", "--interval", "1", "--frames", "2"),
        run_dir,
    )
    assert status is Status.FAIL
    assert "too dim" in run_dir.path("report.md").read_text()


def test_flush_count_never_below_default(run_dir):
    from gaudi_tests.session import DEFAULT_FLUSH, flush_count

    assert flush_count(run_dir) == DEFAULT_FLUSH
    run_dir.recommend("flush_frames", 0, "settle")  # e.g. a bad earlier measurement
    assert flush_count(run_dir) == DEFAULT_FLUSH
    run_dir.recommend("flush_frames", 9, "settle")
    assert flush_count(run_dir) == 9
