# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Pressure (2 sensors) hardware abstraction.

Hardware: 2 pressure sensors in the fluidic path (model TBD).
Interface: TBD (likely I2C or analog via ADC).
"""

import math
import random
import time
from typing import Any

from planktosense_common import SensorHAL


class PressureHAL(SensorHAL):
    """read() returns {p1, p2} (units in main.py PressureService.units)."""


class MockPressure(PressureHAL):
    """Plausible fake values with a slow drift and some noise."""

    def read(self) -> dict[str, Any]:
        t = time.time()
        return {
            "p1": round(101.3 + 0.5 * math.sin(t / 30) + random.gauss(0, 0.05), 3),
            "p2": round(99.8 + 0.5 * math.sin(t / 30) + random.gauss(0, 0.05), 3),
        }

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"calibrated": True, "mock": True, **params}


class RealPressure(PressureHAL):
    """2 pressure sensors in the fluidic path (model TBD).

    TODO(pressure): choose the sensors, bus and addresses
    TODO(pressure): read: both sensors in one call so p1/p2 share a timestamp
    TODO(pressure): calibrate: zero offset
    """

    def open(self) -> None:
        # TODO(pressure): open the device here; import driver libraries lazily (pyserial, smbus2...)
        pass

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("RealPressure.read")

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("RealPressure.calibrate")
