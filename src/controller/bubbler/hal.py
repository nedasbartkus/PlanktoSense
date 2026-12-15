# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""DRV8231A bubbler motor control using two GPIO inputs and software PWM."""

from abc import ABC, abstractmethod
import threading

from linux_hardware import GPIOOutput, gpio_from_environment

PWM_FREQUENCY_HZ = 50.0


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
    """DRV8231A driver using GPIO lines 15 and 16 from the working manual setup."""

    def __init__(self) -> None:
        self.in1: GPIOOutput | None = None
        self.in2: GPIOOutput | None = None
        self._worker: threading.Thread | None = None
        self._stop_worker = threading.Event()
        try:
            self.in1 = gpio_from_environment("BUBBLER_IN1")
            self.in2 = gpio_from_environment("BUBBLER_IN2")
        except Exception:
            self.close()
            raise
        self._value = 0.0
        self._direction = "FORWARD"
        self.off()

    def get_value(self) -> float:
        return self._value

    def set_value(self, value: float, direction: str = "FORWARD") -> None:
        if not 0 <= value <= 1:
            raise ValueError("bubbler value must be between 0 and 1")
        if direction not in ("FORWARD", "BACKWARD"):
            raise ValueError("direction must be FORWARD or BACKWARD")
        assert self.in1 is not None and self.in2 is not None

        self._stop_software_pwm()
        self._value = value
        self._direction = direction

        if value == 0:
            self.in1.write(False)
            self.in2.write(False)
            return

        self._stop_worker.clear()
        self._worker = threading.Thread(
            target=self._software_pwm_loop,
            args=(value, direction),
            daemon=True,
            name="bubbler-software-pwm",
        )
        self._worker.start()

    def _software_pwm_loop(self, value: float, direction: str) -> None:
        assert self.in1 is not None and self.in2 is not None
        on_time = (1.0 / PWM_FREQUENCY_HZ) * value
        off_time = (1.0 / PWM_FREQUENCY_HZ) - on_time
        active_in1 = direction == "FORWARD"
        active_in2 = direction == "BACKWARD"

        while not self._stop_worker.is_set():
            if value >= 1.0:
                self.in1.write(active_in1)
                self.in2.write(active_in2)
                self._stop_worker.wait(0.02)
                continue

            self.in1.write(active_in1)
            self.in2.write(active_in2)
            if self._stop_worker.wait(on_time):
                break

            self.in1.write(False)
            self.in2.write(False)
            if self._stop_worker.wait(off_time):
                break

    def _stop_software_pwm(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            self._stop_worker.set()
            self._worker.join(timeout=1.0)
        else:
            self._stop_worker.set()
        self._worker = None
        if self.in1 is not None:
            self.in1.write(False)
        if self.in2 is not None:
            self.in2.write(False)

    def off(self) -> None:
        self._value = 0.0
        self._stop_software_pwm()

    def is_off(self) -> bool:
        return self._value == 0.0

    def close(self) -> None:
        self.off()
        for resource in (self.in1, self.in2):
            if resource is not None:
                resource.close()
        self.in1 = None
        self.in2 = None
