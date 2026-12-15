"""Manual, one-channel-at-a-time control for the STEMlab LP5814."""

import time
from collections.abc import Mapping
from math import isfinite
from typing import Protocol


LP5814_ADDRESS = 0x2C
CHANNEL_COUNT = 4
REG_CHIP_EN = 0x00
REG_DEV_CONFIG0 = 0x01
REG_DEV_CONFIG1 = 0x02
REG_RESET_CMD = 0x0E
REG_UPDATE_CMD = 0x0F
REG_OUT0_DC = 0x14
REG_OUT0_MANUAL_PWM = 0x18
RESET_KEY = 0xCC
UPDATE_KEY = 0x55


class RegisterBus(Protocol):
    def write_byte_data(self, address: int, register: int, value: int) -> None: ...


class LP5814:
    """LP5814 manual PWM controller; logical channels 1-4 map to OUT0-OUT3."""

    def __init__(
        self,
        bus: RegisterBus,
        currents_ma: Mapping[int, float],
        address: int = LP5814_ADDRESS,
    ) -> None:
        if not 0x03 <= address <= 0x77:
            raise ValueError("I2C address must be a 7-bit device address")
        self.bus = bus
        self.address = address
        self.currents_ma = {
            int(channel): float(current) for channel, current in currents_ma.items()
        }
        if set(self.currents_ma) != set(range(1, CHANNEL_COUNT + 1)):
            raise ValueError("currents_ma must configure channels 1, 2, 3 and 4")
        if any(
            not isfinite(current) or current <= 0 or current > 51.0
            for current in self.currents_ma.values()
        ):
            raise ValueError("LED current must be in the range (0, 51] mA")
        self._initialized = False

    def _write(self, register: int, value: int) -> None:
        self.bus.write_byte_data(self.address, register, value)

    def initialize(self) -> None:
        """Reset and configure manual outputs; leave every LED off."""
        high_current = max(self.currents_ma.values()) > 25.5
        current_limit_ma = 51.0 if high_current else 25.5
        try:
            self._write(REG_RESET_CMD, RESET_KEY)
            time.sleep(0.001)
            self._write(REG_CHIP_EN, 0x01)
            self._write(REG_DEV_CONFIG0, int(high_current))
            self._write(REG_DEV_CONFIG1, 0x0F)
            self._write(REG_UPDATE_CMD, UPDATE_KEY)
            for channel, current_ma in sorted(self.currents_ma.items()):
                code = round(current_ma / current_limit_ma * 255)
                self._write(REG_OUT0_DC + channel - 1, max(1, min(255, code)))
            self._write_all_off()
        except OSError:
            self._recover_off()
            self._write(REG_CHIP_EN, 0)
            raise
        self._initialized = True

    def _write_all_off(self) -> None:
        for output in range(CHANNEL_COUNT):
            self._write(REG_OUT0_MANUAL_PWM + output, 0)

    def _recover_off(self) -> None:
        try:
            self._write_all_off()
        except OSError:
            self._write(REG_CHIP_EN, 0)
            self._initialized = False
            raise

    def select_channel(self, channel: int) -> None:
        """Turn off all outputs, then enable only the requested logical channel."""
        if (
            isinstance(channel, bool)
            or not isinstance(channel, int)
            or not 0 <= channel <= CHANNEL_COUNT
        ):
            raise ValueError("light_channel must be in range 0..4")
        if not self._initialized:
            raise RuntimeError("LP5814 is not initialized")
        try:
            self._write_all_off()
            if channel:
                self._write(REG_OUT0_MANUAL_PWM + channel - 1, 255)
        except OSError:
            self._recover_off()
            raise

    def close(self) -> None:
        """Switch off all LEDs and disable the chip."""
        if self._initialized:
            try:
                self._write_all_off()
            finally:
                self._write(REG_CHIP_EN, 0)
                self._initialized = False


def i2c_bus_number(device: str) -> int:
    """Convert an explicit Linux I2C device path (for example /dev/i2c-3)."""
    if not isinstance(device, str):
        raise ValueError("i2c_device must be a Linux device path such as /dev/i2c-3")
    prefix, separator, suffix = device.rpartition("/dev/i2c-")
    if prefix or not separator or not suffix.isdigit():
        raise ValueError("i2c_device must be a Linux device path such as /dev/i2c-3")
    return int(suffix)
