# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""TMC2209 single-wire UART register access."""

import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

SYNC = 0x05
REG_IFCNT = 0x02
REG_VACTUAL = 0x22
DEFAULT_CLOCK_HZ = 12_000_000


def crc8(data: bytes) -> int:
    crc = 0
    for byte in data:
        for _ in range(8):
            if ((crc >> 7) ^ (byte & 1)) != 0:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
            byte >>= 1
    return crc


def velocity_value(steps_per_second: float, clock_hz: int = DEFAULT_CLOCK_HZ) -> int:
    """Convert step pulses/s to the signed 24-bit TMC2209 VACTUAL value."""
    if clock_hz <= 0:
        raise ValueError("clock_hz must be positive")
    value = round(steps_per_second * (1 << 24) / clock_hz)
    if not -(1 << 23) <= value < (1 << 23):
        raise ValueError("requested velocity exceeds the TMC2209 VACTUAL range")
    return value


def _lock_path() -> Path:
    return Path(os.environ.get("TMC2209_LOCK_FILE", "/data/.tmc2209-uart.lock"))


@contextmanager
def _shared_bus_lock() -> Iterator[None]:
    path = _lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as lock_file:
        try:
            import fcntl
        except ImportError:
            # The Rock 5B deployment is Linux; this fallback keeps protocol tests portable.
            yield
        else:
            flock = getattr(fcntl, "flock")
            flock(lock_file, getattr(fcntl, "LOCK_EX"))
            try:
                yield
            finally:
                flock(lock_file, getattr(fcntl, "LOCK_UN"))


class TMC2209:
    """Addressed TMC2209 access, serialized across the pump/focus containers."""

    @classmethod
    def from_environment(cls, device: str) -> "TMC2209":
        address_name = f"{device}_TMC2209_ADDRESS"
        address = os.environ.get(address_name)
        if address is None:
            raise RuntimeError(f"{address_name} must be set to the wired driver's UART address")
        try:
            parsed_address = int(address, 0)
        except ValueError as exc:
            raise ValueError(f"{address_name} must be an integer from 0 to 3") from exc
        port = os.environ.get("TMC2209_PORT", "/dev/ttyS2")
        baudrate = int(os.environ.get("TMC2209_BAUDRATE", "115200"))
        clock_hz = int(os.environ.get("TMC2209_CLOCK_HZ", str(DEFAULT_CLOCK_HZ)))
        return cls(port, parsed_address, baudrate, clock_hz)

    def __init__(
        self, port: str, address: int, baudrate: int = 115200, clock_hz: int = DEFAULT_CLOCK_HZ
    ) -> None:
        if not 0 <= address <= 3:
            raise ValueError("TMC2209 UART address must be in range 0..3")
        if clock_hz <= 0:
            raise ValueError("TMC2209 clock frequency must be positive")
        import serial  # type: ignore[import-untyped]

        self.address = address
        self.clock_hz = clock_hz
        self.serial = serial.Serial(port, baudrate=baudrate, timeout=0.05, write_timeout=0.1)
        self._operation_lock = threading.Lock()

    def _send(self, frame: bytes) -> None:
        self.serial.reset_input_buffer()
        self.serial.write(frame)
        self.serial.flush()

    def write_register(self, register: int, value: int) -> None:
        data = (value & 0xFFFFFFFF).to_bytes(4, "big")
        body = bytes((SYNC, self.address, register | 0x80)) + data
        frame = body + bytes((crc8(body),))
        with _shared_bus_lock():
            self._send(frame)

    def read_register(self, register: int) -> int:
        body = bytes((SYNC, self.address, register & 0x7F))
        request = body + bytes((crc8(body),))
        with _shared_bus_lock():
            self._send(request)
            response = self.serial.read(12)

        # A TX/RX loopback may echo the four-byte request before the eight-byte reply.
        for start in range(max(0, len(response) - 7)):
            candidate = response[start : start + 8]
            if (
                len(candidate) == 8
                and candidate[0] == SYNC
                and candidate[1] == self.address
                and candidate[2] == (register & 0x7F)
                and crc8(candidate[:-1]) == candidate[-1]
            ):
                return int.from_bytes(candidate[3:7], "big")
        raise OSError(
            f"invalid TMC2209 UART reply for register 0x{register:02x} at address {self.address}"
        )

    def probe(self) -> None:
        try:
            self.read_register(REG_IFCNT)
        except Exception:
            self.serial.close()
            raise

    def set_velocity(self, value: int) -> None:
        if not -(1 << 23) <= value < (1 << 23):
            raise ValueError("VACTUAL must be a signed 24-bit value")
        with self._operation_lock:
            self.write_register(REG_VACTUAL, value)

    def stop(self) -> None:
        with self._operation_lock:
            self.write_register(REG_VACTUAL, 0)

    def close(self) -> None:
        try:
            self.stop()
        finally:
            self.serial.close()
