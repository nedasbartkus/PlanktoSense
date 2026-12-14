# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Three-channel LED hardware abstraction for mock and CAT4109 PWM implementations."""

from abc import ABC, abstractmethod
from math import isfinite

from linux_hardware import PWMOutput, pwm_from_environment, required_float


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
    def set_rgb(self, red: float, green: float, blue: float) -> None: ...

    @abstractmethod
    def get_rgb(self) -> tuple[float, float, float]: ...

    @abstractmethod
    def is_off(self) -> bool: ...

    def save(self) -> None:
        """Persist the current value in the driver's EEPROM, if it has one."""

    def close(self) -> None: ...


class MockLight(LightHAL):
    def __init__(self) -> None:
        self._on = False
        self._value = 0.0
        self._rgb = (0.0, 0.0, 0.0)

    def on(self) -> None:
        self._on = True

    def off(self) -> None:
        self._on = False

    def set_value(self, value: float) -> None:
        self._value = value
        self._rgb = (value, value, value)

    def get_value(self) -> float:
        return self._value if self._on else 0.0

    def set_rgb(self, red: float, green: float, blue: float) -> None:
        self._rgb = (red, green, blue)
        self._value = max(self._rgb)

    def get_rgb(self) -> tuple[float, float, float]:
        return self._rgb if self._on else (0.0, 0.0, 0.0)

    def is_off(self) -> bool:
        return not self._on


class RealLight(LightHAL):
    """Three CAT4109 PWM channels using Linux PWM exposed by the Rock 5B device tree."""

    def __init__(self) -> None:
        frequency = required_float("LIGHT_PWM_FREQUENCY_HZ")
        if not isfinite(frequency) or frequency <= 0:
            raise ValueError("LIGHT_PWM_FREQUENCY_HZ must be a positive finite number")
        self.channels: dict[str, PWMOutput] = {}
        try:
            for color in ("RED", "GREEN", "BLUE"):
                self.channels[color] = pwm_from_environment(f"LED_{color}", frequency)
        except Exception:
            self.close()
            raise
        self._on = False
        self._rgb = (0.0, 0.0, 0.0)

    def on(self) -> None:
        self._on = True
        self._apply()

    def off(self) -> None:
        self._on = False
        self._apply()

    def set_value(self, value: float) -> None:
        self.set_rgb(value, value, value)

    def get_value(self) -> float:
        return max(self.get_rgb())

    def set_rgb(self, red: float, green: float, blue: float) -> None:
        values = (red, green, blue)
        if any(not isfinite(value) or not 0 <= value <= 1 for value in values):
            raise ValueError("RGB channels must be finite values between 0 and 1")
        self._rgb = values
        self._apply()

    def get_rgb(self) -> tuple[float, float, float]:
        if not self._on:
            return (0.0, 0.0, 0.0)
        return self._rgb

    def _apply(self) -> None:
        values = dict(zip(("RED", "GREEN", "BLUE"), self._rgb, strict=True))
        for color, channel in self.channels.items():
            channel.set_duty(values[color] if self._on else 0.0)

    def is_off(self) -> bool:
        return not self._on

    def close(self) -> None:
        for channel in self.channels.values():
            channel.close()
