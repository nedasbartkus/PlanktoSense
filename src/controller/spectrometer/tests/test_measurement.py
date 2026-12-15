# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import threading
from typing import Any

import numpy as np
import pytest

from planktosense_analysis.spectrum import AcquisitionSettings, PhaseRole
from spectrometer.fake_redpitaya import FakeRedPitayaServer, FaultConfig
from spectrometer.hal import FrameBatch, LinkStats, SourceError
from spectrometer.measurement import (
    AcquisitionOptions,
    MeasurementCancelled,
    MeasurementController,
    MeasurementSequence,
    Phase,
)
from spectrometer.protocol import FrameFlags
from spectrometer.simulator import SimulatorConfig, SpectrumSimulator
from spectrometer.sources.redpitaya import RedPitayaFrameSource
from spectrometer.sources.simulated import SimulatedFrameSource

SEQ = MeasurementSequence(
    "fluorescence",
    (
        Phase("dark", PhaseRole.DARK, 2000, 0),
        Phase("sample", PhaseRole.SAMPLE, 2000, 1),
    ),
)


def sim_source(**kw: Any) -> SimulatedFrameSource:
    return SimulatedFrameSource(SpectrumSimulator(SimulatorConfig(seed=2, **kw)), realtime=False)


def test_runs_phases_and_tags_results():
    used: list[tuple[str, FrameBatch]] = []
    phases: list[tuple[str, int, int]] = []
    src = sim_source()
    ctrl = MeasurementController(
        src,
        AcquisitionOptions(n_average=50, settle_frames=2),
        on_frames=lambda b, p: used.append((p.name, b)),
        on_phase=lambda p, i, n: phases.append((p.name, i, n)),
    )
    dark, sample = ctrl.run(SEQ)
    assert phases == [("dark", 0, 2), ("sample", 1, 2)]
    assert (dark.phase, dark.role, dark.settings) == (
        "dark",
        PhaseRole.DARK,
        SEQ.phases[0].settings,
    )
    assert sample.settings == AcquisitionSettings(2000, 1)
    assert dark.n_averaged == sample.n_averaged == 50
    assert sample.settings_id == dark.settings_id + 1
    # Every frame used for the sample phase carries its settings and is not a changing frame.
    sample_frames = [b for name, b in used if name == "sample"]
    assert sum(map(len, sample_frames)) == 50
    for b in sample_frames:
        assert set(b.settings_id.tolist()) == {sample.settings_id}
        assert not (b.flags & FrameFlags.SETTINGS_CHANGING).any()
    sim = src.sim
    np.testing.assert_allclose(dark.mean, sim.expected_counts(dark.settings), atol=3)
    assert sample.mean.max() > dark.mean.max() + 500
    assert not src.streaming  # LEDs off afterwards


def test_per_phase_n_average():
    seq = MeasurementSequence("x", (Phase("dark", PhaseRole.DARK, 2000, n_average=7),))
    [dark] = MeasurementController(sim_source(), AcquisitionOptions(n_average=50)).run(seq)
    assert dark.n_averaged == 7


def test_led_is_switched_before_settings_and_turned_off_after_measurement():
    events = []

    class LoggingSource(SimulatedFrameSource):
        def apply_settings(self, settings, timeout=5.0):
            events.append(("settings", settings.light_channel))
            return super().apply_settings(settings, timeout)

    source = LoggingSource(SpectrumSimulator(SimulatorConfig(seed=3)), realtime=False)
    controller = MeasurementController(
        source,
        AcquisitionOptions(n_average=1, settle_frames=0),
        on_light_channel=lambda channel: events.append(("light", channel)),
    )

    controller.run(SEQ)

    assert events == [
        ("light", 0),
        ("settings", 0),
        ("light", 1),
        ("settings", 1),
        ("light", 0),
    ]


def test_saturation_is_counted_on_raw_frames():
    src = sim_source(light_scale=30.0)
    _, sample = MeasurementController(src, AcquisitionOptions(n_average=10)).run(SEQ)
    assert sample.n_saturated_frames == 10


