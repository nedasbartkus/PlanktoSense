# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""PSF0 v0: binary TCP protocol between the Red Pitaya (server) and the Rock 5B (client).

The single source of truth for both sides: the Rock client (``sources/redpitaya.py``), the fake
server (``fake_redpitaya.py``) and, later, the Red Pitaya ARM program all use this module, so
they cannot drift apart. The specification is ``docs/services/spectrometer-protocol.md``.

Every message (all integers little-endian)::

    magic "PSF0" (4) | version u8 | msg_type u8 | reserved u16 | payload_len u32 | payload | crc32 u32

``crc32`` (zlib / IEEE 802.3) covers the 12-byte header and the payload. The envelope layout is
frozen for all protocol versions; only payload layouts may change with ``version``.
"""

import json
import struct
import zlib
from dataclasses import dataclass
from enum import IntEnum, IntFlag
from typing import Any

import numpy as np
from numpy.typing import NDArray

PROTOCOL_VERSION = 0
MAGIC = b"PSF0"
DEFAULT_PORT = 5555

ENVELOPE = struct.Struct("<4sBBHI")
HEADER_SIZE = ENVELOPE.size  # 12
CRC = struct.Struct("<I")
CRC_SIZE = CRC.size

#: FRAME payload header: frame_counter u32, timestamp_ns u64, integration_time_us u32,
#: aux_monitor u32, settings_id u16, n_pixels u16, light_channel u8, flags u8,
#: pixel_format u8, 5 reserved bytes. 32 bytes, so pixels start 4-byte aligned (offset 44).
FRAME_HEADER = struct.Struct("<IQIIHHBBB5x")
FRAME_HEADER_SIZE = FRAME_HEADER.size  # 32

MAX_PIXELS = 8192
MAX_FRAME_PAYLOAD = FRAME_HEADER_SIZE + 2 * MAX_PIXELS
MAX_JSON_PAYLOAD = 64 * 1024
MAX_HEARTBEAT_PAYLOAD = 64
#: Bound for message types this version does not know (skipped if their CRC is valid).
MAX_UNKNOWN_PAYLOAD = 256 * 1024

HEARTBEAT_INTERVAL_S = 1.0
PEER_TIMEOUT_S = 5.0
COUNTER_MODULO = 1 << 32


class MsgType(IntEnum):
    FRAME = 1  # server -> client: one sensor line
    COMMAND = 2  # client -> server: JSON {"id", "cmd", ...}
    REPLY = 3  # server -> client: JSON {"id", "ok", "error"?, ...}
    INFO = 4  # server -> client: JSON device description, sent first on every connection
    HEARTBEAT = 5  # both directions, empty payload
    FRAME_BATCH = 6  # reserved (not implemented in v0)


class FrameFlags(IntFlag):
    SATURATED = 1  # at least one pixel at ADC full scale
    OVERRUN = 2  # the server dropped frames before this one (its counter still advanced)
    SETTINGS_CHANGING = 4  # integration straddled a settings change; do not use


class PixelFormat(IntEnum):
    UINT16_LE = 0


class ProtocolError(ValueError):
    """Malformed payload (valid envelope + CRC but inconsistent content)."""


@dataclass(frozen=True, slots=True)
class FrameHeader:
    frame_counter: int
    timestamp_ns: int
    integration_time_us: int
    settings_id: int
    n_pixels: int
    light_channel: int = 0
    flags: int = 0
    aux_monitor: int = 0
    pixel_format: int = PixelFormat.UINT16_LE

    def pack(self) -> bytes:
        return FRAME_HEADER.pack(
            self.frame_counter % COUNTER_MODULO,
            self.timestamp_ns,
            self.integration_time_us,
            self.aux_monitor,
            self.settings_id & 0xFFFF,
            self.n_pixels,
            self.light_channel,
            self.flags,
            self.pixel_format,
        )


@dataclass(frozen=True, slots=True)
class Message:
    msg_type: int
    version: int
    payload: bytes


# ------------------------------------------------------------------- encoding


def encode_message(msg_type: int, payload: bytes = b"", version: int = PROTOCOL_VERSION) -> bytes:
    header = ENVELOPE.pack(MAGIC, version, msg_type, 0, len(payload))
    crc = zlib.crc32(payload, zlib.crc32(header))
    return b"".join((header, payload, CRC.pack(crc)))


def encode_frame(
    header: FrameHeader,
    pixels: NDArray[np.uint16] | bytes,
    version: int = PROTOCOL_VERSION,
) -> bytes:
    if isinstance(pixels, np.ndarray):
        data = np.ascontiguousarray(pixels, dtype="<u2").tobytes()
    else:
        data = bytes(pixels)
    if len(data) != 2 * header.n_pixels:
        raise ValueError(f"expected {header.n_pixels} pixels, got {len(data) // 2}")
    if not 0 < header.n_pixels <= MAX_PIXELS:
        raise ValueError(f"n_pixels must be 1..{MAX_PIXELS}")
    return encode_message(MsgType.FRAME, header.pack() + data, version)


def encode_json(msg_type: int, obj: dict[str, Any], version: int = PROTOCOL_VERSION) -> bytes:
    payload = json.dumps(obj, separators=(",", ":")).encode()
    if len(payload) > MAX_JSON_PAYLOAD:
        raise ValueError(f"JSON payload too large ({len(payload)} bytes)")
    return encode_message(msg_type, payload, version)


def encode_command(cmd_id: int, cmd: str, **params: Any) -> bytes:
    return encode_json(MsgType.COMMAND, {"id": cmd_id, "cmd": cmd, **params})


def encode_reply(cmd_id: int, ok: bool, error: str | None = None, **extra: Any) -> bytes:
    body: dict[str, Any] = {"id": cmd_id, "ok": ok, **extra}
    if error is not None:
        body["error"] = error
    return encode_json(MsgType.REPLY, body)


def encode_heartbeat(version: int = PROTOCOL_VERSION) -> bytes:
    return encode_message(MsgType.HEARTBEAT, b"", version)


# ------------------------------------------------------------------- decoding


def decode_frame(payload: bytes) -> tuple[FrameHeader, NDArray[np.uint16]]:
    """Split a FRAME payload into its header and a (read-only) ``uint16`` pixel view."""
    if len(payload) < FRAME_HEADER_SIZE:
        raise ProtocolError("FRAME payload shorter than its header")
    (counter, ts, integ, aux, sid, n_pixels, channel, flags, fmt) = FRAME_HEADER.unpack_from(
        payload
    )
    if fmt != PixelFormat.UINT16_LE:
        raise ProtocolError(f"unsupported pixel_format {fmt}")
    if len(payload) != FRAME_HEADER_SIZE + 2 * n_pixels:
        raise ProtocolError(f"FRAME length {len(payload)} does not match n_pixels={n_pixels}")
    pixels = np.frombuffer(payload, dtype="<u2", count=n_pixels, offset=FRAME_HEADER_SIZE)
    header = FrameHeader(counter, ts, integ, sid, n_pixels, channel, flags, aux, fmt)
    return header, pixels


def decode_json(payload: bytes) -> dict[str, Any]:
    try:
        obj = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ProtocolError(f"invalid JSON payload: {e}") from None
    if not isinstance(obj, dict):
        raise ProtocolError("JSON payload must be an object")
    return obj


def max_payload_len(msg_type: int) -> int:
    if msg_type == MsgType.FRAME:
        return MAX_FRAME_PAYLOAD
    if msg_type in (MsgType.COMMAND, MsgType.REPLY, MsgType.INFO):
        return MAX_JSON_PAYLOAD
    if msg_type == MsgType.HEARTBEAT:
        return MAX_HEARTBEAT_PAYLOAD
    return MAX_UNKNOWN_PAYLOAD


def counter_gap(previous: int, current: int) -> int:
    """Frames missing between two consecutive counters (handles u32 wrap-around)."""
    return (current - previous - 1) % COUNTER_MODULO


class StreamDecoder:
    """Incremental decoder: feed bytes in any chunking, get whole, CRC-checked messages.

    Resynchronisation: the decoder scans for ``MAGIC``. A header with an impossible length or a
    CRC mismatch makes it resume scanning **one byte after that magic**, never after the claimed
    length, so a false "PSF0" inside pixel data (or a corrupted header) cannot swallow the real
    messages that follow. Garbage before a magic is discarded and counted.
    """

    def __init__(self) -> None:
        self._buf = bytearray()
        self.messages = 0
        self.crc_errors = 0
        self.bad_headers = 0
        self.bytes_skipped = 0
        #: Number of times the decoder lost sync (garbage, bad header or CRC error). One event
        #: lasts until the next valid message, however many bytes are skipped.
        self.resyncs = 0
        self._lost = False

    @property
    def buffered(self) -> int:
        return len(self._buf)

    def reset(self) -> None:
        """Forget partial data (call on reconnect)."""
        self._buf.clear()

    def feed(self, data: bytes | bytearray | memoryview) -> list[Message]:
        buf = self._buf
        buf += data
        out: list[Message] = []
        pos = 0
        n = len(buf)
        with memoryview(buf) as view:
            while True:
                idx = buf.find(MAGIC, pos)
                if idx < 0:
                    # Keep a tail that might be the start of a magic split across reads.
                    keep = max(pos, n - (len(MAGIC) - 1))
                    if keep > pos:
                        self._skip(keep - pos)
                    pos = keep
                    break
                if idx > pos:
                    self._skip(idx - pos)
                pos = idx
                if n - pos < HEADER_SIZE:
                    break
                _, version, msg_type, _, plen = ENVELOPE.unpack_from(buf, pos)
                if plen > max_payload_len(msg_type):
                    self.bad_headers += 1
                    self._lose_sync()
                    pos += 1
                    continue
                end = pos + HEADER_SIZE + plen
                if n < end + CRC_SIZE:
                    break
                (crc,) = CRC.unpack_from(buf, end)
                if crc != zlib.crc32(view[pos:end]):
                    self.crc_errors += 1
                    self._lose_sync()
                    pos += 1
                    continue
                out.append(Message(msg_type, version, bytes(view[pos + HEADER_SIZE : end])))
                self._lost = False
                pos = end + CRC_SIZE
        del buf[:pos]
        self.messages += len(out)
        return out

    def _skip(self, count: int) -> None:
        self.bytes_skipped += count
        self._lose_sync()

    def _lose_sync(self) -> None:
        if not self._lost:
            self._lost = True
            self.resyncs += 1
