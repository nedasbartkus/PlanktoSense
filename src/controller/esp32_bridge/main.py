# SPDX-License-Identifier: GPL-3.0-or-later
"""UART <-> MQTT bridge for the ESP32-S3 controller board.

* Reads newline-delimited JSON telemetry from the serial port and publishes each valid line to
  ``ESP32_TELEMETRY_TOPIC`` (non-finite numbers become null, ``ts`` = receive time, UTC).
* Lines that are not telemetry (boot banner, debug prints, command replies) go to
  ``ESP32_LOG_TOPIC`` as ``{"ts", "line", "error"}``; they never crash the bridge.
* Forwards plain-text commands from ``ESP32_CMD_TOPIC`` to the serial port after checking them
  (``protocol.normalize_command``); the outcome goes to ``ESP32_CMD_RESULT_TOPIC``.
* Retained ``ESP32_STATUS_TOPIC``: ``{"online", "serial", "port", "ts"}``; Last Will = offline.
* Reopens the serial port and reconnects to the broker on its own, with backoff.

Standalone on purpose: it uses its own lab/esp32s3/* topics and ASCII commands, not the
``planktosense_common.Service`` actuator/status conventions. aiomqtt like the other services.

Environment (defaults in brackets):
  ESP32_SERIAL_PORT [/dev/ttyACM0]   ESP32_BAUDRATE [115200]
  MQTT_HOST [localhost]   MQTT_PORT [1883]
  ESP32_TOPIC_PREFIX [lab/esp32s3]  -> <prefix>/telemetry, /cmd, /cmd_result, /log, /status
  ESP32_TELEMETRY_TOPIC, ESP32_CMD_TOPIC, ESP32_CMD_RESULT_TOPIC, ESP32_LOG_TOPIC,
  ESP32_STATUS_TOPIC  (override one topic each)
  ESP32_BUFFER [200]  telemetry messages kept while the broker is unreachable (oldest dropped)

Run: ``python -m esp32_bridge.main`` (in the controller image / ``uv run`` from controller/).
"""

import asyncio
import collections
import datetime as dt
import json
import os
import signal
import socket
import time
from typing import Any

import aiomqtt
from loguru import logger

from esp32_bridge.protocol import ProtocolError, normalize_command, parse_telemetry

MAX_LINE = 4096  # bytes; a longer "line" is noise (wrong baud rate, binary output)


def utc_now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Config:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        env = dict(os.environ if env is None else env)
        self.port = env.get("ESP32_SERIAL_PORT", "/dev/ttyACM0")
        self.baudrate = int(env.get("ESP32_BAUDRATE", "115200"))
        self.mqtt_host = env.get("MQTT_HOST", "localhost")
        self.mqtt_port = int(env.get("MQTT_PORT", "1883"))
        prefix = env.get("ESP32_TOPIC_PREFIX", "lab/esp32s3").rstrip("/")
        self.telemetry_topic = env.get("ESP32_TELEMETRY_TOPIC", f"{prefix}/telemetry")
        self.cmd_topic = env.get("ESP32_CMD_TOPIC", f"{prefix}/cmd")
        self.cmd_result_topic = env.get("ESP32_CMD_RESULT_TOPIC", f"{prefix}/cmd_result")
        self.log_topic = env.get("ESP32_LOG_TOPIC", f"{prefix}/log")
        self.status_topic = env.get("ESP32_STATUS_TOPIC", f"{prefix}/status")
        self.buffer = int(env.get("ESP32_BUFFER", "200"))


