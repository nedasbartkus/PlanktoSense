"""MQTT frame and retained status publisher."""

import json
import logging
from typing import Any, Dict

import paho.mqtt.client as mqtt

from .protocol import encode_frame


logger = logging.getLogger(__name__)


class MqttPublisher:
    """Publish frames and status, relying on Paho's automatic reconnect loop."""

    def __init__(self, config: Dict[str, Any]) -> None:
        self.config = config
        self.frame_topic = "{}/{}/frame".format(
            config["topic_prefix"].strip("/"), config["device_id"]
        )
        self.status_topic = "{}/{}/status".format(
            config["topic_prefix"].strip("/"), config["device_id"]
        )
        client_kwargs = {
            "client_id": config["client_id"],
            "clean_session": True,
        }
        callback_api = getattr(mqtt, "CallbackAPIVersion", None)
        if callback_api is not None:
            client_kwargs["callback_api_version"] = callback_api.VERSION1
        self.client = mqtt.Client(**client_kwargs)
        if config["username"] or config["password"]:
            self.client.username_pw_set(config["username"], config["password"])
        self.client.will_set(
            self.status_topic,
            payload=json.dumps({"online": False}),
            qos=config["qos"],
            retain=True,
        )
        self.client.reconnect_delay_set(min_delay=1, max_delay=60)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self._loop_started = False

    def start(self, host: str, port: int) -> None:
        """Start the network loop; connect and reconnect happen asynchronously."""
        self.client.connect_async(host, port, keepalive=60)
        self.client.loop_start()
        self._loop_started = True

    def _on_connect(self, client: Any, userdata: Any, flags: Any, rc: Any) -> None:
        if rc != 0:
            logger.warning("MQTT connection attempt failed: %s", rc)
            return
        logger.info("Connected to MQTT broker")
        status = json.dumps({"online": True})
        result = client.publish(
            self.status_topic,
            payload=status,
            qos=self.config["qos"],
            retain=True,
        )
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            logger.warning("Could not publish online status: MQTT rc=%s", result.rc)

    def _on_disconnect(self, client: Any, userdata: Any, rc: Any) -> None:
        if rc != 0:
            logger.warning("Disconnected from MQTT broker (rc=%s); reconnecting", rc)
        else:
            logger.info("Disconnected from MQTT broker")

    def publish_frame(
        self, pixels: Any, sequence: int, timestamp: int = None
    ) -> bool:
        payload = encode_frame(pixels, sequence=sequence, timestamp=timestamp)
        result = self.client.publish(
            self.frame_topic,
            payload=payload,
            qos=self.config["qos"],
            retain=False,
        )
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            logger.warning(
                "Frame not sent (MQTT rc=%s); it will not be queued", result.rc
            )
            return False
        return True

    def close(self) -> None:
        """Publish offline status when connected and stop the network loop."""
        try:
            if self.client.is_connected():
                result = self.client.publish(
                    self.status_topic,
                    payload=json.dumps({"online": False}),
                    qos=self.config["qos"],
                    retain=True,
                )
                if result.rc == mqtt.MQTT_ERR_SUCCESS:
                    result.wait_for_publish(timeout=2)
                else:
                    logger.warning(
                        "Could not publish offline status: MQTT rc=%s", result.rc
                    )
                self.client.disconnect()
        finally:
            if self._loop_started:
                self.client.loop_stop()
                self._loop_started = False
