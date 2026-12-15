# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Focus HAL with mock timing and open-loop TMC2209 UART implementations."""

import time
from abc import ABC, abstractmethod
from math import isfinite

from motor.tmc2209 import TMC2209, velocity_value

"""Step forward"""
FORWARD = 1
""""Step backward"""
BACKWARD = 2


class FocusHAL(ABC):
    """Moves the focus stage. Units: mm and mm/s, as on the MQTT API."""

    def configure(self, steps_per_mm: float, max_speed: float) -> None:
        if not isfinite(steps_per_mm) or steps_per_mm <= 0:
            raise ValueError("steps_per_mm must be a positive finite number")
        if not isfinite(max_speed) or max_speed <= 0:
            raise ValueError("max_speed must be a positive finite number")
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
        if direction not in ("UP", "DOWN"):
            raise ValueError("direction must be UP or DOWN")
        if not isfinite(distance) or not isfinite(speed) or distance <= 0 or speed <= 0:
            raise ValueError("distance and speed must be positive finite numbers")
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
    """Open-loop, timed TMC2209 velocity control over the shared UART bus.

    Moves are relative and time-based; without STEP/DIR feedback or endstops the stage must
    be homed mechanically before use and position accuracy is not guaranteed.
    """

    def __init__(self) -> None:
        self.driver = TMC2209.from_environment("FOCUS")
        self.driver.probe()
        self._until = 0.0

    def configure(self, steps_per_mm: float, max_speed: float) -> None:
        super().configure(steps_per_mm, max_speed)
        self.driver.configure_driver()

    def move(self, direction: str, distance: float, speed: float) -> float:
        if direction not in ("UP", "DOWN"):
            raise ValueError("direction must be UP or DOWN")
        if not isfinite(distance) or not isfinite(speed) or distance <= 0 or speed <= 0:
            raise ValueError("distance and speed must be positive finite numbers")
        if speed > self.max_speed:
            speed = self.max_speed
        duration = distance / speed
        microsteps_per_mm = self.steps_per_mm * self.driver.microsteps_per_full_step
        velocity = velocity_value(speed * microsteps_per_mm, self.driver.clock_hz)
        if velocity == 0:
            raise ValueError("requested focus speed is below the TMC2209's minimum velocity")
        if direction == "DOWN":
            velocity = -velocity
        self.driver.set_velocity(velocity)
        self._until = time.monotonic() + duration
        return duration

    def at_goal(self) -> bool:
        if self._until and time.monotonic() >= self._until:
            self.stop()
        return self._until == 0.0

    def release(self) -> None:
        self.stop()

    def stop(self) -> None:
        self.driver.stop()
        self._until = 0.0

    def close(self) -> None:
        self.driver.close()


class Tmc5160Focus(FocusHAL):
    """Unselected upstream TMC5160/SPI implementation, retained as a calibration reference."""

    def __init__(self) -> None:
        from motor.motor import Motor

        self.focus_stepper = Motor(pin=5, spi_bus=0, spi_device=1)
        self.focus_stepper.acceleration = 1000
        self.focus_stepper.deceleration = self.focus_stepper.acceleration

    def configure(self, steps_per_mm: float, max_speed: float) -> None:
        super().configure(steps_per_mm, max_speed)
        self.focus_stepper.speed = int(max_speed * steps_per_mm * 256)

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
