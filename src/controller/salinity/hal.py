# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Salinity / conductivity hardware abstraction.

Hardware: inductive conductivity sensor (model TBD).
Interface: TBD.
"""

import math
import random
import time
from typing import Any

from planktosense_common import SensorHAL


class SalinityHAL(SensorHAL):
    """read() returns {salinity, conductivity, temperature} (units in main.py SalinityService.units)."""


class MockSalinity(SalinityHAL):
    """Plausible fake values with a slow drift and some noise."""

    def read(self) -> dict[str, Any]:
        t = time.time()
        conductivity = 42.0 + 0.2 * math.sin(t / 200) + random.gauss(0, 0.02)
        return {
            "salinity": round(conductivity * 0.83, 3),
            "conductivity": round(conductivity, 3),
            "temperature": round(15.0 + random.gauss(0, 0.02), 3),
        }

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"calibrated": True, "mock": True, **params}


class RealSalinity(SalinityHAL):
    """inductive conductivity sensor (model TBD).

    TODO(salinity): choose the sensor and its interface (analog via ADC, RS-485/Modbus, serial)
    TODO(salinity): read: conductivity + temperature; derive salinity (PSS-78) or read it from the sensor
    TODO(salinity): calibrate: standard seawater / KCl calibration
    """

    def open(self) -> None:
        # TODO(salinity): open the device here; import driver libraries lazily (pyserial, smbus2...)
        pass

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("RealSalinity.read")

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("RealSalinity.calibrate")
