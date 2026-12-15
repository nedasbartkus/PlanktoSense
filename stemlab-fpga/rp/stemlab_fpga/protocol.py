"""Encoder and decoder for the documented binary frame format."""

import struct
import time
from typing import NamedTuple, Tuple, Union

import numpy as np


MAGIC = b"SPEC"
PROTOCOL_VERSION = 1
HEADER_FORMAT = "<4sBBHII"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)
MAX_UINT16 = (1 << 16) - 1
MAX_UINT32 = (1 << 32) - 1


class FrameHeader(NamedTuple):
    version: int
    flags: int
    n_pixels: int
    sequence: int
    timestamp: int


def _uint(value: int, maximum: int, name: str) -> int:
    integer = int(value)
    if integer != value or integer < 0 or integer > maximum:
        raise ValueError("{} must be in range 0..{}".format(name, maximum))
    return integer


def encode_frame(
    pixels: np.ndarray,
    sequence: int,
    timestamp: int = None,
    flags: int = 0,
) -> bytes:
    """Encode a uint16 frame with a 16-byte little-endian header."""
    frame = np.asarray(pixels)
    if frame.ndim != 1 or frame.size == 0:
        raise ValueError("pixels must be a non-empty one-dimensional array")
    if not np.issubdtype(frame.dtype, np.integer):
        raise TypeError("pixels must contain integer values")
    if np.any(frame < 0) or np.any(frame > MAX_UINT16):
        raise ValueError("pixel values must fit in uint16")
    if frame.size > MAX_UINT16:
        raise ValueError("n_pixels must fit in uint16")

    sequence = _uint(sequence, MAX_UINT32, "sequence")
    flags = _uint(flags, 0xFF, "flags")
    if timestamp is None:
        timestamp = int(time.time())
    timestamp = _uint(timestamp, MAX_UINT32, "timestamp")

    header = struct.pack(
        HEADER_FORMAT,
        MAGIC,
        PROTOCOL_VERSION,
        flags,
        int(frame.size),
        sequence,
        timestamp,
    )
    return header + np.asarray(frame, dtype="<u2").tobytes(order="C")


def decode_frame(
    payload: Union[bytes, bytearray, memoryview]
) -> Tuple[FrameHeader, np.ndarray]:
    """Decode a frame, rejecting unsupported headers and inconsistent lengths."""
    if len(payload) < HEADER_SIZE:
        raise ValueError("payload is shorter than the frame header")
    magic, version, flags, n_pixels, sequence, timestamp = struct.unpack_from(
        HEADER_FORMAT, payload
    )
    if magic != MAGIC:
        raise ValueError("invalid frame magic")
    if version != PROTOCOL_VERSION:
        raise ValueError("unsupported frame protocol version: {}".format(version))
    if n_pixels == 0:
        raise ValueError("n_pixels must be positive")
    expected_size = HEADER_SIZE + 2 * n_pixels
    if len(payload) != expected_size:
        raise ValueError(
            "invalid frame length: expected {}, got {}".format(
                expected_size, len(payload)
            )
        )
    header = FrameHeader(version, flags, n_pixels, sequence, timestamp)
    pixels = np.frombuffer(payload, dtype="<u2", count=n_pixels, offset=HEADER_SIZE)
    return header, pixels.copy()
