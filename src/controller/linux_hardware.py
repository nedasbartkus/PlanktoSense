# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Rock 5B Linux PWM/GPIO helpers. Imports stay lazy so mock mode needs no GPIO library."""

import os
from typing import Any


def required_int(name: str) -> int:
    value = os.environ.get(name)
    if value is None or value == "":
        raise RuntimeError(f"{name} must be set to the Rock 5B PWM/GPIO mapping")
    try:
        return int(value, 0)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer") from exc


def required_path(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"{name} must be set to the Rock 5B GPIO chip path")
    return value


def required_float(name: str) -> float:
    value = os.environ.get(name)
    if value is None or value == "":
        raise RuntimeError(f"{name} must be set")
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number") from exc


class PWMOutput:
    def __init__(self, chip: int, channel: int, frequency: float) -> None:
        if frequency <= 0:
            raise ValueError("PWM frequency must be positive")
        from periphery import PWM

        self.pwm: Any = PWM(chip, channel)
        try:
            self.pwm.period = 1.0 / frequency
            self.pwm.duty_cycle = 0.0
            self.pwm.enable()
        except Exception:
            self.pwm.close()
            raise

    def set_duty(self, duty: float) -> None:
        self.pwm.duty_cycle = max(0.0, min(duty, 1.0))

    def set_pulse_width(self, pulse_width: float) -> None:
        if pulse_width < 0 or pulse_width > self.pwm.period:
            raise ValueError("pulse width must be within the PWM period")
        self.pwm.duty_cycle = pulse_width / self.pwm.period

    def close(self) -> None:
        self.pwm.duty_cycle = 0.0
        self.pwm.disable()
        self.pwm.close()


class GPIOOutput:
    def __init__(self, chip_path: str, line: int) -> None:
        from periphery import GPIO

        self.gpio: Any = GPIO(chip_path, line, "out")

    def write(self, value: bool) -> None:
        self.gpio.write(value)

    def close(self) -> None:
        self.gpio.write(False)
        self.gpio.close()


def pwm_from_environment(name: str, frequency: float) -> PWMOutput:
    return PWMOutput(
        required_int(f"{name}_PWM_CHIP"),
        required_int(f"{name}_PWM_CHANNEL"),
        frequency,
    )


def gpio_from_environment(name: str) -> GPIOOutput:
    return GPIOOutput(
        required_path(f"{name}_GPIOCHIP"),
        required_int(f"{name}_GPIO_LINE"),
    )
