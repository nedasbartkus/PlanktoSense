# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""pH hardware abstraction.

Hardware: PyroScience pH flow-through cell.
Interface: TBD: PyroScience reader module, likely the same serial protocol as oxygen.
"""

import math
import random
import time
from typing import Any

from planktosense_common import SensorHAL


class PhHAL(SensorHAL):
    """read() returns {ph, temperature} (units in main.py PhService.units)."""


class MockPh(PhHAL):
    """Plausible fake values with a slow drift and some noise."""

    def read(self) -> dict[str, Any]:
        t = time.time()
        return {
            "ph": round(8.05 + 0.02 * math.sin(t / 120) + random.gauss(0, 0.005), 3),
            "temperature": round(15.0 + random.gauss(0, 0.02), 3),
        }

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"calibrated": True, "mock": True, **params}


class RealPh(PhHAL):
    """PyroScience pH flow-through cell.

    TODO(ph): open the reader (shared module with oxygen? then coordinate serial access)
    TODO(ph): read: pH + temperature compensation
    TODO(ph): calibrate: buffer calibration procedure
    """

    def open(self) -> None:
        # TODO(ph): open the device here; import driver libraries lazily (pyserial, smbus2...)
        pass

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("RealPh.read")

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("RealPh.calibrate")
