# SPDX-License-Identifier: GPL-3.0-or-later
"""Show ESP32-S3 telemetry live in the terminal. Nothing is stored.

From MQTT (the bridge is running)::

    # on the Rock, inside the bridge container (aiomqtt is installed there):
    docker compose exec esp32-bridge python -m esp32_bridge.view
    # from a laptop, in src/controller:
    uv run python -m esp32_bridge.view --host rock-5b.local

Straight from the serial port (stop the bridge first: it holds the port exclusively)::

    docker compose stop esp32-bridge
    python -m esp32_bridge.view --serial /dev/ttyACM0

``--log`` prints one line per message instead of the live panel (good for piping / grep).
Commands are sent with any MQTT client, e.g.::

    docker compose exec mosquitto mosquitto_pub -t lab/esp32s3/cmd -m POLL
"""

import argparse
import asyncio
import collections
import datetime as dt
import json
import os
import sys
import time
from typing import Any

from esp32_bridge.protocol import ProtocolError, parse_telemetry

CLEAR = "\x1b[H\x1b[2J"
_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
DIM, BOLD, RED, GREEN, RESET = (
    ("\x1b[2m", "\x1b[1m", "\x1b[31m", "\x1b[32m", "\x1b[0m") if _COLOR else ("",) * 5
)


def fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return f"{RED}NaN{RESET}"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def ok(flag: Any) -> str:
    return f"{GREEN}ok{RESET}" if flag else f"{RED}FAIL{RESET}"


class Panel:
    def __init__(self, source: str, log_mode: bool) -> None:
        self.source = source
        self.log_mode = log_mode
        self.last: dict[str, Any] | None = None
        self.last_at = 0.0
        self.arrivals: collections.deque[float] = collections.deque(maxlen=50)
        self.events: collections.deque[str] = collections.deque(maxlen=8)
        self.status = "-"
        self.count = 0

    # ---------------------------------------------------------------- input
    def telemetry(self, data: dict[str, Any]) -> None:
        now = time.monotonic()
        self.last, self.last_at = data, now
        self.arrivals.append(now)
        self.count += 1
        if self.log_mode:
            print(self.one_line(data), flush=True)
        else:
            self.draw()

    def event(self, kind: str, text: str) -> None:
        stamp = dt.datetime.now().strftime("%H:%M:%S")
        self.events.append(f"{DIM}{stamp}{RESET} {kind:<7} {text}")
        if self.log_mode:
            print(f"{stamp} {kind:<7} {text}", flush=True)
        else:
            self.draw()

    # ---------------------------------------------------------------- output
    def rate(self) -> float:
        if len(self.arrivals) < 2:
            return 0.0
        span = self.arrivals[-1] - self.arrivals[0]
        return (len(self.arrivals) - 1) / span if span > 0 else 0.0

    @staticmethod
    def one_line(d: dict[str, Any]) -> str:
        ain = " ".join(fmt(v) for v in d.get("ain", []))
        p2, p3, s = d.get("p_ic2", {}), d.get("p_ic3", {}), d.get("sal", {})
        stamp = d.get("ts") or dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds")
        return (
            f"{stamp} led_ch={d.get('led_ch')} mode={d.get('mode')} hz={fmt(d.get('hz'), 2)} "
            f"ain=[{ain}] ic2={fmt(p2.get('psi'))}psi/{fmt(p2.get('c'), 1)}C "
            f"ic3={fmt(p3.get('psi'))}psi/{fmt(p3.get('c'), 1)}C "
            f"ec={fmt(s.get('ec'), 1)} t={fmt(s.get('temp'), 1)} sal={s.get('sal')} tds={s.get('tds')}"
        )

    def draw(self) -> None:
        out = [f"{BOLD}ESP32-S3 telemetry{RESET}  {DIM}{self.source}  bridge: {self.status}{RESET}"]
        d = self.last
        if d is None:
            out.append("\nwaiting for telemetry ...")
        else:
            age = time.monotonic() - self.last_at
            out.append(
                f"messages {self.count}   rate {self.rate():.2f}/s   last {age:.1f}s ago   "
                f"{DIM}{d.get('ts', '')}{RESET}\n"
            )
            out.append(
                f"  LED       channel {d.get('led_ch')}   mode {d.get('mode')}   "
                f"{fmt(d.get('hz'), 2)} Hz"
            )
            ain = d.get("ain") or []
            out.append("  AIN       " + "   ".join(f"{i}: {fmt(v)} V" for i, v in enumerate(ain)))
            for key, label in (("p_ic2", "Press IC2"), ("p_ic3", "Press IC3")):
                p = d.get(key) or {}
                out.append(
                    f"  {label}  {ok(p.get('ok'))}   {fmt(p.get('psi'))} psi   "
                    f"{fmt(p.get('pa'), 1)} Pa   {fmt(p.get('c'), 2)} °C"
                )
            s = d.get("sal") or {}
            out.append(
                f"  Salinity  {ok(s.get('ok'))}   EC {fmt(s.get('ec'), 1)}   "
                f"{fmt(s.get('temp'), 2)} °C   sal {fmt(s.get('sal'))}   tds {fmt(s.get('tds'))}"
            )
        out.append(f"\n{BOLD}events{RESET} (log lines, command results)")
        if self.events:
            out.extend(f"  {e}" for e in self.events)
        else:
            out.append(f"  {DIM}none{RESET}")
        out.append(f"\n{DIM}Ctrl-C to quit{RESET}")
        sys.stdout.write(CLEAR + "\n".join(out) + "\n")
        sys.stdout.flush()


