# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import asyncio
import json

import pytest
from planktosense_common.testing import attach_fake_client, contract_violations

import helpers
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


async def test_real_hal_is_a_stub(service):
    service.hal = RealPump()
    reply = await service.dispatch(
        "actuator/pump", {"action": "move", "direction": "FORWARD", "volume": 1, "flowrate": 1}
    )
    assert "not implemented" in reply["error"]["message"]
