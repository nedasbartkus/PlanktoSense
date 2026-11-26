# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import time
from typing import Any

import numpy as np
import pytest

from planktosense_analysis.spectrum import AcquisitionSettings
from spectrometer.hal import FrameBatch, LinkState, select_source
from spectrometer.protocol import FrameFlags
from spectrometer.simulator import SimulatorConfig, SpectrumSimulator, scenario_config
from spectrometer.sources.gaudi import GaudiLabsFrameSource
from spectrometer.sources.redpitaya import RedPitayaFrameSource
from spectrometer.sources.simulated import SimulatedFrameSource


def source(**kw: Any) -> SimulatedFrameSource:
    return SimulatedFrameSource(SpectrumSimulator(SimulatorConfig(seed=1, **kw)), realtime=False)


def test_simulated_settings_and_flags():
    src = source()
    assert src.info().n_pixels == 2048 and src.stats().link is LinkState.LOCAL
    assert len(src.read_frames(10, 0.01)) == 0  # not streaming
    sid = src.apply_settings(AcquisitionSettings(2000, 1))
    src.start_stream()
    batch = src.read_frames(100, 1)
    assert len(batch) == 100 and batch.pixels.shape == (100, 2048)
    assert set(batch.settings_id.tolist()) == {sid}
    assert np.all(np.diff(batch.frame_counter.astype(int)) == 1)
    assert not (batch.flags & FrameFlags.SETTINGS_CHANGING).any()  # set before streaming

    sid2 = src.apply_settings(AcquisitionSettings(2000, 0))
    batch = src.read_frames(5, 1)
    assert batch.flags[0] & FrameFlags.SETTINGS_CHANGING
    assert set(batch.settings_id.tolist()) == {sid2}
    assert np.all(np.diff(batch.timestamp_ns.astype(np.int64)) == 2_000_000)

    with pytest.raises(ValueError):
        src.apply_settings(AcquisitionSettings(2000, 7))
    src.stop_stream()
    assert len(src.read_frames(10, 0.01)) == 0


def test_simulated_saturation_flag():
    src = SimulatedFrameSource(
        SpectrumSimulator(scenario_config("saturated", seed=1)), realtime=False
    )
    src.apply_settings(AcquisitionSettings(10_000, 1))
    src.start_stream()
    assert (src.read_frames(4, 1).flags & FrameFlags.SATURATED).all()


def test_simulated_realtime_pacing_and_backlog():
    src = SimulatedFrameSource(SpectrumSimulator(SimulatorConfig(seed=1)), realtime=True)
    src.apply_settings(AcquisitionSettings(10_000, 0))  # 100 frames/s
    src.start_stream()
    t0 = time.monotonic()
    got = 0
    while time.monotonic() - t0 < 0.3:
        got += len(src.read_frames(1000, 0.1))
    assert 20 <= got <= 40
    # A consumer that stalls beyond the device buffer loses frames, reported as gaps.
    src.apply_settings(AcquisitionSettings(100, 0))  # readout-limited, ~4672 frames/s
    time.sleep(2.5)
    gaps = 0
    for _ in range(100):
        batch = src.read_frames(100000, 0.1)
        gaps += batch.gaps
        if len(batch) < 256:
            break
    assert gaps > 0
    assert src.stats().frames_dropped == gaps


def test_frame_batch_helpers():
    empty = FrameBatch.empty(16, gaps=3)
    assert len(empty) == 0 and empty.gaps == 3 and empty.pixels.shape == (0, 16)
    src = source()
    src.start_stream()
    batch = src.read_frames(10, 1)
    assert len(batch.head(4)) == 4
    assert len(batch.select(batch.frame_counter % 2 == 0)) == 5


def test_select_source(monkeypatch):
    monkeypatch.delenv("SPECTROMETER_SOURCE", raising=False)
    monkeypatch.setenv("HAL", "mock")
    monkeypatch.setenv("SIM_SCENARIO", "low_signal")
    monkeypatch.setenv("SIM_CONCENTRATION", "2.5")
    sim = select_source()
    assert isinstance(sim, SimulatedFrameSource)
    assert sim.scenario == "low_signal" and sim.sim.config.chlorophyll_ug_per_l == 2.5

    monkeypatch.setenv("HAL", "real")
    monkeypatch.setenv("REDPITAYA_HOST", "10.0.0.2")
    rp = select_source()
    assert isinstance(rp, RedPitayaFrameSource) and rp.host == "10.0.0.2" and rp.port == 5555

    monkeypatch.setenv("SPECTROMETER_SOURCE", "gaudi")
    assert isinstance(select_source(), GaudiLabsFrameSource)
    monkeypatch.setenv("SPECTROMETER_SOURCE", "replay")
    monkeypatch.delenv("REPLAY_PATH", raising=False)
    with pytest.raises(ValueError, match="REPLAY_PATH"):
        select_source()
    monkeypatch.setenv("SPECTROMETER_SOURCE", "usb")
    with pytest.raises(ValueError, match="SPECTROMETER_SOURCE"):
        select_source()


def test_gaudi_stub_raises_not_implemented():
    g = GaudiLabsFrameSource()
    g.open()
    assert not g.info().connected and g.stats().link is LinkState.NOT_IMPLEMENTED
    with pytest.raises(NotImplementedError):
        g.apply_settings(AcquisitionSettings(1000, 0))
    with pytest.raises(NotImplementedError):
        g.read_frames(1, 0.1)
