# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from planktosense_common.testing import attach_fake_client, contract_violations

from light.hal import MockLight
from light.main import LightService


async def test_legacy_topic_and_alias():
    service = LightService(MockLight())
    assert service.command_topics == ("actuator/light", "light")
    client = attach_fake_client(service)

    await service.dispatch("light", {"action": "on", "value": 0.5})
    assert client.payloads("status/light")[-1] == {"status": "On", "value": 0.5}

    await service.dispatch("actuator/light", {"action": "off"})
    assert client.payloads("status/light")[-1]["status"] == "Off"
    [increment] = client.payloads("led-operating-time")
    assert increment["action"] == "increment"
    assert not contract_violations(service, client)


async def test_status_action_returns_last_status():
    # lib/scope.js getLightStatus() sends {"action": "status"} as a request.
    service = LightService(MockLight())
    attach_fake_client(service)
    await service.dispatch("light", {"action": "on"})
    reply = await service.dispatch("light", {"action": "status"})
    assert reply == {"result": {"status": "On", "value": 1}}