class SerialPort:
    """pyserial wrapper: blocking calls, run in threads by the bridge."""

    def __init__(self, port: str, baudrate: int) -> None:
        self.port = port
        self.baudrate = baudrate
        self._ser: Any = None
        self._pending = b""

    @property
    def is_open(self) -> bool:
        return self._ser is not None

    def open(self) -> None:
        import serial  # type: ignore[import-untyped]  # hardware dependency group

        # exclusive=True: flock() the port, so a second bridge or a terminal program fails
        # loudly here instead of both reading half the lines.
        self._ser = serial.Serial(
            self.port,
            self.baudrate,
            bytesize=8,
            parity="N",
            stopbits=1,
            timeout=0.5,
            write_timeout=1.0,
            exclusive=True,
        )
        self._ser.reset_input_buffer()  # drop a stale half line
        self._pending = b""

    def close(self) -> None:
        ser, self._ser = self._ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:  # noqa: BLE001 - the port may already be gone (USB unplug)
                pass

    def read_lines(self) -> list[bytes]:
        """Wait up to the read timeout; return the complete lines received."""
        data = self._ser.read(self._ser.in_waiting or 1)
        if not data:
            return []
        self._pending += data
        *lines, self._pending = self._pending.split(b"\n")
        if len(self._pending) > MAX_LINE:
            logger.warning(f"dropping {len(self._pending)} bytes without newline")
            self._pending = b""
        return lines

    def write_line(self, line: str) -> None:
        self._ser.write(line.encode("ascii") + b"\n")
        self._ser.flush()


