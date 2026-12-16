# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""GaudiLabsFrameSource against a fake camera: settings, frames, reconnect, replay."""

import time

import numpy as np
import pytest

from planktosense_analysis.spectrum import AcquisitionSettings
from spectrometer.hal import LinkState, SourceError, select_source
from spectrometer.protocol import FrameFlags
from spectrometer.sources.gaudi import (
    CameraBackend,
    GaudiLabsFrameSource,
    ReplayBackend,
    default_camera_settings_file,
    make_backend,
)
from spectrometer.sources.gaudi_band import Band
from spectrometer.sources.gaudi_camera import CameraSettings

from .gaudi_fakes import BLUE, FIXTURE, ROWS, WIDTH, FakeBackend, scene, small_config


def wait_for(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


@pytest.fixture
def source():
    src = GaudiLabsFrameSource(small_config(), FakeBackend(), retry_s=0.02, idle_close_s=0.05)
    yield src
    src.close()


def test_exposure_mapping_and_rejection(source):
    assert source.exposure_for(10_000) == 100  # 100 us units
    assert source.exposure_for(56_800) == 568
    assert source.exposure_limits_us() == (5_000, 1_000_000)
    for bad in (10_050, 100, 2_000_000):
        with pytest.raises(ValueError):
            source.exposure_for(bad)
        with pytest.raises(SourceError):
            source.apply_settings(AcquisitionSettings(bad, 0))
    with pytest.raises(SourceError, match="light_channel must be 0"):
        source.apply_settings(AcquisitionSettings(10_000, 1))


def test_frames_carry_settings_counter_time_and_no_light(source):
    assert source.stats().link is LinkState.IDLE
    source.start_stream()
    sid = source.apply_settings(AcquisitionSettings(20_000, 0))
    backend = source.backend  # opened with the exposure, or set right after opening
    assert backend.opens == [200] or backend.exposures == [200]
    batch = source.read_frames(5, 2.0)
    assert 1 <= len(batch) <= 5 and batch.pixels.dtype == np.uint16
    assert batch.pixels.shape[1] == WIDTH == source.info().n_pixels
    assert set(batch.settings_id) == {sid} and set(batch.integration_time_us) == {20_000}
    assert set(batch.light_channel) == {0} and not batch.flags.any()
    assert np.all(np.diff(batch.frame_counter.astype(np.int64)) == 1)
    assert abs(batch.received_s[-1] - time.time()) < 5
    assert batch.pixels[0][BLUE] == batch.pixels[0].max()
    stats = source.stats()
    assert stats.link is LinkState.CONNECTED and stats.frames_received >= len(batch)
    assert source.info().full_scale == 255 * (ROWS[1] - ROWS[0]) and source.info().connected


def test_exposure_change_flushes_stale_frames_and_gets_a_new_id(source):
    source.start_stream()
    first = source.apply_settings(AcquisitionSettings(10_000, 0))
    second = source.apply_settings(AcquisitionSettings(40_000, 0))
    assert second != first
    assert source.backend.exposures == [400] and source.backend.flushed == [2]
    batch = source.read_frames(50, 2.0)
    assert set(batch.settings_id) == {second} and set(batch.integration_time_us) == {40_000}
    third = source.apply_settings(AcquisitionSettings(40_000, 0))  # same exposure: no flush
    assert third != second and source.backend.flushed == [2]


def test_saturated_frames_are_flagged(source):
    source.backend.image = scene(level=235)
    source.start_stream()
    source.apply_settings(AcquisitionSettings(10_000, 0))
    batch = source.read_frames(3, 2.0)
    assert np.all(batch.flags & FrameFlags.SATURATED)
    latest = source.latest()
    assert latest is not None and latest.line.saturated and latest.line.max_pixel == 235


def test_unplug_and_replug_recovers_without_restart(source):
    source.start_stream()
    source.apply_settings(AcquisitionSettings(30_000, 0))
    source.read_frames(1, 2.0)
    source.backend.unplugged = True
    wait_for(lambda: source.stats().link is LinkState.DISCONNECTED)
    assert "unplugged" in source.stats().last_error or "exist" in source.stats().last_error
    assert not source.info().connected
    with pytest.raises(SourceError, match="camera not ready"):
        source.apply_settings(AcquisitionSettings(30_000, 0), timeout=0.1)
    source.backend.unplugged = False
    wait_for(lambda: source.stats().link is LinkState.CONNECTED)
    stats = source.stats()
    assert stats.reconnects == 1 and stats.last_error == ""
    assert source.backend.opens[-1] == 300  # exposure re-applied on the new open
    sid = source.apply_settings(AcquisitionSettings(30_000, 0))
    assert set(source.read_frames(3, 2.0).settings_id) == {sid}


def test_busy_camera_gives_a_clear_error(source):
    source.backend.busy = True
    source.start_stream()
    with pytest.raises(SourceError, match="another program"):
        source.apply_settings(AcquisitionSettings(10_000, 0), timeout=0.3)
    assert source.stats().link is LinkState.DISCONNECTED
    source.backend.busy = False
    wait_for(lambda: source.stats().link is LinkState.CONNECTED)
    assert source.stats().reconnects == 0  # it was never connected before: not a reconnect


def test_camera_is_released_when_idle(source):
    source.start_stream()
    source.apply_settings(AcquisitionSettings(10_000, 0))
    assert source.backend.is_open
    source.stop_stream()
    wait_for(lambda: not source.backend.is_open)
    wait_for(lambda: source.stats().link is LinkState.IDLE)
    source.start_stream()
    source.apply_settings(AcquisitionSettings(10_000, 0))
    assert source.stats().reconnects == 0 and len(source.backend.opens) == 2


def test_set_band_applies_to_new_frames(source):
    source.start_stream()
    source.apply_settings(AcquisitionSettings(10_000, 0))
    with pytest.raises(ValueError):
        source.set_band(Band((90, 200), (0, 10)))
    source.set_band(Band((0, 4), (30, 290)))
    seen = source.latest().frame_counter if source.latest() else -1
    wait_for(lambda: (source.wait_latest(1.0, seen + 2) or source.latest()).band.rows == (0, 4))
    assert source.info().full_scale == 255 * 4
    assert source.wait_latest(1.0, seen + 3).line.counts[BLUE] == 5 * 4  # dark rows only


def test_queue_overflow_counts_only_while_reading():
    src = GaudiLabsFrameSource(small_config(), FakeBackend(), queue_frames=4, idle_close_s=0.05)
    try:
        src.start_stream()
        src.apply_settings(AcquisitionSettings(10_000, 0))
        time.sleep(0.2)  # reader falls behind right after apply_settings
        assert src.read_frames(100, 1.0).gaps > 0
        time.sleep(2.2)  # nobody reading (live preview only): not a loss
        before = src.stats().queue_overflows
        time.sleep(0.2)
        assert src.stats().queue_overflows == before
    finally:
        src.close()


def test_replay_backend_plays_the_synthetic_recording():
    backend = ReplayBackend(FIXTURE, fps=500)
    assert (backend.width, backend.height) == (320, 96)
    src = GaudiLabsFrameSource(small_config(replay=str(FIXTURE)), backend, idle_close_s=0.05)
    try:
        src.start_stream()
        src.apply_settings(AcquisitionSettings(10_000, 0))
        batch = src.read_frames(4, 2.0)
        assert abs(int(np.argmax(batch.pixels[0])) - BLUE) <= 1
        peak = int(batch.pixels[0].max())
        src.apply_settings(AcquisitionSettings(20_000, 0))  # replay scales with the exposure
        wait_for(lambda: src.latest().integration_time_us == 20_000)
        assert src.latest().line.counts.max() > 1.5 * peak
    finally:
        src.close()
    with pytest.raises(ValueError, match="does not exist"):
        ReplayBackend("/nonexistent/recording.npz")


def test_backend_selection_and_shipped_camera_settings(monkeypatch):
    path = default_camera_settings_file()
    assert path is not None
    settings = CameraSettings.load(path)
    assert (settings.fourcc, settings.width, settings.height) == ("YUYV", 1280, 800)
    assert settings.controls["auto_exposure"] == 1 and "gain" not in settings.controls
    backend = make_backend(small_config(rows=(350, 376), extent=(304, 1046)))
    assert isinstance(backend, CameraBackend) and "by-id" in backend.device
    assert isinstance(make_backend(small_config(replay=str(FIXTURE))), ReplayBackend)

    monkeypatch.setenv("SPECTROMETER_SOURCE", "gaudi")
    monkeypatch.setenv("GAUDI_REPLAY", str(FIXTURE))
    monkeypatch.setenv("GAUDI_ROWS", "40:52")
    monkeypatch.setenv("GAUDI_EXTENT", "30:290")
    monkeypatch.setenv("GAUDI_CHANNELS", "Y")
    monkeypatch.setenv("GAUDI_ORIENTATION", "blue_right")
    monkeypatch.setenv("GAUDI_SETTINGS_FILE", "/nonexistent/stored.toml")
    src = select_source()
    assert isinstance(src, GaudiLabsFrameSource) and isinstance(src.backend, ReplayBackend)
    assert src.band == Band((40, 52), (30, 290), "Y", flip=True)


def test_resolve_device_accepts_v4l_nodes_under_other_names(tmp_path, monkeypatch):
    """In a container Docker creates the camera at its by-id path as a device node, no symlink."""
    import pytest

    from spectrometer.sources import gaudi_camera

    with pytest.raises(gaudi_camera.CameraError, match="bare camera index"):
        gaudi_camera.resolve_device("0")
    plain = tmp_path / "usb-Suyin_HD_Camera-video-index0"
    plain.write_text("")
    with pytest.raises(gaudi_camera.CameraError, match="not a /dev/videoN node"):
        gaudi_camera.resolve_device(plain)  # a regular file is not a camera
    monkeypatch.setattr(gaudi_camera, "_is_v4l_device", lambda path: path == plain)
    assert gaudi_camera.resolve_device(plain) == (plain, plain)
