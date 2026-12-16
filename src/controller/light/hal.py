# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Three-channel LED hardware abstraction for mock and CAT4109 PWM implementations."""

from abc import ABC, abstractmethod
import math
import os
import threading
import time

from loguru import logger

from linux_hardware import GPIOOutput, gpio_from_environment

DEFAULT_PWM_HZ = 100.0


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
    """Three CAT4109 PWM inputs driven by software PWM through Rock 5B GPIO."""

    def __init__(self) -> None:
        try:
            frequency = float(os.environ.get("LIGHT_SOFTWARE_PWM_HZ", DEFAULT_PWM_HZ))
        except ValueError as exc:
            raise ValueError("LIGHT_SOFTWARE_PWM_HZ must be a number") from exc
        if not math.isfinite(frequency) or not 10 <= frequency <= 500:
            raise ValueError("LIGHT_SOFTWARE_PWM_HZ must be between 10 and 500")

        self.frequency = frequency
        self.channels: dict[str, GPIOOutput] = {}
        self._on = False
        self._rgb = (0.0, 0.0, 0.0)
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        try:
            for color in ("RED", "GREEN", "BLUE"):
                self.channels[color] = gpio_from_environment(f"LED_{color}")
            self._write_channels((False, False, False))
        except Exception:
            for channel in self.channels.values():
                channel.close()
            self.channels.clear()
            raise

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
        if any(not math.isfinite(value) or not 0 <= value <= 1 for value in values):
            raise ValueError("RGB channels must be finite values between 0 and 1")
        self._rgb = values
        self._apply()

    def get_rgb(self) -> tuple[float, float, float]:
        if not self._on:
            return (0.0, 0.0, 0.0)
        return self._rgb

    def is_off(self) -> bool:
        return not self._on

    def _apply(self) -> None:
        self._stop_pwm()
        duties = self._rgb if self._on else (0.0, 0.0, 0.0)
        if all(duty in (0.0, 1.0) for duty in duties):
            self._write_channels((duties[0] == 1.0, duties[1] == 1.0, duties[2] == 1.0))
            return

        self._write_channels((duties[0] > 0.0, duties[1] > 0.0, duties[2] > 0.0))
        self._stop_event.clear()
        self._worker = threading.Thread(
            target=self._pwm_loop,
            args=(duties,),
            daemon=True,
            name="light-software-pwm",
        )
        self._worker.start()

    def _pwm_loop(self, duties: tuple[float, float, float]) -> None:
        period = 1.0 / self.frequency
        thresholds = sorted({duty for duty in duties if 0.0 < duty < 1.0})
        try:
            while not self._stop_event.is_set():
                cycle_start = time.monotonic()
                previous = 0.0
                for threshold in (*thresholds, 1.0):
                    if self._stop_event.is_set():
                        break
                    self._write_channels(
                        (
                            duties[0] > previous,
                            duties[1] > previous,
                            duties[2] > previous,
                        )
                    )
                    wait_time = period * (threshold - previous)
                    previous = threshold
                    if self._stop_event.wait(wait_time):
                        break
                remaining = cycle_start + period - time.monotonic()
                if remaining > 0 and not self._stop_event.is_set():
                    self._stop_event.wait(remaining)
        except Exception:
            logger.exception("light software PWM failed")
            self._stop_event.set()
            try:
                self._write_channels((False, False, False))
            except Exception:
                logger.exception("failed to turn off light GPIO channels")

    def _stop_pwm(self) -> None:
        if self._worker is not None:
            self._stop_event.set()
            self._worker.join(timeout=1.0)
            if self._worker.is_alive():
                raise RuntimeError("light software PWM thread did not stop")
            self._worker = None
        self._stop_event.set()

    def _write_channels(self, values: tuple[bool, bool, bool]) -> None:
        for color, value in zip(("RED", "GREEN", "BLUE"), values, strict=True):
            self.channels[color].write(value)

    def close(self) -> None:
        try:
            self.off()
        finally:
            for channel in self.channels.values():
                channel.close()
            self.channels.clear()
