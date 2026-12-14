# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.

from planktosense_common.testing import attach_fake_client, contract_violations

import sample_pump.hal as sample_pump_hal
from sample_pump.hal import MockSamplePump
from sample_pump.main import SamplePumpService


async def test_speed_and_stop():
    hal = MockSamplePump()
    service = SamplePumpService(hal)
    client = attach_fake_client(service)

    reply = await service.dispatch("actuator/sample_pump", {"action": "set-speed", "speed": -0.5})
    assert reply == {"result": {}}
    assert hal.get_speed() == -0.5
    assert client.payloads("status/sample_pump")[-1] == {"status": "On", "speed": -0.5}

    await service.dispatch("actuator/sample_pump", {"action": "stop"})
    assert client.payloads("status/sample_pump")[-1] == {"status": "Off", "speed": 0.0}
    assert not contract_violations(service, client)


async def test_speed_out_of_range_is_rejected():
    service = SamplePumpService(MockSamplePump())
    reply = await service.dispatch("actuator/sample_pump", {"action": "set-speed", "speed": 2})
    assert "error" in reply


def test_servo_pulse_width_stops_at_neutral(monkeypatch):
    class FakePWM:
        period = 0.02

        def __init__(self):
            self.pulses = []

        def set_pulse_width(self, pulse):
            self.pulses.append(pulse)

        def close(self):
            pass

    pwm = FakePWM()
    monkeypatch.setattr(sample_pump_hal, "pwm_from_environment", lambda *args: pwm)
    hal = sample_pump_hal.RealSamplePump()
    hal.set_speed(-1)
    assert pwm.pulses[-1] == 0.0005
    hal.set_speed(1)
    assert pwm.pulses[-1] == 0.0025
    hal.stop()
    assert pwm.pulses[-1] == 0.0015
