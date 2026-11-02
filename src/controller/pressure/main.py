# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Pressure (2 sensors) service: sensor/pressure -> status/pressure, data/pressure.

All logic is in planktosense_common.SensorService (start/stop/calibrate/configuration and
the acquisition loop); this file only declares the device. See README.md.
"""

from planktosense_common import SensorService, select_hal

from .hal import MockPressure, RealPressure


class PressureService(SensorService):
    name = "pressure"
    units = {"p1": "kPa", "p2": "kPa"}
    default_sample_interval = 1.0


def main():
    PressureService(select_hal(MockPressure, RealPressure)).run()


if __name__ == "__main__":
    main()
