# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""DRV8231A bubbler motor control using one PWM and two direction inputs."""

from abc import ABC, abstractmethod

from linux_hardware import GPIOOutput, PWMOutput, gpio_from_environment, pwm_from_environment

PWM_FREQUENCY_HZ = 25_000


class BubblerHAL(ABC):
    @abstractmethod
    def get_value(self) -> float: ...

    @abstractmethod
    def set_value(self, value: float, direction: str = "FORWARD") -> None: ...

    @abstractmethod
    def off(self) -> None: ...

    @abstractmethod
    def is_off(self) -> bool: ...

    def save(self) -> None: ...

    def close(self) -> None: ...


class MockBubbler(BubblerHAL):
    def __init__(self) -> None:
        self._value = 0.0
        self._direction = "FORWARD"

    def get_value(self) -> float:
        return self._value

    def set_value(self, value: float, direction: str = "FORWARD") -> None:
        self._value = max(0.0, min(value, 1.0))
        self._direction = direction

    def off(self) -> None:
        self._value = 0.0

    def is_off(self) -> bool:
        return self._value == 0.0


class RealBubbler(BubblerHAL):
    """DRV8231A driver; pin/channel IDs must match the Rock 5B device tree."""

    def __init__(self) -> None:
        self.pwm: PWMOutput | None = None
        self.in1: GPIOOutput | None = None
        self.in2: GPIOOutput | None = None
        try:
            self.pwm = pwm_from_environment("BUBBLER", PWM_FREQUENCY_HZ)
            self.in1 = gpio_from_environment("BUBBLER_IN1")
            self.in2 = gpio_from_environment("BUBBLER_IN2")
        except Exception:
            self.close()
            raise
        self._value = 0.0
        self._direction = "FORWARD"

    def get_value(self) -> float:
        return self._value

    def set_value(self, value: float, direction: str = "FORWARD") -> None:
        if not 0 <= value <= 1:
            raise ValueError("bubbler value must be between 0 and 1")
        if direction not in ("FORWARD", "BACKWARD"):
            raise ValueError("direction must be FORWARD or BACKWARD")
        assert self.pwm is not None and self.in1 is not None and self.in2 is not None
        self.in1.write(False)
        self.in2.write(False)
        if value == 0:
            self.pwm.set_duty(0)
            self._value = 0.0
            return

        # The DRV8231A input pair selects direction; PWM low time sets motor duty.
        self.pwm.set_duty(1.0 - value)
        if direction == "FORWARD":
            self.in1.write(True)
        else:
            self.in2.write(True)
        self._value = value
        self._direction = direction

    def off(self) -> None:
        self._value = 0.0
        if self.pwm is not None:
            self.pwm.set_duty(0.0)
        if self.in1 is not None:
            self.in1.write(False)
        if self.in2 is not None:
            self.in2.write(False)

    def is_off(self) -> bool:
        return self._value == 0.0

    def close(self) -> None:
        self.off()
        for resource in (self.pwm, self.in1, self.in2):
            if resource is not None:
                resource.close()
        self.pwm = None
        self.in1 = None
        self.in2 = None
