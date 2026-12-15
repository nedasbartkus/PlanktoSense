"""MQTT frame and retained status publisher."""

import json
import logging
from typing import Any, Dict, Optional

import paho.mqtt.client as mqtt

from .led_control import LP5814
from .protocol import encode_frame


logger = logging.getLogger(__name__)


class MqttPublisher:
    """Publish frames and status, relying on Paho's automatic reconnect loop."""

    def __init__(self, config: Dict[str, Any], light_controller: Optional[LP5814] = None) -> None:
        self.config = config
        self.light_controller = light_controller
        self.frame_topic = "{}/{}/frame".format(
            config["topic_prefix"].strip("/"), config["device_id"]
        )
        self.status_topic = "{}/{}/status".format(
            config["topic_prefix"].strip("/"), config["device_id"]
        )
        self.light_command_topic = "actuator/stemlab-fpga/{}/light".format(config["device_id"])
        self.light_ack_topic = "status/stemlab-fpga/{}/light".format(config["device_id"])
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
        self.client.on_message = self._on_message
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
        result, _ = client.subscribe(self.light_command_topic, qos=1)
        if result != mqtt.MQTT_ERR_SUCCESS:
            logger.error("Could not subscribe to %s: MQTT rc=%s", self.light_command_topic, result)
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
            if self.light_controller is not None:
                try:
                    self.light_controller.select_channel(0)
                except OSError:
                    logger.exception("Could not switch LP5814 outputs off after MQTT disconnect")
        else:
            logger.info("Disconnected from MQTT broker")

    def _on_message(self, client: Any, userdata: Any, message: Any) -> None:
        if message.topic != self.light_command_topic:
            return
        response: Dict[str, Any]
        request_id: Any = None
        channel: Any = None
        try:
            command = json.loads(message.payload.decode("utf-8"))
            if not isinstance(command, dict):
                raise ValueError("command must be a JSON object")
            request_id = command.get("request_id")
            channel = command.get("light_channel")
            if not isinstance(request_id, str) or not request_id:
                raise ValueError("request_id must be a non-empty string")
            if isinstance(channel, bool) or not isinstance(channel, int) or not 0 <= channel <= 4:
                raise ValueError("light_channel must be an integer in range 0..4")
            if self.light_controller is None:
                raise RuntimeError("LP5814 control is disabled")
            self.light_controller.select_channel(channel)
            response = {"request_id": request_id, "ok": True, "light_channel": channel}
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RuntimeError, OSError) as exc:
            response = {
                "request_id": request_id,
                "ok": False,
                "light_channel": channel,
                "error": str(exc),
            }
            logger.warning("LED command failed: %s", exc)

        result = client.publish(
            self.light_ack_topic,
            payload=json.dumps(response),
            qos=1,
            retain=False,
        )
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            logger.warning("Could not acknowledge LED command: MQTT rc=%s", result.rc)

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
            if self.light_controller is not None:
                self.light_controller.select_channel(0)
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
