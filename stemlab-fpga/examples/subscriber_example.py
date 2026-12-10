"""Decode and log frames from a broker; usable on any Python-capable host."""

import logging
import os
import sys
from pathlib import Path

import paho.mqtt.client as mqtt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "rp"))
from stemlab_fpga.protocol import decode_frame  # noqa: E402


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def main() -> None:
    host = os.environ.get("STEMLAB_FPGA_BROKER_HOST", "localhost")
    port = int(os.environ.get("STEMLAB_FPGA_BROKER_PORT", "1883"))
    prefix = os.environ.get("STEMLAB_FPGA_TOPIC_PREFIX", "stemlab-fpga").strip("/")
    device_id = os.environ.get("STEMLAB_FPGA_DEVICE_ID", "demo")
    topic = "{}/{}/frame".format(prefix, device_id)
    client_id = os.environ.get("STEMLAB_FPGA_SUBSCRIBER_ID", "stemlab-fpga-subscriber")

    client_kwargs = {"client_id": client_id}
    callback_api = getattr(mqtt, "CallbackAPIVersion", None)
    if callback_api is not None:
        client_kwargs["callback_api_version"] = callback_api.VERSION1
    client = mqtt.Client(**client_kwargs)
    username = os.environ.get("STEMLAB_FPGA_BROKER_USERNAME")
    password = os.environ.get("STEMLAB_FPGA_BROKER_PASSWORD")
    if username or password:
        client.username_pw_set(username, password)

    def on_connect(connected_client, userdata, flags, rc):
        if rc != 0:
            logger.error("MQTT connection failed: %s", rc)
            return
        connected_client.subscribe(topic)
        logger.info("Subscribed to %s", topic)

    def on_message(connected_client, userdata, message):
        try:
            header, pixels = decode_frame(message.payload)
        except ValueError as exc:
            logger.error("Invalid frame on %s: %s", message.topic, exc)
            return
        peak_pixel = int(pixels.argmax())
        logger.info(
            "sequence=%d peak_pixel=%d peak_value=%d",
            header.sequence,
            peak_pixel,
            int(pixels[peak_pixel]),
        )

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(host, port, keepalive=60)
    client.loop_forever()


if __name__ == "__main__":
    main()
