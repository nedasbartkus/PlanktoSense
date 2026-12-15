# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Hardware abstraction for the DFR0523 digital peristaltic pump."""

import math
import os
from abc import ABC, abstractmethod
from pathlib import Path
import threading
import time

from loguru import logger

DEFAULT_GPIO_NUMBER = 113
PERIOD_SECONDS = 0.020
STOP_PULSE_US = 1500
CW_MAX_US = 500
CW_SLOW_US = 1400
CCW_SLOW_US = 1600
CCW_MAX_US = 2500


def resolve_pulse_us(direction: str, speed: float) -> int:
    if not math.isfinite(speed) or not 0.0 <= speed <= 1.0:
        raise ValueError("speed must be between 0 and 1")
    if direction not in ("cw", "ccw"):
        raise ValueError("direction must be cw or ccw")
    if speed == 0:
        return STOP_PULSE_US
    if direction == "cw":
        return int(round(CW_SLOW_US - speed * (CW_SLOW_US - CW_MAX_US)))
    return int(round(CCW_SLOW_US + speed * (CCW_MAX_US - CCW_SLOW_US)))


class EnvPumpHAL(ABC):
    @abstractmethod
    def start(self, direction: str, speed: float) -> int: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...


class MockEnvPump(EnvPumpHAL):
    def __init__(self) -> None:
        self.direction: str | None = None
        self.speed = 0.0
        self.pulse_us = STOP_PULSE_US
        self.running = False

    def start(self, direction: str, speed: float) -> int:
        pulse_us = resolve_pulse_us(direction, speed)
        if speed == 0:
            self.stop()
            return pulse_us
        self.direction = direction
        self.speed = speed
        self.pulse_us = pulse_us
        self.running = True
        return pulse_us

    def stop(self) -> None:
        self.running = False
        self.speed = 0.0
        self.pulse_us = STOP_PULSE_US

    def close(self) -> None:
        self.stop()


class RealEnvPump(EnvPumpHAL):
    """Generate the pump's 50 Hz servo pulses on Rock 5B sysfs GPIO 113."""

    def __init__(self) -> None:
        self.gpio_number = int(os.environ.get("ENV_PUMP_GPIO", DEFAULT_GPIO_NUMBER))
        if self.gpio_number < 0:
            raise ValueError("ENV_PUMP_GPIO must be non-negative")
        self.gpio_root = Path("/sys/class/gpio")
        self.gpio_path = self.gpio_root / f"gpio{self.gpio_number}"
        self.exported_here = False
        self.value_fd: int | None = None
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._pulse_us = STOP_PULSE_US

    def open(self) -> None:
        self.exported_here = not self.gpio_path.exists()
        if self.exported_here:
            self._write_attribute(self.gpio_root / "export", str(self.gpio_number))

        deadline = time.monotonic() + 1.0
        while not self.gpio_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        if not self.gpio_path.exists():
            raise RuntimeError(f"GPIO {self.gpio_number} did not appear under {self.gpio_root}")

        self._write_attribute(self.gpio_path / "direction", "out")
        self.value_fd = os.open(self.gpio_path / "value", os.O_WRONLY)
        self.stop()

    def start(self, direction: str, speed: float) -> int:
        pulse_us = resolve_pulse_us(direction, speed)
        self._stop_worker()
        if speed == 0:
            self._send_stop_pulses()
            self._pulse_us = STOP_PULSE_US
            return self._pulse_us
        if self.value_fd is None:
            raise RuntimeError("environmental pump GPIO is not open")

        self._pulse_us = pulse_us
        self._stop_event.clear()
        self._worker = threading.Thread(
            target=self._pulse_loop,
            args=(pulse_us,),
            daemon=True,
            name="env-pump-pwm",
        )
        self._worker.start()
        return pulse_us

    def _pulse_loop(self, pulse_us: int) -> None:
        assert self.value_fd is not None
        pulse_seconds = pulse_us / 1_000_000.0
        try:
            while not self._stop_event.is_set():
                cycle_start = time.monotonic()
                self._write_value(b"1")
                if self._stop_event.wait(pulse_seconds):
                    self._write_value(b"0")
                    break
                self._write_value(b"0")
                remaining = cycle_start + PERIOD_SECONDS - time.monotonic()
                if remaining > 0:
                    self._stop_event.wait(remaining)
        except OSError:
            logger.exception("environmental pump GPIO pulse failed")
            self._stop_event.set()
            try:
                self._write_value(b"0")
            except OSError:
                logger.exception("failed to set environmental pump GPIO low")

    def _stop_worker(self) -> None:
        if self._worker is not None:
            self._stop_event.set()
            self._worker.join(timeout=1.0)
            if self._worker.is_alive():
                raise RuntimeError("environmental pump pulse thread did not stop")
            self._worker = None
        self._stop_event.set()
        if self.value_fd is not None:
            self._write_value(b"0")

    def _send_stop_pulses(self) -> None:
        if self.value_fd is None:
            return
        pulse_seconds = STOP_PULSE_US / 1_000_000.0
        for _ in range(5):
            cycle_start = time.monotonic()
            self._write_value(b"1")
            time.sleep(pulse_seconds)
            self._write_value(b"0")
            remaining = cycle_start + PERIOD_SECONDS - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)

    def stop(self) -> None:
        self._stop_worker()
        self._send_stop_pulses()
        self._pulse_us = STOP_PULSE_US

    def _write_value(self, value: bytes) -> None:
        if self.value_fd is None:
            raise RuntimeError("environmental pump GPIO is not open")
        os.lseek(self.value_fd, 0, os.SEEK_SET)
        os.write(self.value_fd, value)

    @staticmethod
    def _write_attribute(path: Path, value: str) -> None:
        with path.open("w", encoding="ascii") as file:
            file.write(value)

    def close(self) -> None:
        try:
            self.stop()
        finally:
            if self.value_fd is not None:
                self._write_value(b"0")
                os.close(self.value_fd)
                self.value_fd = None
            if self.exported_here and self.gpio_path.exists():
                self._write_attribute(self.gpio_root / "unexport", str(self.gpio_number))
                self.exported_here = False
