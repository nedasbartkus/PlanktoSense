# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import json
import os
import uuid
from types import SimpleNamespace

import pytest
from planktosense_common import SensorHAL, SensorService, Service, select_hal
from planktosense_common.testing import attach_fake_client, contract_violations


class MockOxygen(SensorHAL):
    def read(self):
        return {"o2": 97.0, "temperature": 15.0}


class RealOxygen(SensorHAL):
    def read(self):
        raise NotImplementedError("RealOxygen.read")


class Oxygen(SensorService):
    # Reuses the real contract entries for "oxygen".
    name = "oxygen"
    units = {"o2": "%air_sat", "temperature": "degC"}
    default_sample_interval = 0.01


class Pump(Service):
    name = "pump"

    async def handle_get_configuration(self, payload):
        return {"pump_steps_per_ml": 3220}


async def test_dispatch_reply_shapes():
    service = Pump()
    assert await service.dispatch("actuator/pump", {"action": "get-configuration"}) == {
        "result": {"pump_steps_per_ml": 3220}
    }
    assert (
        "unknown action"
        in (await service.dispatch("actuator/pump", {"action": "stop"}))["error"]["message"]
    )
    assert (
        "invalid payload"
        in (await service.dispatch("actuator/pump", {"action": 1}))["error"]["message"]
    )
    assert "JSON object" in (await service.dispatch("actuator/pump", [1]))["error"]["message"]


async def test_reply_uses_response_topic_and_correlation():
    service = Pump()
    client = attach_fake_client(service)
    calls = []

    async def publish(topic, payload=None, qos=0, retain=False, properties=None):
        calls.append((topic, json.loads(payload), qos, properties.CorrelationData))

    client.publish = publish  # type: ignore[method-assign]
    message = SimpleNamespace(
        topic=SimpleNamespace(value="actuator/pump"),
        payload=b'{"action": "get-configuration"}',
        properties=SimpleNamespace(
            ResponseTopic="actuator/pump/123/response", CorrelationData=b"x"
        ),
    )
    await service._on_command(message)  # type: ignore[arg-type]
    assert calls == [
        ("actuator/pump/123/response", {"result": {"pump_steps_per_ml": 3220}}, 1, b"x")
    ]


async def test_sensor_lifecycle_and_envelope():
    service = Oxygen(MockOxygen())
    client = attach_fake_client(service)
    await service.on_connected()
    await service.dispatch("sensor/oxygen", {"action": "start"})
    await asyncio.sleep(0.05)
    await service.dispatch("sensor/oxygen", {"action": "stop"})

    statuses = [p["status"] for p in client.payloads("status/oxygen")]
    assert statuses == ["idle", "starting", "running", "stopping", "idle"]
    data = client.payloads("data/oxygen")
    assert len(data) >= 2
    assert [d["seq"] for d in data] == list(range(len(data)))
    assert data[0]["unit"] == {"o2": "%air_sat", "temperature": "degC"}
    assert data[0]["t"].endswith("Z")
    assert not contract_violations(service, client)


async def test_real_stub_reports_error():
    service = Oxygen(RealOxygen())
    client = attach_fake_client(service)
    await service.dispatch("sensor/oxygen", {"action": "start"})
    await asyncio.sleep(0.05)
    last = client.payloads("status/oxygen")[-1]
    assert last["status"] == "error" and "not implemented" in last["detail"]


def test_select_hal(monkeypatch):
    monkeypatch.setenv("HAL", "real")
    assert isinstance(select_hal(MockOxygen, RealOxygen), RealOxygen)
    monkeypatch.setenv("HAL", "mock")
    assert isinstance(select_hal(MockOxygen, RealOxygen), MockOxygen)
    monkeypatch.setenv("HAL", "fake")
    with pytest.raises(ValueError):
        select_hal(MockOxygen, RealOxygen)


@pytest.mark.skipif("MQTT_TEST_HOST" not in os.environ, reason="needs a broker (MQTT_TEST_HOST)")
async def test_against_broker(monkeypatch):
    """End-to-end: health online, v5 request/response, health offline on shutdown."""
    import aiomqtt
    from paho.mqtt.packettypes import PacketTypes
    from paho.mqtt.properties import Properties

    host = os.environ["MQTT_TEST_HOST"]
    monkeypatch.setenv("MQTT_HOST", host)
    service = Pump()
    task = asyncio.create_task(service.main())

    async with aiomqtt.Client(host, protocol=aiomqtt.ProtocolVersion.V5) as client:
        response = f"test/{uuid.uuid4()}/response"
        await client.subscribe("health/pump")
        await client.subscribe(response)
        async with asyncio.timeout(5):
            async for m in client.messages:
                if m.topic.value == "health/pump" and m.payload == b"online":
                    break
        props = Properties(PacketTypes.PUBLISH)
        props.ResponseTopic = response
        props.CorrelationData = b"42"
        await client.publish(
            "actuator/pump", '{"action":"get-configuration"}', qos=1, properties=props
        )
        async with asyncio.timeout(5):
            async for m in client.messages:
                if m.topic.value == response:
                    assert json.loads(m.payload) == {"result": {"pump_steps_per_ml": 3220}}
                    assert m.properties.CorrelationData == b"42"
                    break
        service._stopping.set()
        await asyncio.wait_for(task, 5)
        async with asyncio.timeout(5):
            async for m in client.messages:
                if m.topic.value == "health/pump" and m.payload == b"offline":
                    break
