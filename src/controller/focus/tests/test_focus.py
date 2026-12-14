# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import json

import pytest
from planktosense_common.testing import attach_fake_client, contract_violations

import helpers
import time
from motor.tmc2209 import TMC2209
from focus.hal import RealFocus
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


def test_real_focus_uses_timed_velocity_and_clamps_speed(monkeypatch):
    class FakeDriver:
        clock_hz = 12_000_000

        def __init__(self):
            self.velocities = []
            self.stops = 0

        def probe(self):
            pass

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
    now = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])

    focus = RealFocus()
    focus.configure(40, 5)
    assert focus.move("DOWN", 10, 10) == 2
    assert driver.velocities[0] < 0
    now[0] = 2
    assert focus.at_goal()
    assert driver.stops == 1
