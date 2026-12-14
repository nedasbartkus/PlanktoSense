# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from planktosense_common.testing import attach_fake_client, contract_violations

import light.hal as light_hal
from light.hal import MockLight
from light.main import LightService


async def test_legacy_topic_and_alias():
    service = LightService(MockLight())
    assert service.command_topics == ("actuator/light", "light")
    client = attach_fake_client(service)

    await service.dispatch("light", {"action": "on", "value": 0.5})
    assert client.payloads("status/light")[-1] == {
        "status": "On",
        "value": 0.5,
        "rgb": [0.5, 0.5, 0.5],
    }

    await service.dispatch("actuator/light", {"action": "off"})
    assert client.payloads("status/light")[-1]["status"] == "Off"
    [increment] = client.payloads("led-operating-time")
    assert increment["action"] == "increment"
    assert not contract_violations(service, client)


async def test_set_rgb():
    service = LightService(MockLight())
    client = attach_fake_client(service)
    reply = await service.dispatch(
        "light", {"action": "set-rgb", "red": 1, "green": 0.25, "blue": 0}
    )
    assert reply == {"result": {}}
    assert client.payloads("status/light")[-1]["rgb"] == [1, 0.25, 0]
    assert not contract_violations(service, client)


def test_real_hal_drives_independent_channels(monkeypatch):
    class FakePWM:
        def __init__(self):
            self.duty = None

        def set_duty(self, duty):
            self.duty = duty

        def close(self):
            pass

    outputs = {}

    def make_pwm(name, frequency):
        outputs[name] = FakePWM()
        return outputs[name]

    monkeypatch.setenv("LIGHT_PWM_FREQUENCY_HZ", "1000")
    monkeypatch.setattr(light_hal, "pwm_from_environment", make_pwm)
    hal = light_hal.RealLight()
    hal.set_rgb(1, 0.5, 0)
    hal.on()
    assert [outputs[f"LED_{color}"].duty for color in ("RED", "GREEN", "BLUE")] == [1, 0.5, 0]
    hal.off()
    assert [outputs[f"LED_{color}"].duty for color in ("RED", "GREEN", "BLUE")] == [0, 0, 0]


async def test_status_action_returns_last_status():
    # lib/scope.js getLightStatus() sends {"action": "status"} as a request.
    service = LightService(MockLight())
    attach_fake_client(service)
    await service.dispatch("light", {"action": "on"})
    reply = await service.dispatch("light", {"action": "status"})
    assert reply == {"result": {"status": "On", "value": 1, "rgb": [1, 1, 1]}}
