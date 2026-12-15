# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Pump HAL with mock timing and open-loop TMC2209 UART implementations."""

import time
from abc import ABC, abstractmethod
from math import isfinite

from motor.tmc2209 import TMC2209, velocity_value

"""Step forward"""
FORWARD = 1
""""Step backward"""
BACKWARD = 2


class PumpHAL(ABC):
    """Moves a volume of liquid. Units: mL and mL/min, as on the MQTT API."""

    def configure(self, steps_per_ml: float, max_speed: float) -> None:
        """Called at startup and on set-configuration with the hardware.json calibration."""
        if not isfinite(steps_per_ml) or steps_per_ml <= 0:
            raise ValueError("steps_per_ml must be a positive finite number")
        if not isfinite(max_speed) or max_speed <= 0:
            raise ValueError("max_speed must be a positive finite number")
        self.steps_per_ml = steps_per_ml
        self.max_speed = max_speed

    @abstractmethod
    def move(self, direction: str, volume: float, flowrate: float) -> float:
        """Start pumping (non-blocking). direction is FORWARD/BACKWARD.

        Returns the expected duration in seconds (published as status/pump "duration").
        """

    @abstractmethod
    def at_goal(self) -> bool:
        """True when the last move has finished."""

    @abstractmethod
    def release(self) -> None:
        """De-energise the motor after a completed move."""

    @abstractmethod
    def stop(self) -> None:
        """Emergency stop."""


class MockPump(PumpHAL):
    def __init__(self) -> None:
        self._until = 0.0

    def move(self, direction: str, volume: float, flowrate: float) -> float:
        if direction not in ("FORWARD", "BACKWARD"):
            raise ValueError("direction must be FORWARD or BACKWARD")
        if not isfinite(volume) or not isfinite(flowrate) or volume <= 0 or flowrate <= 0:
            raise ValueError("volume and flowrate must be positive finite numbers")
        duration = volume / flowrate * 60
        self._until = time.monotonic() + duration
        return duration

    def at_goal(self) -> bool:
        return time.monotonic() >= self._until

    def release(self) -> None:
        pass

    def stop(self) -> None:
        self._until = 0.0


class RealPump(PumpHAL):
    """Open-loop, timed TMC2209 velocity control over the shared UART bus."""

    IRUN = 18
    IHOLD = 4
    MRES = 4

    def __init__(self) -> None:
        self.driver = TMC2209.from_environment("PUMP")
        self.driver.probe()
        self._until = 0.0

    def configure(self, steps_per_ml: float, max_speed: float) -> None:
        super().configure(steps_per_ml, max_speed)
        self.driver.configure_driver(irun=self.IRUN, ihold=self.IHOLD, mres=self.MRES)

    def move(self, direction: str, volume: float, flowrate: float) -> float:
        if direction not in ("FORWARD", "BACKWARD"):
            raise ValueError("direction must be FORWARD or BACKWARD")
        if not isfinite(volume) or not isfinite(flowrate) or volume <= 0 or flowrate <= 0:
            raise ValueError("volume and flowrate must be positive finite numbers")
        if flowrate > self.max_speed:
            flowrate = self.max_speed
        duration = volume / flowrate * 60
        microsteps_per_second = (
            flowrate * self.steps_per_ml * self.driver.microsteps_per_full_step / 60
        )
        velocity = velocity_value(microsteps_per_second, self.driver.clock_hz)
        if velocity == 0:
            raise ValueError("requested flowrate is below the TMC2209's minimum velocity")
        if direction == "BACKWARD":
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


class Tmc5160Pump(PumpHAL):
    """Unselected upstream TMC5160/SPI implementation, retained as a calibration reference."""

    # TMC5160 velocity conversion factor
    # The TMC5160 uses internal velocity units: actual_velocity = VMAX * (fCLK / 2^24)
    # With internal oscillator (~12 MHz), we need to multiply desired speed by 2^24/fCLK
    TMC5160_VELOCITY_FACTOR = 1.398

    def __init__(self) -> None:
        from motor.motor import Motor

        self.pump_stepper = Motor(pin=23, spi_bus=0, spi_device=0)
        self.pump_stepper.acceleration = 2000
        self.pump_stepper.deceleration = self.pump_stepper.acceleration

    def configure(self, steps_per_ml: float, max_speed: float) -> None:
        super().configure(steps_per_ml, max_speed)
        self.pump_stepper.speed = int(
            max_speed * steps_per_ml * 256 / 60 * self.TMC5160_VELOCITY_FACTOR
        )

    def move(self, direction: str, volume: float, flowrate: float) -> float:
        # TMC5160 is configured for 256 microsteps
        nb_steps = round(self.steps_per_ml * volume * 256)
        steps_per_second = flowrate * self.steps_per_ml * 256 / 60
        self.pump_stepper.speed = int(steps_per_second * self.TMC5160_VELOCITY_FACTOR)

        if direction == "FORWARD":
            self.pump_stepper.go(FORWARD, nb_steps)
        elif direction == "BACKWARD":
            self.pump_stepper.go(BACKWARD, nb_steps)
        return nb_steps / steps_per_second

    def at_goal(self) -> bool:
        # FIXME: We should NOT poll spi
        # instead we should configure DIAG0 or DIAG1
        # to change state when the motor is at at goal
        # see https://github.com/fairscope/PlanktoScope/issues/836
        return bool(self.pump_stepper.at_goal())

    def release(self) -> None:
        self.pump_stepper.release()

    def stop(self) -> None:
        self.pump_stepper.shutdown()
