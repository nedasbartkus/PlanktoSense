import struct

import numpy as np
import pytest

from stemlab_fpga.protocol import HEADER_SIZE, decode_frame, encode_frame


def test_frame_payload_round_trip_and_header_size():
    pixels = np.array([0, 1, 2048, 65535], dtype=np.uint16)
    payload = encode_frame(pixels, sequence=123, timestamp=456, flags=2)
    header, decoded = decode_frame(payload)
    assert HEADER_SIZE == 16
    assert len(payload) == HEADER_SIZE + 2 * len(pixels)
    assert header.version == 1
    assert header.flags == 2
    assert header.n_pixels == 4
    assert header.sequence == 123
    assert header.timestamp == 456
    np.testing.assert_array_equal(decoded, pixels)
    assert decoded.dtype == np.uint16
    assert payload[-8:] == b"\x00\x00\x01\x00\x00\x08\xff\xff"


@pytest.mark.parametrize("payload", [b"", b"bad frame"])
def test_decoder_rejects_short_payload(payload):
    with pytest.raises(ValueError):
        decode_frame(payload)


def test_decoder_rejects_wrong_magic_and_length():
    valid = encode_frame(np.array([1], dtype=np.uint16), sequence=0, timestamp=0)
    with pytest.raises(ValueError, match="magic"):
        decode_frame(b"NOPE" + valid[4:])
    with pytest.raises(ValueError, match="length"):
        decode_frame(valid + b"\x00\x00")


def test_decoder_rejects_unsupported_version():
    valid = encode_frame(np.array([1], dtype=np.uint16), sequence=0, timestamp=0)
    payload = bytearray(valid)
    payload[4] = 2
    with pytest.raises(ValueError, match="version"):
        decode_frame(payload)


def test_header_format_is_fixed_width():
    assert struct.calcsize("<4sBBHII") == 16
