# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Hardware abstraction for the DFR0523 digital peristaltic pump."""

import math
import threading
import time
from abc import ABC, abstractmethod

from loguru import logger

from linux_hardware import GPIOOutput, gpio_from_environment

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
    """Generate the pump's 50 Hz servo pulses through a Rock 5B GPIO character device."""

    def __init__(self) -> None:
        self.gpio: GPIOOutput | None = None
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._pulse_us = STOP_PULSE_US

    def open(self) -> None:
        self.gpio = gpio_from_environment("ENV_PUMP")
        try:
            self.stop()
        except Exception:
            self.gpio.close()
            self.gpio = None
            raise

    def start(self, direction: str, speed: float) -> int:
        pulse_us = resolve_pulse_us(direction, speed)
        self._stop_worker()
        if speed == 0:
            self._send_stop_pulses()
            self._pulse_us = STOP_PULSE_US
            return self._pulse_us
        if self.gpio is None:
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
        assert self.gpio is not None
        pulse_seconds = pulse_us / 1_000_000.0
        try:
            while not self._stop_event.is_set():
                cycle_start = time.monotonic()
                self._write_value(True)
                if self._stop_event.wait(pulse_seconds):
                    self._write_value(False)
                    break
                self._write_value(False)
                remaining = cycle_start + PERIOD_SECONDS - time.monotonic()
                if remaining > 0:
                    self._stop_event.wait(remaining)
        except OSError:
            logger.exception("environmental pump GPIO pulse failed")
            self._stop_event.set()
            try:
                self._write_value(False)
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
        if self.gpio is not None:
            self._write_value(False)

    def _send_stop_pulses(self) -> None:
        if self.gpio is None:
            return
        pulse_seconds = STOP_PULSE_US / 1_000_000.0
        for _ in range(5):
            cycle_start = time.monotonic()
            self._write_value(True)
            time.sleep(pulse_seconds)
            self._write_value(False)
            remaining = cycle_start + PERIOD_SECONDS - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)

    def stop(self) -> None:
        self._stop_worker()
        self._send_stop_pulses()
        self._pulse_us = STOP_PULSE_US

    def _write_value(self, value: bool) -> None:
        if self.gpio is None:
            raise RuntimeError("environmental pump GPIO is not open")
        self.gpio.write(value)

    def close(self) -> None:
        try:
            self.stop()
        finally:
            if self.gpio is not None:
                self.gpio.close()
                self.gpio = None
