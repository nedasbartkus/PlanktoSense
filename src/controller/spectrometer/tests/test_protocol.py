# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import random
from typing import Any
import zlib

import numpy as np
import pytest

from spectrometer.protocol import (
    FRAME_HEADER_SIZE,
    HEADER_SIZE,
    MAGIC,
    PROTOCOL_VERSION,
    FrameFlags,
    FrameHeader,
    MsgType,
    ProtocolError,
    StreamDecoder,
    counter_gap,
    decode_frame,
    decode_json,
    encode_command,
    encode_frame,
    encode_heartbeat,
    encode_message,
    encode_reply,
)

N = 2048


def frame(counter: int, value: int | None = None, **kw: Any) -> tuple[bytes, np.ndarray]:
    rng = np.random.default_rng(counter)
    pixels = (
        np.full(N, value, dtype=np.uint16)
        if value is not None
        else rng.integers(0, 16384, N, dtype=np.uint16)
    )
    header = FrameHeader(
        frame_counter=counter,
        timestamp_ns=1_000_000 * counter,
        integration_time_us=kw.pop("integration_time_us", 5000),
        settings_id=kw.pop("settings_id", 3),
        n_pixels=N,
        **kw,
    )
    return encode_frame(header, pixels), pixels


def test_layout_constants():
    assert HEADER_SIZE == 12
    assert FRAME_HEADER_SIZE == 32
    msg, _ = frame(1)
    assert len(msg) == 12 + 32 + 2 * N + 4
    assert msg[:4] == MAGIC and msg[4] == PROTOCOL_VERSION and msg[5] == MsgType.FRAME
    # CRC covers header + payload.
    assert int.from_bytes(msg[-4:], "little") == zlib.crc32(msg[:-4])
    # Pixels start 4-byte aligned within the message.
    assert (HEADER_SIZE + FRAME_HEADER_SIZE) % 4 == 0


def test_frame_round_trip():
    msg, pixels = frame(
        7, light_channel=2, flags=FrameFlags.SATURATED | FrameFlags.OVERRUN, aux_monitor=99
    )
    [m] = StreamDecoder().feed(msg)
    assert m.msg_type == MsgType.FRAME and m.version == PROTOCOL_VERSION
    header, decoded = decode_frame(m.payload)
    assert header.frame_counter == 7
    assert header.timestamp_ns == 7_000_000
    assert header.integration_time_us == 5000
    assert header.settings_id == 3
    assert header.light_channel == 2
    assert header.aux_monitor == 99
    assert FrameFlags(header.flags) == FrameFlags.SATURATED | FrameFlags.OVERRUN
    np.testing.assert_array_equal(decoded, pixels)
    assert decoded.dtype == np.dtype("<u2")


def test_json_messages_round_trip():
    dec = StreamDecoder()
    msgs = dec.feed(
        encode_command(5, "set", integration_time_us=1000, light_channel=1)
        + encode_reply(5, True, settings_id=9)
        + encode_reply(6, False, error="busy")
        + encode_heartbeat()
    )
    assert [m.msg_type for m in msgs] == [
        MsgType.COMMAND,
        MsgType.REPLY,
        MsgType.REPLY,
        MsgType.HEARTBEAT,
    ]
    assert decode_json(msgs[0].payload) == {
        "id": 5,
        "cmd": "set",
        "integration_time_us": 1000,
        "light_channel": 1,
    }
    assert decode_json(msgs[1].payload) == {"id": 5, "ok": True, "settings_id": 9}
    assert decode_json(msgs[2].payload)["error"] == "busy"
    assert msgs[3].payload == b""


@pytest.mark.parametrize("chunk", [1, 3, 7, 100, 4096])
def test_partial_reads(chunk):
    stream = b"".join(frame(i)[0] for i in range(5))
    dec = StreamDecoder()
    out = []
    for i in range(0, len(stream), chunk):
        out += dec.feed(stream[i : i + chunk])
    assert [decode_frame(m.payload)[0].frame_counter for m in out] == list(range(5))
    assert dec.crc_errors == 0 and dec.bytes_skipped == 0 and dec.buffered == 0


