# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``Service`` base class: one process per device, talking MQTT v5 via aiomqtt.

It keeps upstream PlanktoScope conventions (``controller/*/main.py``):

* commands arrive on ``<command_family>/<name>`` as ``{"action": ..., ...}``,
* replies use MQTT v5 request/response (ResponseTopic + CorrelationData), with
  the ``{"result": ...}`` / ``{"error": {"message": ...}}`` shape of
  ``lib/mqtt.js``'s ``procedure()`` (``request()`` unwraps ``result``),
* state is published retained on ``status/<name>``,

and adds ``health/<name>`` (Last Will), ``data/<name>``, reconnects,
action dispatch to ``handle_<action>()`` methods, schema validation and
graceful shutdown on SIGTERM.
"""

import asyncio
import datetime as dt
import json
import os
import signal
import socket
from collections.abc import Awaitable, Callable, Coroutine
from enum import StrEnum
from typing import Any, ClassVar

import aiomqtt
from loguru import logger
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from .contract import Contract
from .hal import SensorHAL

Handler = Callable[[dict[str, Any]], Awaitable[Any]]


class ServiceState(StrEnum):
    """Status enum for new PlanktoSense services (``status/<name>``)."""

    IDLE = "idle"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    ERROR = "error"


def utc_now_iso() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def env_flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class CommandError(Exception):
    """Raise from a handler to send ``{"error": {"message": ...}}`` back."""


class Service:
    #: Device name; used in every topic (``status/<name>``, ``health/<name>``, ...).
    name: ClassVar[str] = ""
    #: ``actuator`` (moves/emits) or ``sensor`` (measures).
    command_family: ClassVar[str] = "actuator"
    #: Additional topics treated as command topics (e.g. upstream's bare ``light``).
    extra_command_topics: ClassVar[tuple[str, ...]] = ()
    #: Non-command subscriptions, delivered to ``handle_message()``.
    subscriptions: ClassVar[tuple[str, ...]] = ()
    #: Sub-topics published under ``data/<name>``; ``""`` means ``data/<name>`` itself.
    data_subtopics: ClassVar[tuple[str, ...]] = ()

    def __init__(self, hal: Any = None) -> None:
        if not self.name:
            raise TypeError(f"{type(self).__name__} must set `name`")
        self.hal = hal
        self.client: aiomqtt.Client | None = None
        self.mqtt_host = (
            os.environ.get("MQTT_HOST") or os.environ.get("MQTT_HOSTNAME") or "mosquitto"
        )
        self.mqtt_port = int(os.environ.get("MQTT_PORT", "1883"))
        self.validate_outgoing = env_flag("VALIDATE_OUTGOING")
        self.last_status: dict[str, Any] | None = None
        self._seq: dict[str, int] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._stopping = asyncio.Event()
        self._contract: Contract | None = None

    # ------------------------------------------------------------------ topics

    @property
    def command_topic(self) -> str:
        return f"{self.command_family}/{self.name}"

    @property
    def command_topics(self) -> tuple[str, ...]:
        return (self.command_topic, *self.extra_command_topics)

    @property
    def status_topic(self) -> str:
        return f"status/{self.name}"

    @property
    def health_topic(self) -> str:
        return f"health/{self.name}"

    def data_topic(self, subtopic: str = "") -> str:
        return f"data/{self.name}/{subtopic}" if subtopic else f"data/{self.name}"

    @property
    def contract(self) -> Contract:
        if self._contract is None:
            self._contract = Contract.load()
        return self._contract

    # --------------------------------------------------------------- lifecycle
    # Override these in subclasses; they are no-ops by default.

    async def on_startup(self) -> None:
        """Called once before the first connection (read config, open HAL...)."""

    async def on_connected(self) -> None:
        """Called after every (re)connection, once subscriptions are in place."""

    async def on_shutdown(self) -> None:
        """Called once on SIGTERM/SIGINT while still connected (stop motors...)."""

    async def handle_message(self, topic: str, payload: Any) -> None:
        """Called for messages on ``subscriptions`` (not command topics)."""

    # ---------------------------------------------------------------- commands

    async def handle_status(self, payload: dict[str, Any]) -> Any:
        """Default ``{"action": "status"}``: return the last published status."""
        return self.last_status or {}

    def handler_for(self, action: str) -> Handler | None:
        handler = getattr(self, "handle_" + action.replace("-", "_"), None)
        return handler if callable(handler) else None

    async def dispatch(self, topic: str, payload: Any) -> dict[str, Any]:
        """Validate a command, run ``handle_<action>()`` and build the reply.

        Usable without a broker, which is what the service tests do.
        """
        if not isinstance(payload, dict):
            return error_reply("payload must be a JSON object")
        if errors := self.contract.errors(topic, payload):
            return error_reply("invalid payload: " + "; ".join(errors))
        action = payload.get("action")
        if not isinstance(action, str):
            return error_reply("missing 'action'")
        handler = self.handler_for(action)
        if handler is None:
            return error_reply(f"unknown action {action!r} on {topic}")
        try:
            result = await handler(payload)
        except NotImplementedError as e:
            logger.warning(f"{topic} {action}: not implemented: {e}")
            return error_reply(f"not implemented: {e}")
        except (CommandError, ValueError, KeyError, TypeError) as e:
            logger.warning(f"{topic} {action}: {e!r}")
            return error_reply(str(e))
        return {"result": {} if result is None else result}

    # ---------------------------------------------------------------- publish

    async def publish(
        self, topic: str, payload: Any, *, qos: int = 0, retain: bool = False, raw: bool = False
    ) -> None:
        """Publish JSON (or a raw string with ``raw=True``). Dropped while offline."""
        if self.validate_outgoing and not raw:
            if errors := self.contract.errors(topic, payload):
                logger.error(f"outgoing {topic} violates contract: {errors}")
        if self.client is None:
            logger.debug(f"offline, dropping {topic}")
            return
        data = payload if raw else json.dumps(payload)
        try:
            await self.client.publish(topic, data, qos=qos, retain=retain)
        except aiomqtt.MqttError as e:
            logger.warning(f"publish to {topic} failed: {e}")

    async def publish_status(
        self, state: ServiceState | str, detail: str | None = None, **extra: Any
    ) -> None:
        """New-style status: ``{"status": <enum>, "detail"?: str, ...}``, retained."""
        payload: dict[str, Any] = {"status": str(ServiceState(state)), **extra}
        if detail is not None:
            payload["detail"] = detail
        await self.publish_legacy_status(payload)

    async def publish_legacy_status(self, payload: dict[str, Any]) -> None:
        """Upstream-shaped status (e.g. ``{"status": "Done"}``), retained."""
        self.last_status = payload
        await self.publish(self.status_topic, payload, qos=1, retain=True)

    async def publish_data(
        self, values: dict[str, Any], unit: dict[str, str], subtopic: str = ""
    ) -> None:
        """Measurement envelope ``{"t", "values", "unit", "seq"}`` on ``data/<name>[/sub]``."""
        topic = self.data_topic(subtopic)
        seq = self._seq.get(topic, 0)
        self._seq[topic] = seq + 1
        await self.publish(topic, {"t": utc_now_iso(), "values": values, "unit": unit, "seq": seq})

    async def _publish_health(self, state: str) -> None:
        await self.publish(self.health_topic, state, qos=1, retain=True, raw=True)

    # ------------------------------------------------------------------ tasks

    def spawn(self, coro: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        """Run a background task that survives reconnects; cancelled on shutdown."""
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.opt(exception=exc).error(f"background task failed: {exc!r}")

    # -------------------------------------------------------------- MQTT loop

    async def _on_command(self, message: aiomqtt.Message) -> None:
        topic = message.topic.value
        try:
            payload = json.loads(bytes(message.payload).decode("utf-8"))  # type: ignore[arg-type]
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            reply = error_reply(f"invalid JSON: {e}")
        else:
            logger.info(f"{topic} <- {payload}")
            reply = await self.dispatch(topic, payload)
        await self._reply(message, reply)

    async def _reply(self, message: aiomqtt.Message, reply: dict[str, Any]) -> None:
        response_topic = getattr(message.properties, "ResponseTopic", None)
        if not response_topic or self.client is None:
            return
        properties = Properties(PacketTypes.PUBLISH)
        if (correlation := getattr(message.properties, "CorrelationData", None)) is not None:
            properties.CorrelationData = correlation
        try:
            await self.client.publish(
                response_topic, json.dumps(reply), qos=1, retain=False, properties=properties
            )
        except aiomqtt.MqttError as e:
            logger.warning(f"reply to {response_topic} failed: {e}")

    async def _on_any(self, message: aiomqtt.Message) -> None:
        try:
            if any(message.topic.matches(t) for t in self.command_topics):
                await self._on_command(message)
            else:
                raw = bytes(message.payload)  # type: ignore[arg-type]
                try:
                    payload: Any = json.loads(raw)
                except ValueError:
                    payload = raw.decode("utf-8", errors="replace")
                await self.handle_message(message.topic.value, payload)
        except Exception:
            logger.exception(f"error handling message on {message.topic.value}")

    async def _session(self, client: aiomqtt.Client) -> None:
        self.client = client
        await self._publish_health("online")
        for topic in (*self.command_topics, *self.subscriptions):
            await client.subscribe(topic, qos=1)
        logger.success(f"{self.name} connected to {self.mqtt_host}:{self.mqtt_port}")
        await self.on_connected()
        async for message in client.messages:
            # One task per message, like upstream: a long "move" must not block "stop".
            self.spawn(self._on_any(message))

    async def _connect_forever(self) -> None:
        delay = 1.0
        while True:
            client = aiomqtt.Client(
                hostname=self.mqtt_host,
                port=self.mqtt_port,
                identifier=f"planktosense-{self.name}-{socket.gethostname()}",
                protocol=aiomqtt.ProtocolVersion.V5,
                will=aiomqtt.Will(self.health_topic, "offline", qos=1, retain=True),
            )
            try:
                async with client:
                    delay = 1.0
                    await self._session(client)
            except aiomqtt.MqttError as e:
                logger.warning(f"MQTT connection lost ({e}); retrying in {delay:.0f}s")
            finally:
                self.client = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def main(self) -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self._stopping.set)

        if self.hal is not None and hasattr(self.hal, "open"):
            await asyncio.to_thread(self.hal.open)
        await self.on_startup()

        connection = asyncio.create_task(self._connect_forever())
        stop = asyncio.create_task(self._stopping.wait())
        await asyncio.wait({connection, stop}, return_when=asyncio.FIRST_COMPLETED)

        failure = None
        if connection.done() and not connection.cancelled():
            failure = connection.exception()
        logger.info(f"{self.name} shutting down")
        try:
            await asyncio.wait_for(self.on_shutdown(), timeout=10)
        except Exception:
            logger.exception("on_shutdown failed")
        await self._publish_health("offline")
        for task in (connection, stop, *self._tasks):
            task.cancel()
        await asyncio.gather(connection, stop, *self._tasks, return_exceptions=True)
        if self.hal is not None and hasattr(self.hal, "close"):
            await asyncio.to_thread(self.hal.close)
        if failure is not None:
            raise failure

    def run(self) -> None:
        asyncio.run(self.main())


def error_reply(message: str) -> dict[str, Any]:
    return {"error": {"message": message}}


class SensorService(Service):
    """Base for measuring devices: ``sensor/<name>`` commands + ``data/<name>``.

    Generic acquisition loop: on ``start`` (or at boot with ``AUTOSTART=1``),
    call ``hal.read()`` every ``SAMPLE_INTERVAL`` seconds and publish the values.
    """

    command_family = "sensor"
    data_subtopics = ("",)
    #: Unit for every key returned by ``hal.read()``.
    units: ClassVar[dict[str, str]] = {}
    #: Default seconds between samples; overridable with ``SAMPLE_INTERVAL``.
    default_sample_interval: ClassVar[float] = 1.0

    hal: SensorHAL

    def __init__(self, hal: SensorHAL) -> None:
        super().__init__(hal)
        self.sample_interval = float(
            os.environ.get("SAMPLE_INTERVAL", self.default_sample_interval)
        )
        self._acquisition: asyncio.Task[None] | None = None
        self._autostarted = False

    @property
    def running(self) -> bool:
        return self._acquisition is not None and not self._acquisition.done()

    async def on_connected(self) -> None:
        if self.last_status is None:
            await self.publish_status(ServiceState.IDLE)
        else:
            # Re-assert the retained status after a broker restart.
            await self.publish_legacy_status(self.last_status)
        if not self._autostarted and env_flag("AUTOSTART"):
            self._autostarted = True
            await self.handle_start({})

    async def on_shutdown(self) -> None:
        await self.handle_stop({})

    async def acquire_once(self) -> None:
        """One acquisition step. Override for devices that do not fit ``read()``."""
        values = await asyncio.to_thread(self.hal.read)
        await self.publish_data(values, {k: self.units[k] for k in values if k in self.units})

    async def _acquire_loop(self) -> None:
        try:
            while True:
                await self.acquire_once()
                await asyncio.sleep(self.sample_interval)
        except NotImplementedError as e:
            await self.publish_status(ServiceState.ERROR, f"not implemented: {e}")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.exception("acquisition failed")
            await self.publish_status(ServiceState.ERROR, repr(e))

    async def handle_start(self, payload: dict[str, Any]) -> Any:
        if self.running:
            return self.last_status
        await self.publish_status(ServiceState.STARTING)
        self._acquisition = self.spawn(self._acquire_loop())
        await self.publish_status(ServiceState.RUNNING)
        return self.last_status

    async def handle_stop(self, payload: dict[str, Any]) -> Any:
        if not self.running:
            return self.last_status
        await self.publish_status(ServiceState.STOPPING)
        assert self._acquisition is not None
        self._acquisition.cancel()
        try:
            await self._acquisition
        except asyncio.CancelledError:
            pass
        self._acquisition = None
        await self.publish_status(ServiceState.IDLE)
        return self.last_status

    async def handle_calibrate(self, payload: dict[str, Any]) -> Any:
        params = {k: v for k, v in payload.items() if k != "action"}
        return await asyncio.to_thread(self.hal.calibrate, params)

    async def handle_get_configuration(self, payload: dict[str, Any]) -> Any:
        config = await asyncio.to_thread(self.hal.get_configuration)
        return {"sample_interval": self.sample_interval, **config}

    async def handle_set_configuration(self, payload: dict[str, Any]) -> Any:
        config = {k: v for k, v in payload.items() if k != "action"}
        if "sample_interval" in config:
            interval = float(config.pop("sample_interval"))
            if interval <= 0:
                raise ValueError("sample_interval must be > 0")
            self.sample_interval = interval
        if config:
            await asyncio.to_thread(self.hal.set_configuration, config)
        return await self.handle_get_configuration({})
