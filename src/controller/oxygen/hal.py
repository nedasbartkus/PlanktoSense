# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Dissolved oxygen + temperature hardware abstraction.

Hardware: PyroScience TOFTC2 (optical O2 + temperature).
Interface: TBD: PyroScience modules usually talk a UART/USB-serial ASCII protocol (e.g. /dev/ttyUSB*); confirm with the TOFTC2 manual.
"""

import math
import random
import time
from typing import Any

from planktosense_common import SensorHAL


class OxygenHAL(SensorHAL):
    """read() returns {o2, temperature} (units in main.py OxygenService.units)."""


class MockOxygen(OxygenHAL):
    """Plausible fake values with a slow drift and some noise."""

    def read(self) -> dict[str, Any]:
        t = time.time()
        return {
            "o2": round(97.0 + 1.5 * math.sin(t / 60) + random.gauss(0, 0.1), 2),
            "temperature": round(15.0 + 0.3 * math.sin(t / 300) + random.gauss(0, 0.02), 3),
        }

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"calibrated": True, "mock": True, **params}


class RealOxygen(OxygenHAL):
    """PyroScience TOFTC2 (optical O2 + temperature).

    TODO(oxygen): open the serial port and configure the TOFTC2 (baud rate, channel)
    TODO(oxygen): read: trigger a measurement and parse O2 + temperature
    TODO(oxygen): calibrate: 0% / 100% air saturation calibration procedure
    TODO(oxygen): decide the O2 unit to publish (%air_sat, hPa, umol/L) and update units + schema
    """

    def open(self) -> None:
        # TODO(oxygen): open the device here; import driver libraries lazily (pyserial, smbus2...)
        pass

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("RealOxygen.read")

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("RealOxygen.calibrate")
