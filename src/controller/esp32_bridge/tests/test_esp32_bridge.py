# SPDX-License-Identifier: GPL-3.0-or-later
import json
from typing import Any

import pytest

from esp32_bridge.main import Bridge, Config
from esp32_bridge.protocol import ProtocolError, normalize_command, parse_telemetry

GOOD = (
    '{"led_ch":1,"mode":2,"hz":5.0,"ain":[0.1,0.2,0.3,0.4],'
    '"p_ic2":{"ok":true,"psi":14.7,"pa":101325.0,"c":21.5},'
    '"p_ic3":{"ok":false,"psi":NaN,"pa":nan,"c":-inf},'
    '"sal":{"ok":true,"ec":1234.5,"temp":20.1,"sal":35,"tds":600}}'
)


def test_parse_good_line_nulls_nonfinite() -> None:
    data = parse_telemetry(GOOD + "\r\n")
    assert data["led_ch"] == 1 and data["ain"] == [0.1, 0.2, 0.3, 0.4]
    assert data["p_ic3"] == {"ok": False, "psi": None, "pa": None, "c": None}
    json.dumps(data, allow_nan=False)  # strict JSON


@pytest.mark.parametrize(
    "line",
    [
        "",
        "ESP-ROM:esp32s3-20210327",
        '{"led_ch":1',
        "[1,2]",
        '{"led_ch":0}',
        "{\x00\xff}",
        GOOD.replace('"ain":[0.1,0.2,0.3,0.4]', '"ain":5'),
    ],
)
def test_parse_rejects_garbage(line: str) -> None:
    with pytest.raises(ProtocolError):
        parse_telemetry(line)


@pytest.mark.parametrize(
    ("cmd", "sent"),
    [
        ("stop", "STOP"),
        (" POLL ", "POLL"),
        ("led_v 2 1.25", "LED_V 2 1.25"),
        ("WAVE 0 Sine 10 0.5 2.5", "WAVE 0 sine 10 0.5 2.5"),
        ("wave 1 off 0 0 0", "WAVE 1 off 0 0 0"),
    ],
)
def test_commands_ok(cmd: str, sent: str) -> None:
    assert normalize_command(cmd) == sent


@pytest.mark.parametrize(
    "cmd",
    [
        "",
        "RESET",
        "STOP now",
        "LED_V 3 1",
        "LED_V 0",
        "LED_V 0 x",
        "LED_V 0 -1",
        "LED_V 0 nan",
        "WAVE 0 saw 1 0 1",
        "WAVE 0 sine 1 2 1",
        "WAVE 0 sine 1 0",
    ],
)
def test_commands_rejected(cmd: str) -> None:
    with pytest.raises(ProtocolError):
        normalize_command(cmd)


class FakeSerial:
    def __init__(self, is_open: bool = True) -> None:
        self.is_open = is_open
        self.written: list[str] = []

    def write_line(self, line: str) -> None:
        self.written.append(line)

    def close(self) -> None:
        self.is_open = False


def outbox(bridge: Bridge) -> list[tuple[str, dict[str, Any]]]:
    return [(t, json.loads(p)) for t, p, _ in bridge.outbox]


def test_handle_line_routes_telemetry_and_logs() -> None:
    bridge = Bridge(Config({}), FakeSerial())  # type: ignore[arg-type]
    bridge.handle_line(GOOD.encode() + b"\r")
    bridge.handle_line(b"boot: hello")
    bridge.handle_line(b"\r")
    (t1, p1), (t2, p2) = outbox(bridge)
    assert t1 == "lab/esp32s3/telemetry" and p1["hz"] == 5.0 and "ts" in p1
    assert t2 == "lab/esp32s3/log" and p2["line"] == "boot: hello"


async def test_send_command_forwards_and_reports() -> None:
    fake = FakeSerial()
    bridge = Bridge(Config({"ESP32_TOPIC_PREFIX": "x/y"}), fake)  # type: ignore[arg-type]
    await bridge.send_command("led_v 1 0.8")
    await bridge.send_command("FIRE")
    assert fake.written == ["LED_V 1 0.8"]
    (t1, r1), (_, r2) = outbox(bridge)
    assert t1 == "x/y/cmd_result" and r1["ok"] and r1["sent"] == "LED_V 1 0.8"
    assert not r2["ok"] and "unknown command" in r2["error"]


async def test_send_command_when_serial_closed() -> None:
    bridge = Bridge(Config({}), FakeSerial(is_open=False))  # type: ignore[arg-type]
    await bridge.send_command("POLL")
    [(_, r)] = outbox(bridge)
    assert not r["ok"] and "not open" in r["error"]