class SilentSource(SimulatedFrameSource):
    def read_frames(self, max_frames, timeout):
        return FrameBatch.empty(2048)


def test_phase_timeout():
    channels = []
    ctrl = MeasurementController(
        SilentSource(),
        AcquisitionOptions(n_average=5, phase_margin_s=0.3),
        on_light_channel=channels.append,
    )
    with pytest.raises(SourceError, match="before timeout"):
        ctrl.run(SEQ)
    assert channels == [0, 0]


def test_cancel():
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(MeasurementCancelled):
        MeasurementController(SilentSource()).run(SEQ, cancel)


class FlakySource(SimulatedFrameSource):
    """Pretends the link dropped once during the sample phase."""

    def __init__(self):
        super().__init__(SpectrumSimulator(SimulatorConfig(seed=2)), realtime=False, chunk=10)
        self.reads = 0
        self.reconnects = 0

    def read_frames(self, max_frames, timeout):
        self.reads += 1
        if self.reads == 3:
            self.reconnects += 1
        return super().read_frames(max_frames, timeout)

    def stats(self):
        return LinkStats(reconnects=self.reconnects)


def test_reconnect_restarts_phase_and_marks_drop():
    channels = []
    dark, sample = MeasurementController(
        FlakySource(),
        AcquisitionOptions(n_average=30),
        on_light_channel=channels.append,
    ).run(SEQ)
    # The third read happens in the dark phase: it restarts and reports the loss.
    assert dark.n_dropped_frames == 1 and sample.n_dropped_frames == 0
    assert dark.n_averaged == sample.n_averaged == 30
    assert channels == [0, 0, 1, 0]


def test_against_fake_server_with_dropped_frames():
    server = FakeRedPitayaServer(
        simulator=SpectrumSimulator(SimulatorConfig(seed=4)),
        faults=FaultConfig(drop=0.05),
        seed=4,
    ).start()
    client = RedPitayaFrameSource("127.0.0.1", server.port, backoff_min=0.05)
    client.open()
    try:
        assert client.wait_connected(5)
        seq = MeasurementSequence(
            "f", (Phase("dark", PhaseRole.DARK, 1000), Phase("sample", PhaseRole.SAMPLE, 1000, 1))
        )
        dark, sample = MeasurementController(client, AcquisitionOptions(n_average=200)).run(seq)
        assert dark.n_averaged == sample.n_averaged == 200
        assert dark.n_dropped_frames + sample.n_dropped_frames > 0
        assert sample.mean.max() > dark.mean.max()
    finally:
        client.close()
        server.stop()


def test_sequence_config():
    seq = MeasurementSequence.from_dict(
        "abs",
        {
            "phases": [
                {"name": "dark", "role": "dark"},
                {"name": "sample_620", "role": "sample", "light_channel": 2, "n_average": 5},
            ]
        },
        default_integration_time_us=3000,
    )
    assert seq.phases[0].integration_time_us == 3000
    assert seq.phases[1].n_average == 5
    assert MeasurementSequence.from_dict("abs", seq.to_dict(), 1) == seq
    assert [p.name for p in seq.without_roles(["dark"]).phases] == ["sample_620"]
    merged = SEQ.merged_with(seq, "both")
    assert [p.name for p in merged.phases] == ["dark", "sample", "sample_620"]
    assert {p.integration_time_us for p in seq.with_integration_time(500).phases} == {500}
    with pytest.raises(ValueError, match="duplicate"):
        MeasurementSequence("x", (SEQ.phases[0], SEQ.phases[0]))
    with pytest.raises(ValueError, match="role"):
        Phase.from_dict({"name": "a", "role": "blank"}, 1000)
    with pytest.raises(ValueError, match="unknown"):
        Phase.from_dict({"name": "a", "role": "dark", "led": 1}, 1000)
    with pytest.raises(ValueError, match="no phases"):
        MeasurementSequence("x", ())
    with pytest.raises(ValueError, match="alphanumeric"):
        Phase("a b", PhaseRole.DARK, 1000)