def test_resync_after_garbage():
    garbage = bytes(random.Random(1).randrange(256) for _ in range(1000)) + b"PSF"
    stream = frame(1)[0] + garbage + frame(2)[0] + b"\x00PS" + frame(3)[0]
    dec = StreamDecoder()
    out = dec.feed(stream)
    assert [decode_frame(m.payload)[0].frame_counter for m in out] == [1, 2, 3]
    assert dec.bytes_skipped >= 1003
    assert dec.resyncs == 2


def test_crc_error_drops_only_the_bad_message():
    good1, bad, good2 = frame(1)[0], bytearray(frame(2)[0]), frame(3)[0]
    bad[100] ^= 0xFF
    dec = StreamDecoder()
    out = dec.feed(good1 + bytes(bad) + good2)
    assert [decode_frame(m.payload)[0].frame_counter for m in out] == [1, 3]
    assert dec.crc_errors == 1


def test_truncated_frame_does_not_swallow_the_next_one():
    truncated = frame(2)[0][:2000]
    out = StreamDecoder().feed(frame(1)[0] + truncated + frame(3)[0] + frame(4)[0])
    assert [decode_frame(m.payload)[0].frame_counter for m in out] == [1, 3, 4]


def test_false_magic_inside_pixels():
    # A frame whose pixel data contains "PSF0" followed by a plausible-looking header.
    pixels = np.frombuffer((MAGIC + b"\x00\x01\x00\x00" + b"\x10\x00\x00\x00") * 341
                           + b"\x00" * 4, dtype="<u2")  # fmt: skip
    header = FrameHeader(1, 0, 1000, 1, len(pixels))
    stream = encode_frame(header, pixels) + frame(2)[0]
    out = StreamDecoder().feed(stream)
    assert [decode_frame(m.payload)[0].frame_counter for m in out] == [1, 2]

    # Now corrupt frame 1: the decoder must scan through all the fake headers in its pixels
    # (each fails its CRC) and still find frame 2.
    corrupted = bytearray(encode_frame(header, pixels))
    corrupted[-1] ^= 0xFF
    dec = StreamDecoder()
    out = dec.feed(bytes(corrupted) + frame(2)[0])
    assert [decode_frame(m.payload)[0].frame_counter for m in out] == [2]
    assert dec.crc_errors > 300  # the real header + every fake "PSF0" in the pixels


def test_oversize_length_is_rejected_quickly():
    bogus = MAGIC + bytes([0, MsgType.FRAME, 0, 0]) + (10**8).to_bytes(4, "little")
    dec = StreamDecoder()
    out = dec.feed(bogus + frame(5)[0])
    assert [decode_frame(m.payload)[0].frame_counter for m in out] == [5]
    assert dec.bad_headers == 1


def test_unknown_type_and_other_version_are_passed_through():
    dec = StreamDecoder()
    out = dec.feed(encode_message(42, b"future") + encode_message(MsgType.HEARTBEAT, b"", 7))
    assert [(m.msg_type, m.version) for m in out] == [(42, 0), (MsgType.HEARTBEAT, 7)]


def test_decode_frame_validates_length_and_format():
    msg, _ = frame(1)
    payload = msg[HEADER_SIZE:-4]
    with pytest.raises(ProtocolError, match="length"):
        decode_frame(payload[:-2])
    bad_format = bytearray(payload)
    bad_format[26] = 9  # pixel_format byte
    with pytest.raises(ProtocolError, match="pixel_format"):
        decode_frame(bytes(bad_format))
    with pytest.raises(ProtocolError):
        decode_json(b"[1, 2]")


def test_encode_frame_checks_pixel_count():
    with pytest.raises(ValueError):
        encode_frame(FrameHeader(1, 0, 1000, 1, 10), np.zeros(9, dtype=np.uint16))


def test_counter_gap():
    assert counter_gap(5, 6) == 0
    assert counter_gap(5, 9) == 3
    assert counter_gap(2**32 - 1, 0) == 0  # wrap-around
    assert counter_gap(2**32 - 2, 1) == 2
