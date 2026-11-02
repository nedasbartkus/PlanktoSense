# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Light (LED) hardware abstraction.

HAL=real wraps the upstream drivers (LM36011 on HAT v1.2, MCP4725 DAC on HAT v3.3),
both I2C. HAL=mock keeps the state in memory.
"""

from abc import ABC, abstractmethod


class LightHAL(ABC):
    """value is the normalised intensity 0..1, as on the MQTT API."""

    @abstractmethod
    def on(self) -> None: ...

    @abstractmethod
    def off(self) -> None: ...

    @abstractmethod
    def set_value(self, value: float) -> None: ...

    @abstractmethod
    def get_value(self) -> float: ...

    @abstractmethod
    def is_off(self) -> bool: ...

    def save(self) -> None:
        """Persist the current value in the driver's EEPROM, if it has one."""

    def close(self) -> None: ...


class MockLight(LightHAL):
    def __init__(self) -> None:
        self._on = False
        self._value = 0.0

    def on(self) -> None:
        self._on = True

    def off(self) -> None:
        self._on = False

    def set_value(self, value: float) -> None:
        self._value = value

    def get_value(self) -> float:
        return self._value if self._on else 0.0

    def is_off(self) -> bool:
        return not self._on


class RealLight(LightHAL):
    """Upstream LED drivers, selected by hardware.json hat_version.

    TODO(light): the PlanktoSense board is not the PlanktoScope HAT. Check which LED driver
    is used on the Rock 5B, its I2C bus number (/dev/i2c-*) and address; LM36011.py still
    reads /home/pi/PlanktoScope/hardware.json directly.
    """

    def __init__(self, hat_version: float) -> None:
        if hat_version == 1.2:
            from . import LM36011 as led

            led.init()
        elif hat_version == 3.3:
            import MCP4725 as led

            led.init(address=0x62)
        else:
            raise Exception("Unknown hat_version", hat_version)
        self.led = led

    def on(self) -> None:
        self.led.on()

    def off(self) -> None:
        self.led.off()

    def set_value(self, value: float) -> None:
        self.led.set_value(value)

    def get_value(self) -> float:
        return float(self.led.get_value())

    def is_off(self) -> bool:
        return bool(self.led.is_off())

    def save(self) -> None:
        if hasattr(self.led, "save"):
            self.led.save()

    def close(self) -> None:
        self.led.deinit()
