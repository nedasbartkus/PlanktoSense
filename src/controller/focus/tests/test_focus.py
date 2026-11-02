# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import json

import pytest
from planktosense_common.testing import attach_fake_client, contract_violations

import helpers
from focus.hal import MockFocus
from focus.main import FocusService


@pytest.fixture
async def service(tmp_path, monkeypatch):
    config = tmp_path / "hardware.json"
    config.write_text(json.dumps({"focus_steps_per_mm": 40, "focus_max_speed": 5}))
    monkeypatch.setattr(helpers, "HARDWARE_CONFIG_PATH", str(config))
    service = FocusService(MockFocus())
    await service.on_startup()
    return service


async def test_move(service):
    client = attach_fake_client(service)
    reply = await service.dispatch(
        "actuator/focus", {"action": "move", "direction": "UP", "distance": 0.05, "speed": 5}
    )
    assert reply == {"result": {}}
    assert [p["status"] for p in client.payloads("status/focus")] == ["Started", "Done"]
    assert not contract_violations(service, client)


async def test_distance_limit(service):
    reply = await service.dispatch(
        "actuator/focus", {"action": "move", "direction": "DOWN", "distance": 46}
    )
    assert "45" in reply["error"]["message"]
