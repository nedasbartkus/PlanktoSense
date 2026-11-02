# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Salinity / conductivity service: sensor/salinity -> status/salinity, data/salinity.

All logic is in planktosense_common.SensorService (start/stop/calibrate/configuration and
the acquisition loop); this file only declares the device. See README.md.
"""

from planktosense_common import SensorService, select_hal

from .hal import MockSalinity, RealSalinity


class SalinityService(SensorService):
    name = "salinity"
    units = {"salinity": "PSU", "conductivity": "mS/cm", "temperature": "degC"}
    default_sample_interval = 1.0


def main():
    SalinityService(select_hal(MockSalinity, RealSalinity)).run()


if __name__ == "__main__":
    main()
