# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import asyncio
import time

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
        "mode": "constant",
    }

    await service.dispatch("actuator/light", {"action": "off"})
    assert client.payloads("status/light")[-1]["status"] == "Off"
    assert client.payloads("status/light")[-1]["mode"] == "off"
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


async def test_flash_turns_off_after_duration():
    service = LightService(MockLight())
    client = attach_fake_client(service)

    await service.dispatch(
        "light",
        {"action": "flash", "duration": 0.01, "red": 1, "green": 0.5, "blue": 0},
    )
    assert client.payloads("status/light")[-1]["mode"] == "flash"
    await asyncio.sleep(0.03)

    assert service.hal.is_off()
    assert client.payloads("status/light")[-1]["mode"] == "off"
    assert not contract_violations(service, client)


async def test_strobe_can_be_stopped():
    service = LightService(MockLight())
    client = attach_fake_client(service)

    await service.dispatch(
        "actuator/light",
        {"action": "strobe", "on_sec": 0.01, "off_sec": 0.01, "cycles": 2},
    )
    assert client.payloads("status/light")[-1]["mode"] == "strobe"
    await asyncio.sleep(0.06)

    assert service.hal.is_off()
    assert client.payloads("status/light")[-1]["mode"] == "off"
    assert not contract_violations(service, client)


async def test_off_cancels_indefinite_strobe():
    service = LightService(MockLight())
    client = attach_fake_client(service)

    await service.dispatch("light", {"action": "strobe", "on_sec": 0.01, "off_sec": 0.01})
    await asyncio.sleep(0.015)
    await service.dispatch("light", {"action": "off"})

    assert service.hal.is_off()
    assert client.payloads("status/light")[-1]["mode"] == "off"
    assert not contract_violations(service, client)


def test_real_hal_drives_independent_channels(monkeypatch):
    class FakeGPIO:
        def __init__(self):
            self.values = []

        def write(self, value):
            self.values.append(value)

        def close(self):
            pass

    outputs = {}

    def make_gpio(name):
        outputs[name] = FakeGPIO()
        return outputs[name]

    monkeypatch.setenv("LIGHT_SOFTWARE_PWM_HZ", "100")
    monkeypatch.setattr(light_hal, "gpio_from_environment", make_gpio)
    hal = light_hal.RealLight()
    hal.set_rgb(1, 0.5, 0)
    hal.on()
    assert outputs["LED_RED"].values[-1] is True
    assert outputs["LED_BLUE"].values[-1] is False
    time.sleep(0.02)
    assert True in outputs["LED_GREEN"].values
    assert False in outputs["LED_GREEN"].values
    hal.off()
    assert [outputs[f"LED_{color}"].values[-1] for color in ("RED", "GREEN", "BLUE")] == [
        False,
        False,
        False,
    ]


async def test_status_action_returns_last_status():
    # lib/scope.js getLightStatus() sends {"action": "status"} as a request.
    service = LightService(MockLight())
    attach_fake_client(service)
    await service.dispatch("light", {"action": "on"})
    reply = await service.dispatch("light", {"action": "status"})
    assert reply == {"result": {"status": "On", "value": 1, "rgb": [1, 1, 1], "mode": "constant"}}
