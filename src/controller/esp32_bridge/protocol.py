# SPDX-License-Identifier: GPL-3.0-or-later
"""ESP32-S3 serial protocol: parse telemetry lines, validate outgoing commands.

Telemetry (one JSON object per line, 115200 8N1)::

    {"led_ch":0,"mode":1,"hz":2.0,"ain":[v0,v1,v2,v3],
     "p_ic2":{"ok":true,"psi":..,"pa":..,"c":..},
     "p_ic3":{"ok":true,"psi":..,"pa":..,"c":..},
     "sal":{"ok":true,"ec":..,"temp":..,"sal":..,"tds":..}}

Commands (ASCII, newline-terminated)::

    STOP
    POLL
    LED_V <ch 0..2> <volts>
    WAVE <ch 0..2> <off|blink|square|sine> <freqHz> <minV> <maxV>

No I/O here, so it is unit-testable without hardware.
"""

import json
import math
import re
from typing import Any

# Bare NaN / Infinity tokens as printf/Arduino emit them (nan, -nan, inf, -inf, NaN, Infinity),
# when they stand where a JSON value would. Not inside strings: telemetry has no string values.
_NONFINITE = re.compile(r"(?<=[:\[,])\s*[-+]?(?:nan|inf(?:inity)?)\s*(?=[,\]}])", re.IGNORECASE)

TELEMETRY_KEYS = ("led_ch", "mode", "hz", "ain", "p_ic2", "p_ic3", "sal")

WAVE_MODES = ("off", "blink", "square", "sine")


class ProtocolError(ValueError):
    """A line or command that does not follow the protocol."""


def _null_nonfinite(value: Any) -> Any:
    """Replace NaN/±inf floats with None, so the output is strict JSON."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _null_nonfinite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_null_nonfinite(v) for v in value]
    return value


def parse_telemetry(line: str) -> dict[str, Any]:
    """Parse one telemetry line. Non-finite numbers become ``null``.

    Raises ProtocolError for anything that is not a JSON object with the telemetry keys
    (boot banners, debug prints, half lines after a reconnect).
    """
    text = line.strip()
    if not text.startswith("{"):
        raise ProtocolError("not a JSON object")
    try:
        data = json.loads(text)  # accepts NaN/Infinity/-Infinity
    except json.JSONDecodeError:
        try:
            data = json.loads(_NONFINITE.sub("null", text))  # lowercase nan/inf
        except json.JSONDecodeError as exc:
            raise ProtocolError(f"malformed JSON: {exc.msg} at col {exc.colno}") from None
    if not isinstance(data, dict):
        raise ProtocolError("not a JSON object")
    missing = [k for k in TELEMETRY_KEYS if k not in data]
    if missing:
        raise ProtocolError(f"missing keys: {', '.join(missing)}")
    if not isinstance(data["ain"], list):
        raise ProtocolError("ain is not a list")
    for key in ("p_ic2", "p_ic3", "sal"):
        if not isinstance(data[key], dict):
            raise ProtocolError(f"{key} is not an object")
    cleaned: dict[str, Any] = _null_nonfinite(data)
    return cleaned


def _channel(token: str) -> int:
    if token not in ("0", "1", "2"):
        raise ProtocolError(f"channel must be 0, 1 or 2, got {token!r}")
    return int(token)


def _number(token: str, what: str) -> float:
    try:
        value = float(token)
    except ValueError:
        raise ProtocolError(f"{what} is not a number: {token!r}") from None
    if not math.isfinite(value):
        raise ProtocolError(f"{what} must be finite")
    return value


def normalize_command(text: str) -> str:
    """Validate a command and return the line to send (without the newline).

    Case-insensitive verbs and modes, any whitespace between fields.
    """
    parts = text.strip().split()
    if not parts:
        raise ProtocolError("empty command")
    verb, args = parts[0].upper(), parts[1:]

    if verb in ("STOP", "POLL"):
        if args:
            raise ProtocolError(f"{verb} takes no arguments")
        return verb

    if verb == "LED_V":
        if len(args) != 2:
            raise ProtocolError("usage: LED_V <ch 0..2> <volts>")
        ch = _channel(args[0])
        volts = _number(args[1], "volts")
        if volts < 0:
            raise ProtocolError("volts must be >= 0")
        return f"LED_V {ch} {args[1]}"

    if verb == "WAVE":
        if len(args) != 5:
            raise ProtocolError(
                "usage: WAVE <ch 0..2> <off|blink|square|sine> <freqHz> <minV> <maxV>"
            )
        ch = _channel(args[0])
        mode = args[1].lower()
        if mode not in WAVE_MODES:
            raise ProtocolError(f"mode must be one of {', '.join(WAVE_MODES)}")
        freq = _number(args[2], "freqHz")
        lo = _number(args[3], "minV")
        hi = _number(args[4], "maxV")
        if freq < 0 or lo < 0 or hi < 0:
            raise ProtocolError("freqHz, minV and maxV must be >= 0")
        if lo > hi:
            raise ProtocolError("minV must be <= maxV")
        return f"WAVE {ch} {mode} {args[2]} {args[3]} {args[4]}"

    raise ProtocolError(f"unknown command {parts[0]!r} (STOP, POLL, LED_V, WAVE)")
