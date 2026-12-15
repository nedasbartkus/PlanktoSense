# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import asyncio
import json

import pytest
from planktosense_common.testing import attach_fake_client, contract_violations

import helpers
import time
from motor.tmc2209 import TMC2209, velocity_value
from pump.hal import MockPump, RealPump
from pump.main import PumpService


@pytest.fixture
async def service(tmp_path, monkeypatch):
    config = tmp_path / "hardware.json"
    config.write_text(json.dumps({"pump_steps_per_ml": 3220, "pump_max_speed": 20}))
    monkeypatch.setattr(helpers, "HARDWARE_CONFIG_PATH", str(config))
    service = PumpService(MockPump())
    await service.on_startup()
    return service


async def test_move_publishes_upstream_statuses(service):
    client = attach_fake_client(service)
    reply = await service.dispatch(
        "actuator/pump", {"action": "move", "direction": "FORWARD", "volume": 0.01, "flowrate": 10}
    )
    assert reply == {"result": {}}
    statuses = [p["status"] for p in client.payloads("status/pump")]
    assert statuses == ["Started", "Done"]
    assert client.messages[0].retain
    assert not contract_violations(service, client)


async def test_stop_interrupts(service):
    client = attach_fake_client(service)
    move = asyncio.create_task(
        service.dispatch(
            "actuator/pump", {"action": "move", "direction": "BACKWARD", "volume": 5, "flowrate": 1}
        )
    )
    await asyncio.sleep(0.05)
    await service.dispatch("actuator/pump", {"action": "stop"})
    await asyncio.wait_for(move, 1)
    assert [p["status"] for p in client.payloads("status/pump")] == [
        "Started",
        "Interrupted",
        "Done",
    ]


async def test_configuration_roundtrip(service):
    reply = await service.dispatch("actuator/pump", {"action": "get-configuration"})
    assert reply == {"result": {"pump_steps_per_ml": 3220}}
    await service.dispatch(
        "actuator/pump", {"action": "set-configuration", "pump_steps_per_ml": 3000}
    )
    reply = await service.dispatch("actuator/pump", {"action": "get-configuration"})
    assert reply["result"]["pump_steps_per_ml"] == 3000
    assert json.loads(open(helpers.HARDWARE_CONFIG_PATH).read())["pump_steps_per_ml"] == 3000


async def test_errors_are_replied(service):
    reply = await service.dispatch(
        "actuator/pump", {"action": "move", "direction": "UP", "volume": 1, "flowrate": 1}
    )
    assert "error" in reply  # rejected by the schema (direction enum)
    reply = await service.dispatch("actuator/pump", {"action": "fly"})
    assert "error" in reply


def test_real_hal_requires_explicit_driver_address(monkeypatch):
    monkeypatch.delenv("PUMP_TMC2209_ADDRESS", raising=False)
    with pytest.raises(RuntimeError, match="PUMP_TMC2209_ADDRESS"):
        RealPump()


def test_real_pump_uses_timed_signed_velocity(monkeypatch):
    class FakeDriver:
        clock_hz = 12_000_000
        microsteps_per_full_step = 16

        def __init__(self):
            self.velocities = []
            self.stops = 0
            self.driver_configured = False

        def probe(self):
            pass

        def configure_driver(self, irun=5, ihold=2, mres=4):
            self.driver_configured = True
            self.irun = irun
            self.ihold = ihold
            self.mres = mres

        def set_velocity(self, velocity):
            self.velocities.append(velocity)

        def stop(self):
            self.stops += 1

        def close(self):
            pass

    driver = FakeDriver()
    monkeypatch.setattr(
        TMC2209,
        "from_environment",
        staticmethod(lambda device: driver),
    )
    now = [1.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    pump = RealPump()
    pump.configure(100, 20)
    assert driver.driver_configured
    assert (driver.irun, driver.ihold, driver.mres) == (18, 4, 4)
    assert pump.move("BACKWARD", 1, 10) == 6
    assert driver.velocities[0] == -velocity_value(10 * 100 * 16 / 60, 12_000_000)
    assert not pump.at_goal()
    now[0] = 7
    assert pump.at_goal()
    assert driver.stops == 1
