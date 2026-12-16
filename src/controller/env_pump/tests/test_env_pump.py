# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
import asyncio

import pytest
from planktosense_common.testing import attach_fake_client, contract_violations

import env_pump.hal as env_pump_hal
from env_pump.hal import MockEnvPump, RealEnvPump, resolve_pulse_us
from env_pump.main import EnvPumpService


@pytest.mark.parametrize(
    ("direction", "speed", "pulse_us"),
    [
        ("cw", 1.0, 500),
        ("cw", 0.5, 950),
        ("ccw", 1.0, 2500),
        ("ccw", 0.5, 2050),
        ("cw", 0.0, 1500),
    ],
)
def test_pulse_mapping(direction, speed, pulse_us):
    assert resolve_pulse_us(direction, speed) == pulse_us


def test_invalid_speed_is_rejected():
    with pytest.raises(ValueError, match="speed"):
        resolve_pulse_us("cw", 1.1)


def test_real_hal_opens_and_closes_gpio_output(monkeypatch):
    class FakeGPIO:
        def __init__(self):
            self.values = []
            self.closed = False

        def write(self, value):
            self.values.append(value)

        def close(self):
            self.closed = True

    gpio = FakeGPIO()
    gpio_names = []
    monkeypatch.setattr(
        env_pump_hal,
        "gpio_from_environment",
        lambda name: gpio_names.append(name) or gpio,
    )
    monkeypatch.setattr(env_pump_hal.time, "sleep", lambda _: None)
    hal = RealEnvPump()

    hal.open()
    hal.close()

    assert gpio_names == ["ENV_PUMP"]
    assert gpio.values and gpio.values[-1] is False
    assert gpio.closed


async def test_run_and_stop_publish_statuses():
    hal = MockEnvPump()
    service = EnvPumpService(hal)
    client = attach_fake_client(service)

    reply = await service.dispatch(
        "actuator/env-pump", {"action": "run", "direction": "cw", "speed": 0.5}
    )
    assert reply == {"result": {}}
    assert hal.running and hal.pulse_us == 950
    await service.dispatch("actuator/env-pump", {"action": "stop"})
    assert not hal.running
    assert [p["status"] for p in client.payloads("status/env-pump")] == [
        "Started",
        "Interrupted",
    ]
    assert not contract_violations(service, client)


async def test_timed_run_stops_automatically():
    hal = MockEnvPump()
    service = EnvPumpService(hal)
    client = attach_fake_client(service)

    await service.dispatch(
        "actuator/env-pump",
        {"action": "run", "direction": "ccw", "speed": 0.5, "duration": 0.01},
    )
    await asyncio.sleep(0.03)
    assert not hal.running
    assert [p["status"] for p in client.payloads("status/env-pump")] == ["Started", "Done"]
    assert not contract_violations(service, client)


async def test_invalid_run_is_rejected():
    service = EnvPumpService(MockEnvPump())
    reply = await service.dispatch(
        "actuator/env-pump",
        {"action": "run", "direction": "cw", "speed": 2.0},
    )
    assert "error" in reply
