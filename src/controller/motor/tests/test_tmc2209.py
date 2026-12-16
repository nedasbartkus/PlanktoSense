# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.

import sys
from types import SimpleNamespace

import pytest

from motor.tmc2209 import TMC2209, crc8, velocity_value


class FakeSerial:
    def __init__(self, value: int) -> None:
        self.value = value
        self.buffer = b""
        self.writes = []

    def reset_input_buffer(self) -> None:
        self.buffer = b""

    def write(self, request: bytes) -> int:
        self.writes.append(request)
        register = request[2] & 0x7F
        body = bytes((0x05, 0xFF, register)) + self.value.to_bytes(4, "big")
        self.buffer = request + body + bytes((crc8(body),))
        return len(request)

    def flush(self) -> None:
        pass

    def read(self, length: int) -> bytes:
        result, self.buffer = self.buffer[:length], self.buffer[length:]
        return result

    def close(self) -> None:
        pass


def test_read_register_discards_single_wire_echo(monkeypatch, tmp_path):
    fake = FakeSerial(0x12345678)
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=lambda *a, **k: fake))
    monkeypatch.setenv("TMC2209_LOCK_FILE", str(tmp_path / "uart.lock"))
    driver = TMC2209("fake", address=2)

    assert driver.read_register(0x02) == 0x12345678


def test_crc_and_velocity_bounds():
    assert crc8(bytes((0x05, 0x00, 0x00))) == 0x48
    assert velocity_value(0) == 0
    assert velocity_value(100, 12_000_000) == round(100 * (1 << 24) / 12_000_000)
    assert velocity_value(-100, 12_000_000) < 0
    with pytest.raises(ValueError, match="range"):
        velocity_value(10_000_000, 12_000_000)


def test_invalid_uart_address():
    with pytest.raises(ValueError, match="address"):
        TMC2209("fake", address=4)


def test_configure_driver_matches_manual_motor_test(monkeypatch, tmp_path):
    fake = FakeSerial(0)
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=lambda *a, **k: fake))
    monkeypatch.setenv("TMC2209_LOCK_FILE", str(tmp_path / "uart.lock"))
    driver = TMC2209("fake", address=2)

    driver.configure_driver()

    writes = {request[2] & 0x7F: int.from_bytes(request[3:7], "big") for request in fake.writes}
    assert writes == {
        0x00: (1 << 6) | (1 << 7),
        0x10: (4 << 16) | (5 << 8) | 2,
        0x6C: (4 << 24) | 3,
    }


def test_velocity_reenables_driver_and_stop_disables_it(monkeypatch, tmp_path):
    fake = FakeSerial(0)
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=lambda *a, **k: fake))
    monkeypatch.setenv("TMC2209_LOCK_FILE", str(tmp_path / "uart.lock"))
    driver = TMC2209("fake", address=2)

    driver.set_velocity(100)
    driver.stop()

    writes = [(request[2] & 0x7F, int.from_bytes(request[3:7], "big")) for request in fake.writes]
    assert writes == [
        (0x6C, (4 << 24) | 3),
        (0x22, 100),
        (0x22, 0),
        (0x6C, 4 << 24),
    ]
