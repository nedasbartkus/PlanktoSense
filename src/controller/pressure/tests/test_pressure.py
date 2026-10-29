# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
from planktosense_common.testing import attach_fake_client, contract_violations

from pressure.hal import MockPressure, RealPressure
from pressure.main import PressureService


async def test_mock_publishes_valid_data():
    service = PressureService(MockPressure())
    client = attach_fake_client(service)
    await service.acquire_once()
    [data] = client.payloads("data/pressure")
    assert set(data["values"]) == set(service.units)
    assert not contract_violations(service, client)


async def test_start_stop_and_configuration():
    service = PressureService(MockPressure())
    client = attach_fake_client(service)
    assert (await service.dispatch("sensor/pressure", {"action": "start"}))["result"][
        "status"
    ] == "running"
    assert (await service.dispatch("sensor/pressure", {"action": "stop"}))["result"][
        "status"
    ] == "idle"
    reply = await service.dispatch(
        "sensor/pressure", {"action": "set-configuration", "sample_interval": 2}
    )
    assert reply["result"]["sample_interval"] == 2
    assert not contract_violations(service, client)


async def test_real_hal_is_a_stub():
    service = PressureService(RealPressure())
    reply = await service.dispatch("sensor/pressure", {"action": "calibrate"})
    assert "not implemented" in reply["error"]["message"]
