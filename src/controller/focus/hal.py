# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Focus stage hardware abstraction.

HAL=mock -> MockFocus (simulated timing), HAL=real -> RealFocus (TMC2209 over UART, TODO).
Tmc5160Focus is the upstream PlanktoScope driver (TMC5160 over SPI), kept for reference.
"""

import time
from abc import ABC, abstractmethod

"""Step forward"""
FORWARD = 1
""""Step backward"""
BACKWARD = 2


class FocusHAL(ABC):
    """Moves the focus stage. Units: mm and mm/s, as on the MQTT API."""

    def configure(self, steps_per_mm: float, max_speed: float) -> None:
        self.steps_per_mm = steps_per_mm
        self.max_speed = max_speed

    @abstractmethod
    def move(self, direction: str, distance: float, speed: float) -> float:
        """Start moving (non-blocking). direction is UP/DOWN. Returns expected duration in s."""

    @abstractmethod
    def at_goal(self) -> bool: ...

    @abstractmethod
    def release(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...


class MockFocus(FocusHAL):
    def __init__(self) -> None:
        self._until = 0.0

    def move(self, direction: str, distance: float, speed: float) -> float:
        duration = distance / speed
        self._until = time.monotonic() + duration
        return duration

    def at_goal(self) -> bool:
        return time.monotonic() >= self._until

    def release(self) -> None:
        pass

    def stop(self) -> None:
        self._until = 0.0


class RealFocus(FocusHAL):
    """TMC2209 stepper driver over UART on the Rock 5B.

    TODO(focus): implement with pyserial (TMC2209 UART), same structure as pump/hal.py RealPump.
    TODO(focus): confirm the focus stage still uses a stepper in the PlanktoSense mechanics.
    """

    def move(self, direction: str, distance: float, speed: float) -> float:
        raise NotImplementedError("RealFocus.move (TMC2209 UART driver)")

    def at_goal(self) -> bool:
        raise NotImplementedError("RealFocus.at_goal (TMC2209 UART driver)")

    def release(self) -> None:
        raise NotImplementedError("RealFocus.release (TMC2209 UART driver)")

    def stop(self) -> None:
        raise NotImplementedError("RealFocus.stop (TMC2209 UART driver)")


class Tmc5160Focus(FocusHAL):
    """Upstream PlanktoScope focus driver: TMC5160 over SPI. Moved unchanged from upstream
    focus/main.py; not selectable. TODO(focus): delete once RealFocus works."""

    def __init__(self) -> None:
        from motor.motor import Motor

        self.focus_stepper = Motor(pin=5, spi_bus=0, spi_device=1)
        self.focus_stepper.acceleration = 1000
        self.focus_stepper.deceleration = self.focus_stepper.acceleration

    def configure(self, steps_per_mm: float, max_speed: float) -> None:
        super().configure(steps_per_mm, max_speed)
        self.focus_stepper.speed = max_speed * steps_per_mm * 256

    def move(self, direction: str, distance: float, speed: float) -> float:
        # We are going to use 256 microsteps, so we need to multiply by 256 the steps number
        nb_steps = round(self.steps_per_mm * distance * 256)
        steps_per_second = speed * self.steps_per_mm * 256
        self.focus_stepper.speed = int(steps_per_second)

        if direction == "UP":
            self.focus_stepper.go(FORWARD, nb_steps)
        elif direction == "DOWN":
            self.focus_stepper.go(BACKWARD, nb_steps)
        return nb_steps / steps_per_second

    def at_goal(self) -> bool:
        # FIXME: We should NOT poll spi
        # instead we should configure DIAG0 or DIAG1
        # to change state when the motor is at at goal
        # see https://github.com/fairscope/PlanktoScope/issues/836
        return bool(self.focus_stepper.at_goal())

    def release(self) -> None:
        self.focus_stepper.release()

    def stop(self) -> None:
        self.focus_stepper.shutdown()
