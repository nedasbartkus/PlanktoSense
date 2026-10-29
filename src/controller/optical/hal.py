# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Optical absorbance (3 photodiodes + 620 nm LEDs) hardware abstraction.

Hardware: 3 photodiodes with 620 nm LEDs (ADC and LED driver TBD).
Interface: TBD (ADC on I2C/SPI, LED via GPIO/PWM).
"""

import math
import random
import time
from typing import Any

from planktosense_common import SensorHAL


class OpticalHAL(SensorHAL):
    """read() returns {pd1, pd2, pd3, led_on} (units in main.py OpticalService.units)."""


class MockOptical(OpticalHAL):
    """Plausible fake values with a slow drift and some noise."""

    def __init__(self) -> None:
        self.config: dict[str, Any] = {"led_on": True, "led_current_ma": 20.0}

    def get_configuration(self) -> dict[str, Any]:
        return dict(self.config)

    def set_configuration(self, config: dict[str, Any]) -> dict[str, Any]:
        unknown = set(config) - set(self.config)
        if unknown:
            raise ValueError(f"unknown configuration keys: {sorted(unknown)}")
        self.config.update(config)
        return dict(self.config)

    def read(self) -> dict[str, Any]:
        t = time.time()
        on = self.config["led_on"]
        level = 1.2 if on else 0.01
        return {
            "pd1": round(level + random.gauss(0, 0.002), 4),
            "pd2": round(level * 0.97 + random.gauss(0, 0.002), 4),
            "pd3": round(level * 0.33 + 0.02 * math.sin(t / 45) + random.gauss(0, 0.002), 4),
            "led_on": on,
        }

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"calibrated": True, "mock": True, **params}


class RealOptical(OpticalHAL):
    """3 photodiodes with 620 nm LEDs (ADC and LED driver TBD).

    TODO(optical): choose the ADC and LED driver; read the 3 photodiodes
    TODO(optical): set_configuration: switch the 620 nm LEDs / set the current
    TODO(optical): calibrate: dark and blank (reference) readings
    """

    def open(self) -> None:
        # TODO(optical): open the device here; import driver libraries lazily (pyserial, smbus2...)
        pass

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("RealOptical.read")

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("RealOptical.calibrate")