# -------------------------------------------------------------------- sources
async def from_mqtt(panel: Panel, host: str, port: int, prefix: str) -> None:
    import aiomqtt

    while True:
        try:
            async with aiomqtt.Client(hostname=host, port=port) as client:
                await client.subscribe(f"{prefix}/#")
                panel.event("mqtt", f"connected to {host}:{port}, {prefix}/#")
                async for msg in client.messages:
                    topic = str(msg.topic)
                    raw = (
                        msg.payload.decode("utf-8", "replace")
                        if isinstance(msg.payload, bytes)
                        else str(msg.payload)
                    )
                    try:
                        data = json.loads(raw)
                    except json.JSONDecodeError:
                        data = None
                    if topic.endswith("/telemetry") and isinstance(data, dict):
                        panel.telemetry(data)
                    elif topic.endswith("/status") and isinstance(data, dict):
                        panel.status = (
                            "online" if data.get("online") else "OFFLINE"
                        ) + f", serial {data.get('serial')} ({data.get('port')})"
                        panel.event("status", panel.status)
                    elif topic.endswith("/log") and isinstance(data, dict):
                        panel.event("esp32", repr(data.get("line")))
                    elif topic.endswith("/cmd_result") and isinstance(data, dict):
                        res = "ok" if data.get("ok") else f"{RED}{data.get('error')}{RESET}"
                        panel.event("cmd", f"{data.get('cmd')!r} -> {res}")
                    elif topic.endswith("/cmd"):
                        panel.event("cmd>", raw)
                    else:
                        panel.event("other", f"{topic} {raw[:120]}")
        except aiomqtt.MqttError as exc:
            panel.event("mqtt", f"{RED}{exc}{RESET}; retrying in 2s")
            await asyncio.sleep(2)


def from_serial(panel: Panel, port: str, baudrate: int) -> None:
    import serial  # type: ignore[import-untyped]

    while True:
        try:
            with serial.Serial(port, baudrate, timeout=1, exclusive=True) as ser:
                panel.status = f"direct serial {port} @ {baudrate}"
                panel.event("serial", "opened")
                while True:
                    raw = ser.readline()
                    if not raw:
                        continue
                    line = raw.decode("utf-8", "replace").strip("\r\n\x00 ")
                    if not line:
                        continue
                    try:
                        panel.telemetry(parse_telemetry(line))
                    except ProtocolError as exc:
                        panel.event("esp32", f"{line[:120]!r} {DIM}({exc}){RESET}")
        except serial.SerialException as exc:
            panel.event("serial", f"{RED}{exc}{RESET}; retrying in 2s")
            time.sleep(2)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", "1883")))
    ap.add_argument("--prefix", default=os.environ.get("ESP32_TOPIC_PREFIX", "lab/esp32s3"))
    ap.add_argument("--serial", metavar="DEV", help="read the serial port directly instead of MQTT")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--log", action="store_true", help="one line per message, no live panel")
    args = ap.parse_args()

    try:
        if args.serial:
            panel = Panel(f"serial {args.serial}", args.log)
            from_serial(panel, args.serial, args.baud)
        else:
            panel = Panel(f"mqtt {args.host}:{args.port} {args.prefix}/#", args.log)
            asyncio.run(from_mqtt(panel, args.host, args.port, args.prefix))
    except KeyboardInterrupt:
        print()
    except BrokenPipeError:  # piped into head & co.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


if __name__ == "__main__":
    main()
