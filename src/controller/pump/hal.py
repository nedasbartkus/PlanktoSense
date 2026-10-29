# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Pump hardware abstraction.

HAL=mock -> MockPump (simulated timing), HAL=real -> RealPump (TMC2209 over UART, TODO).
Tmc5160Pump is the upstream PlanktoScope driver (TMC5160 over SPI), kept for reference.
"""

import time
from abc import ABC, abstractmethod

"""Step forward"""
FORWARD = 1
""""Step backward"""
BACKWARD = 2


class PumpHAL(ABC):
    """Moves a volume of liquid. Units: mL and mL/min, as on the MQTT API."""

    def configure(self, steps_per_ml: float, max_speed: float) -> None:
        """Called at startup and on set-configuration with the hardware.json calibration."""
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
    """2x TMC2209 stepper drivers over UART on the Rock 5B.

    TODO(pump): implement with pyserial (TMC2209 single-wire UART, e.g. /dev/ttyS*).
    - choose microstepping and convert mL -> steps with self.steps_per_ml
    - start the move, report the expected duration
    - at_goal: poll the driver or use the INDEX/DIAG pin instead of busy-polling
    TODO(pump): DFRobot DFR0523 peristaltic pump is on the order list. If it is used, it
    belongs behind this same PumpHAL (same actuator/pump topic), not in a second service.
    """

    def __init__(self) -> None:
        # TODO(pump): open the UART here (lazy import of serial so mock mode needs no pyserial).
        pass

    def move(self, direction: str, volume: float, flowrate: float) -> float:
        raise NotImplementedError("RealPump.move (TMC2209 UART driver)")

    def at_goal(self) -> bool:
        raise NotImplementedError("RealPump.at_goal (TMC2209 UART driver)")

    def release(self) -> None:
        raise NotImplementedError("RealPump.release (TMC2209 UART driver)")

    def stop(self) -> None:
        raise NotImplementedError("RealPump.stop (TMC2209 UART driver)")


class Tmc5160Pump(PumpHAL):
    """Upstream PlanktoScope pump driver: TMC5160 over SPI (Raspberry Pi HAT).

    Moved here unchanged from upstream pump/main.py. Not selectable with HAL=...; kept as
    reference for the TMC2209 driver. TODO(pump): delete once RealPump works.
    """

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
