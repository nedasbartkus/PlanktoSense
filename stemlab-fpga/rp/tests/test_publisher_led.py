import json
from types import SimpleNamespace

from stemlab_fpga.publisher import MqttPublisher


class FakeLightController:
    def __init__(self):
        self.channels = []

    def select_channel(self, channel):
        self.channels.append(channel)


class FakeMqttClient:
    def __init__(self):
        self.published = []

    def publish(self, topic, payload, qos, retain):
        self.published.append((topic, json.loads(payload), qos, retain))
        return SimpleNamespace(rc=0)


def make_publisher(controller):
    return MqttPublisher(
        {
            "client_id": "test",
            "device_id": "stemlab-1",
            "topic_prefix": "stemlab-fpga",
            "qos": 1,
            "username": "",
            "password": "",
        },
        light_controller=controller,
    )


def test_led_command_switches_channel_and_acknowledges_afterward():
    light = FakeLightController()
    publisher = make_publisher(light)
    client = FakeMqttClient()
    message = SimpleNamespace(
        topic="actuator/stemlab-fpga/stemlab-1/light",
        payload=b'{"request_id":"r1","light_channel":3}',
    )

    publisher._on_message(client, None, message)

    assert light.channels == [3]
    assert client.published == [
        (
            "status/stemlab-fpga/stemlab-1/light",
            {"request_id": "r1", "ok": True, "light_channel": 3},
            1,
            False,
        )
    ]


def test_disabled_led_control_returns_an_error_acknowledgement():
    publisher = make_publisher(None)
    client = FakeMqttClient()
    message = SimpleNamespace(
        topic="actuator/stemlab-fpga/stemlab-1/light",
        payload=b'{"request_id":"r2","light_channel":1}',
    )

    publisher._on_message(client, None, message)

    assert client.published[0][1] == {
        "request_id": "r2",
        "ok": False,
        "light_channel": 1,
        "error": "LP5814 control is disabled",
    }
