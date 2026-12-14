# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""DFR0523 continuous-rotation servo pump hardware abstraction."""

from abc import ABC, abstractmethod

from linux_hardware import PWMOutput, pwm_from_environment

PWM_FREQUENCY_HZ = 50
STOP_PULSE_SECONDS = 0.0015
MIN_PULSE_SECONDS = 0.0005
MAX_PULSE_SECONDS = 0.0025


class SamplePumpHAL(ABC):
    @abstractmethod
    def get_speed(self) -> float: ...

    @abstractmethod
    def set_speed(self, speed: float) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...


class MockSamplePump(SamplePumpHAL):
    def __init__(self) -> None:
        self.speed = 0.0

    def set_speed(self, speed: float) -> None:
        if not -1 <= speed <= 1:
            raise ValueError("speed must be between -1 and 1")
        self.speed = speed

    def get_speed(self) -> float:
        return self.speed

    def stop(self) -> None:
        self.speed = 0.0

    def close(self) -> None:
        self.stop()


class RealSamplePump(SamplePumpHAL):
    def __init__(self) -> None:
        self.pwm: PWMOutput = pwm_from_environment("SAMPLE_PUMP", PWM_FREQUENCY_HZ)
        self.speed = 0.0
        self.stop()

    def get_speed(self) -> float:
        return self.speed

    def set_speed(self, speed: float) -> None:
        if not -1 <= speed <= 1:
            raise ValueError("speed must be between -1 and 1")
        pulse_width = STOP_PULSE_SECONDS + speed * (
            MAX_PULSE_SECONDS - STOP_PULSE_SECONDS
            if speed >= 0
            else STOP_PULSE_SECONDS - MIN_PULSE_SECONDS
        )
        self.pwm.set_pulse_width(pulse_width)
        self.speed = speed

    def stop(self) -> None:
        self.pwm.set_pulse_width(STOP_PULSE_SECONDS)
        self.speed = 0.0

    def close(self) -> None:
        self.stop()
        self.pwm.close()
