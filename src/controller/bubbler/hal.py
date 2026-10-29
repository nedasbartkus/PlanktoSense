# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Bubbler (air pump) hardware abstraction: a 12-bit DAC driving the pump.

HAL=real wraps the upstream MCP4725 driver (I2C 0x60). HAL=mock keeps the raw value.
"""

from abc import ABC, abstractmethod


class BubblerHAL(ABC):
    @abstractmethod
    def get_raw_value(self) -> int: ...

    @abstractmethod
    def set_raw_value(self, value: int) -> None: ...

    @abstractmethod
    def off(self) -> None: ...

    @abstractmethod
    def is_off(self) -> bool: ...

    def save(self) -> None: ...

    def close(self) -> None: ...


class MockBubbler(BubblerHAL):
    def __init__(self) -> None:
        self._raw = 0

    def get_raw_value(self) -> int:
        return self._raw

    def set_raw_value(self, value: int) -> None:
        self._raw = value

    def off(self) -> None:
        self._raw = 0

    def is_off(self) -> bool:
        return self._raw == 0


class RealBubbler(BubblerHAL):
    """Upstream MCP4725 DAC driver.

    TODO(bubbler): confirm the bubbler is still part of PlanktoSense; if so, check the I2C bus
    on the Rock 5B (upstream only enabled it on HAT v3.3).
    """

    def __init__(self) -> None:
        import MCP4725 as bubbler

        bubbler.init(address=0x60)
        self.dac = bubbler

    def get_raw_value(self) -> int:
        return int(self.dac.get_raw_value())

    def set_raw_value(self, value: int) -> None:
        self.dac.set_raw_value(value)

    def off(self) -> None:
        self.dac.off()

    def is_off(self) -> bool:
        return bool(self.dac.is_off())

    def save(self) -> None:
        self.dac.save()

    def close(self) -> None:
        self.dac.deinit()
