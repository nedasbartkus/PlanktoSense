# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from planktosense_common.testing import attach_fake_client, contract_violations

from salinity.hal import MockSalinity, RealSalinity
from salinity.main import SalinityService


async def test_mock_publishes_valid_data():
    service = SalinityService(MockSalinity())
    client = attach_fake_client(service)
    await service.acquire_once()
    [data] = client.payloads("data/salinity")
    assert set(data["values"]) == set(service.units)
    assert not contract_violations(service, client)


async def test_start_stop_and_configuration():
    service = SalinityService(MockSalinity())
    client = attach_fake_client(service)
    assert (await service.dispatch("sensor/salinity", {"action": "start"}))["result"][
        "status"
    ] == "running"
    assert (await service.dispatch("sensor/salinity", {"action": "stop"}))["result"][
        "status"
    ] == "idle"
    reply = await service.dispatch(
        "sensor/salinity", {"action": "set-configuration", "sample_interval": 2}
    )
    assert reply["result"]["sample_interval"] == 2
    assert not contract_violations(service, client)


async def test_real_hal_is_a_stub():
    service = SalinityService(RealSalinity())
    reply = await service.dispatch("sensor/salinity", {"action": "calibrate"})
    assert "not implemented" in reply["error"]["message"]
