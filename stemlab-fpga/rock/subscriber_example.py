"""Subscribe to stemlab-fpga frames and print the peak pixel and sequence.

This decoder intentionally duplicates the fixed 16-byte protocol used by
stemlab_fpga.protocol so that it can run independently on the Rock 5B.
Keep both implementations in sync with docs/architecture.md.
"""

import logging
import os
import struct
from typing import NamedTuple, Tuple

import numpy as np
import paho.mqtt.client as mqtt


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

MAGIC = b"SPEC"
PROTOCOL_VERSION = 1
HEADER_FORMAT = "<4sBBHII"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)


class FrameHeader(NamedTuple):
    version: int
    flags: int
    n_pixels: int
    sequence: int
    timestamp: int


def decode_frame(payload: bytes) -> Tuple[FrameHeader, np.ndarray]:
    if len(payload) < HEADER_SIZE:
        raise ValueError("payload is shorter than the frame header")
    magic, version, flags, n_pixels, sequence, timestamp = struct.unpack_from(
        HEADER_FORMAT, payload
    )
    if magic != MAGIC:
        raise ValueError("invalid frame magic")
    if version != PROTOCOL_VERSION:
        raise ValueError("unsupported frame protocol version: {}".format(version))
    expected_size = HEADER_SIZE + 2 * n_pixels
    if n_pixels == 0 or len(payload) != expected_size:
        raise ValueError(
            "invalid frame length: expected {}, got {}".format(
                expected_size, len(payload)
            )
        )
    header = FrameHeader(version, flags, n_pixels, sequence, timestamp)
    pixels = np.frombuffer(
        payload, dtype="<u2", count=n_pixels, offset=HEADER_SIZE
    )
    return header, pixels.copy()


def main() -> None:
    host = os.environ.get("STEMLAB_FPGA_BROKER_HOST", "localhost")
    port = int(os.environ.get("STEMLAB_FPGA_BROKER_PORT", "1883"))
    prefix = os.environ.get("STEMLAB_FPGA_TOPIC_PREFIX", "stemlab-fpga").strip("/")
    device_id = os.environ.get("STEMLAB_FPGA_DEVICE_ID", "demo")
    topic = "{}/{}/frame".format(prefix, device_id)
    client_id = os.environ.get(
        "STEMLAB_FPGA_SUBSCRIBER_ID", "stemlab-fpga-subscriber"
    )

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