class Bridge:
    def __init__(self, cfg: Config, serial_port: SerialPort | None = None) -> None:
        self.cfg = cfg
        self.serial = serial_port or SerialPort(cfg.port, cfg.baudrate)
        self.client: aiomqtt.Client | None = None
        # Outgoing (topic, payload, retain); bounded so a broker outage cannot eat the RAM.
        self.outbox: collections.deque[tuple[str, str, bool]] = collections.deque(maxlen=cfg.buffer)
        self.outbox_event = asyncio.Event()
        self.write_lock = asyncio.Lock()
        self.stats = collections.Counter[str]()

    # ------------------------------------------------------------------ outgoing queue
    def enqueue(self, topic: str, payload: dict[str, Any], retain: bool = False) -> None:
        self.outbox.append((topic, json.dumps(payload, allow_nan=False), retain))
        self.outbox_event.set()

    def status(self) -> None:
        self.enqueue(
            self.cfg.status_topic,
            {
                "online": True,
                "serial": "open" if self.serial.is_open else "closed",
                "port": self.cfg.port,
                "ts": utc_now(),
            },
            retain=True,
        )

    # ------------------------------------------------------------------ serial side
    def handle_line(self, raw: bytes) -> None:
        line = raw.decode("utf-8", errors="replace").strip("\r\n\x00 ")
        if not line:
            return
        try:
            data = parse_telemetry(line)
        except ProtocolError as exc:
            self.stats["bad_lines"] += 1
            logger.debug(f"non-telemetry line ({exc}): {line[:200]!r}")
            self.enqueue(
                self.cfg.log_topic, {"ts": utc_now(), "line": line[:1000], "error": str(exc)}
            )
            return
        self.stats["telemetry"] += 1
        data["ts"] = utc_now()
        self.enqueue(self.cfg.telemetry_topic, data)

    async def serial_loop(self) -> None:
        delay = 1.0
        while True:
            try:
                await asyncio.to_thread(self.serial.open)
            except Exception as exc:  # noqa: BLE001 - missing device, busy, permissions
                logger.warning(f"cannot open {self.cfg.port}: {exc}; retrying in {delay:.0f}s")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
                continue
            delay = 1.0
            logger.success(f"serial {self.cfg.port} open at {self.cfg.baudrate} 8N1")
            self.status()
            try:
                while True:
                    for raw in await asyncio.to_thread(self.serial.read_lines):
                        self.handle_line(raw)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - SerialException, OSError on unplug
                logger.warning(f"serial {self.cfg.port} failed: {exc}; reopening")
            finally:
                async with self.write_lock:
                    await asyncio.to_thread(self.serial.close)
                self.status()
            await asyncio.sleep(1.0)

    async def send_command(self, text: str) -> None:
        result: dict[str, Any] = {"ts": utc_now(), "cmd": text}
        try:
            line = normalize_command(text)
            result["sent"] = line
            async with self.write_lock:
                if not self.serial.is_open:
                    raise ProtocolError(f"serial {self.cfg.port} not open")
                await asyncio.to_thread(self.serial.write_line, line)
            result["ok"] = True
            self.stats["commands"] += 1
            logger.info(f"-> {line}")
        except ProtocolError as exc:
            result.update(ok=False, error=str(exc))
            logger.warning(f"command {text!r} rejected: {exc}")
        except Exception as exc:  # noqa: BLE001 - write timeout, port vanished
            result.update(ok=False, error=f"serial write failed: {exc}")
            logger.warning(f"command {text!r} failed: {exc}")
        self.enqueue(self.cfg.cmd_result_topic, result)

    # ------------------------------------------------------------------ MQTT side
    async def _publisher(self, client: aiomqtt.Client) -> None:
        while True:
            await self.outbox_event.wait()
            self.outbox_event.clear()
            while self.outbox:
                topic, payload, retain = self.outbox[0]
                await client.publish(topic, payload, qos=0, retain=retain)
                self.outbox.popleft()  # only after a successful publish

    async def _subscriber(self, client: aiomqtt.Client) -> None:
        await client.subscribe(self.cfg.cmd_topic, qos=1)
        async for message in client.messages:
            payload = message.payload
            text = (
                payload.decode("utf-8", "replace") if isinstance(payload, bytes) else str(payload)
            )
            # Several commands in one message: one per line.
            for cmd in filter(None, (c.strip() for c in text.splitlines())):
                await self.send_command(cmd)

    async def mqtt_loop(self) -> None:
        delay = 1.0
        will = json.dumps({"online": False, "serial": "unknown", "port": self.cfg.port})
        while True:
            client = aiomqtt.Client(
                hostname=self.cfg.mqtt_host,
                port=self.cfg.mqtt_port,
                identifier=f"esp32-bridge-{socket.gethostname()}",
                will=aiomqtt.Will(self.cfg.status_topic, will, qos=1, retain=True),
                keepalive=30,
            )
            try:
                async with client:
                    self.client = client
                    delay = 1.0
                    logger.success(
                        f"MQTT {self.cfg.mqtt_host}:{self.cfg.mqtt_port} connected; "
                        f"telemetry -> {self.cfg.telemetry_topic}, commands <- {self.cfg.cmd_topic}"
                    )
                    self.status()
                    async with asyncio.TaskGroup() as tg:
                        tg.create_task(self._publisher(client))
                        tg.create_task(self._subscriber(client))
            except* aiomqtt.MqttError as eg:
                logger.warning(
                    f"MQTT connection lost ({eg.exceptions[0]}); retrying in {delay:.0f}s"
                )
            finally:
                self.client = None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 30.0)

    async def stats_loop(self, every: float = 60.0) -> None:
        last = time.monotonic()
        while True:
            await asyncio.sleep(every)
            now = time.monotonic()
            logger.info(
                f"last {now - last:.0f}s: telemetry={self.stats['telemetry']} "
                f"other_lines={self.stats['bad_lines']} commands={self.stats['commands']} "
                f"serial={'open' if self.serial.is_open else 'closed'} "
                f"mqtt={'up' if self.client else 'down'} queued={len(self.outbox)}"
            )
            self.stats.clear()
            last = now

    async def run(self) -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        tasks = [
            asyncio.create_task(self.serial_loop()),
            asyncio.create_task(self.mqtt_loop()),
            asyncio.create_task(self.stats_loop()),
        ]
        await stop.wait()
        logger.info("shutting down")
        if self.client is not None:  # clean disconnect: no Last Will, so say it ourselves
            try:
                offline = json.dumps(
                    {"online": False, "serial": "closed", "port": self.cfg.port, "ts": utc_now()}
                )
                await asyncio.wait_for(
                    self.client.publish(self.cfg.status_topic, offline, qos=1, retain=True), 2
                )
            except Exception:  # noqa: BLE001
                pass
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.serial.close()


def main() -> None:
    asyncio.run(Bridge(Config()).run())


if __name__ == "__main__":
    main()
