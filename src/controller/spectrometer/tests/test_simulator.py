# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import socket
from typing import Any
import time

import numpy as np
import pytest

from planktosense_analysis.spectrum import AcquisitionSettings
from spectrometer.fake_redpitaya import FakeRedPitayaServer, FaultConfig
from spectrometer.protocol import (
    FrameFlags,
    Message,
    MsgType,
    StreamDecoder,
    decode_frame,
    decode_json,
    encode_command,
)
from spectrometer.simulator import (
    SCENARIOS,
    SimulatorConfig,
    SpectrumSimulator,
    raman_wavelength_nm,
    scenario_config,
)

DARK = AcquisitionSettings(10_000, 0)
EXC = AcquisitionSettings(10_000, 1)


def sim(**kw: Any) -> SpectrumSimulator:
    return SpectrumSimulator(SimulatorConfig(seed=1, **kw))


def peak_nm(s: SpectrumSimulator, values: np.ndarray, lo: float, hi: float) -> float:
    mask = (s.wavelengths >= lo) & (s.wavelengths <= hi)
    return float(s.wavelengths[mask][np.argmax(values[mask])])


def test_shape_dtype_and_determinism():
    a = sim().frames(EXC, 4)
    b = sim().frames(EXC, 4)
    assert a.shape == (4, 2048) and a.dtype == np.uint16
    np.testing.assert_array_equal(a, b)
    assert not np.array_equal(a[0], a[1])  # fresh noise per frame


def test_timing_like_the_sensor():
    s = sim()
    assert s.config.max_lines_per_s == pytest.approx(4672, abs=1)
    assert s.frame_period_s(10) == pytest.approx(1 / 4672, rel=1e-3)  # readout-limited
    assert s.frame_period_s(10_000) == pytest.approx(0.01)


def test_dark_level_and_noise():
    s = sim()
    frames = s.frames(DARK, 2000).astype(float)
    expected = s.config.dark_offset + s.fixed_pattern + s.config.dark_current_per_ms * 10
    np.testing.assert_allclose(frames.mean(axis=0), expected, atol=0.6)
    assert frames.std(axis=0).mean() == pytest.approx(
        np.sqrt(s.config.read_noise**2 + 5.0 / s.config.electrons_per_count), rel=0.05
    )


def test_fluorescence_raman_and_led_leak():
    s = sim()
    light = s.light_counts_per_ms(1)
    assert peak_nm(s, light, 400, 500) == pytest.approx(450, abs=1)  # LED leak
    assert raman_wavelength_nm(450) == pytest.approx(531.3, abs=0.1)
    assert peak_nm(s, light, 510, 560) == pytest.approx(531.3, abs=1)  # water Raman
    assert peak_nm(s, light, 650, 720) == pytest.approx(685, abs=1)  # chlorophyll
    high = sim(chlorophyll_ug_per_l=10.0).fluorescence()
    low = sim(chlorophyll_ug_per_l=2.0).fluorescence()
    np.testing.assert_allclose(high, 5 * low)


def test_transmission_attenuated_by_chlorophyll():
    clean = sim(chlorophyll_ug_per_l=0.0)
    green = sim(chlorophyll_ug_per_l=2000.0)  # extreme, so the effect is large
    for ch, wl in [(2, 620.0), (3, 645.0), (4, 660.0)]:
        i = int(np.argmin(abs(clean.wavelengths - wl)))
        assert green.light_counts_per_ms(ch)[i] < clean.light_counts_per_ms(ch)[i]
    a = green.absorbance()
    i660, i620 = (int(np.argmin(abs(green.wavelengths - w))) for w in (660.0, 620.0))
    assert a[i660] > a[i620]  # red peak absorbs more than 620


def test_scenarios():
    assert set(SCENARIOS) == {"normal", "saturated", "low_signal", "drifting_led", "missing_dark"}
    saturated = SpectrumSimulator(scenario_config("saturated", seed=1))
    assert saturated.is_saturated(saturated.frames(EXC, 3)).all()
    assert not sim().is_saturated(sim().frames(EXC, 3)).any()
    drift = SpectrumSimulator(scenario_config("drifting_led", seed=1))
    assert drift.light_counts_per_ms(1, t=100).max() > 1.1 * drift.light_counts_per_ms(1).max()
    assert SCENARIOS["missing_dark"].drop_roles == {"dark"}
    with pytest.raises(ValueError, match="unknown scenario"):
        scenario_config("sunny")


def test_validate():
    s = sim()
    s.validate(EXC)
    with pytest.raises(ValueError, match="light channel"):
        s.validate(AcquisitionSettings(1000, 9))
    with pytest.raises(ValueError, match="integration_time_us"):
        s.validate(AcquisitionSettings(5, 0))


def test_fault_config_parse():
    f = FaultConfig.parse("drop=0.1,disconnect=50,fail=set+start,version=1,slow=1e6")
    assert f.drop == 0.1 and f.disconnect == 50 and f.version == 1 and f.slow == 1e6
    assert f.fail == {"set", "start"}
    with pytest.raises(ValueError, match="unknown fault"):
        FaultConfig.parse("explode=1")


# ------------------------------------------------------------ raw-socket server tests


class RawClient:
    def __init__(self, port: int) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.decoder = StreamDecoder()
        self.inbox: list[Message] = []

    def next(self, msg_type: int, timeout: float = 5.0) -> Message:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for i, m in enumerate(self.inbox):
                if m.msg_type == msg_type:
                    return self.inbox.pop(i)
            self.inbox += self.decoder.feed(self.sock.recv(65536))
        raise TimeoutError(msg_type)

    def command(self, cmd_id: int, cmd: str, **params: Any) -> dict[str, Any]:
        self.sock.sendall(encode_command(cmd_id, cmd, **params))
        while True:
            reply = decode_json(self.next(MsgType.REPLY).payload)
            if reply["id"] == cmd_id:
                return reply


def test_server_session():
    with FakeRedPitayaServer(simulator=sim(), realtime=False) as server:
        c = RawClient(server.port)
        info = decode_json(c.next(MsgType.INFO).payload)
        assert info["protocol_version"] == 0 and info["n_pixels"] == 2048
        assert info["light_channels"]["1"]["wavelength_nm"] == 450
        assert c.command(1, "set", integration_time_us=2000, light_channel=0) == {
            "id": 1,
            "ok": True,
            "settings_id": 1,
        }
        assert c.command(2, "start")["ok"]
        h, _ = decode_frame(c.next(MsgType.FRAME).payload)
        assert h.settings_id == 1 and h.integration_time_us == 2000 and h.light_channel == 0

        reply = c.command(3, "set", integration_time_us=2000, light_channel=1)
        assert reply["settings_id"] == 2
        # Every frame received after the reply has the new settings; the straddling frame
        # (sent before the reply) is flagged.
        seen_changing = any(
            m.msg_type == MsgType.FRAME
            and decode_frame(m.payload)[0].flags & FrameFlags.SETTINGS_CHANGING
            for m in c.inbox
        )
        c.inbox.clear()
        h2, _ = decode_frame(c.next(MsgType.FRAME).payload)
        assert h2.settings_id == 2 and h2.light_channel == 1
        assert seen_changing

        bad = c.command(4, "set", light_channel=42)
        assert not bad["ok"] and "light channel" in bad["error"]
        assert not c.command(5, "fly")["ok"]
        assert c.command(6, "stop")["ok"]
        c.sock.close()
