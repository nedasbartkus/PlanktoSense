# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from planktosense_common.testing import attach_fake_client, contract_violations

import bubbler.hal as bubbler_hal
from bubbler.hal import MockBubbler
from bubbler.main import BubblerService


async def test_on_off():
    hal = MockBubbler()
    service = BubblerService(hal)
    client = attach_fake_client(service)
    await service.dispatch(
        "actuator/bubbler", {"action": "on", "value": 0.5, "direction": "BACKWARD"}
    )
    assert hal.get_value() == 0.5
    assert client.payloads("status/bubbler")[-1] == {
        "status": "On",
        "value": 0.5,
        "direction": "BACKWARD",
    }
    await service.dispatch("actuator/bubbler", {"action": "off"})
    assert hal.is_off()
    assert not contract_violations(service, client)


async def test_invalid_direction_is_rejected():
    service = BubblerService(MockBubbler())
    reply = await service.dispatch(
        "actuator/bubbler", {"action": "on", "value": 0.5, "direction": "SIDEWAYS"}
    )
    assert "error" in reply


def test_real_hal_routes_pwm_and_direction(monkeypatch):
    class FakePWM:
        def __init__(self):
            self.duties = []

        def set_duty(self, duty):
            self.duties.append(duty)

        def close(self):
            pass

    class FakeGPIO:
        def __init__(self):
            self.values = []

        def write(self, value):
            self.values.append(value)

        def close(self):
            pass

    pwm, in1, in2 = FakePWM(), FakeGPIO(), FakeGPIO()
    monkeypatch.setattr(bubbler_hal, "pwm_from_environment", lambda *args: pwm)
    monkeypatch.setattr(
        bubbler_hal, "gpio_from_environment", lambda name: in1 if name.endswith("IN1") else in2
    )
    hal = bubbler_hal.RealBubbler()

    hal.set_value(0.25, "BACKWARD")
    assert pwm.duties[-1] == 0.75
    assert in1.values[-1] is False
    assert in2.values[-1] is True
    hal.off()
    assert hal.is_off()
    assert in1.values[-1] is False and in2.values[-1] is False
