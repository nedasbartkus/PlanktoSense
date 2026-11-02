# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Dissolved oxygen + temperature service: sensor/oxygen -> status/oxygen, data/oxygen.

All logic is in planktosense_common.SensorService (start/stop/calibrate/configuration and
the acquisition loop); this file only declares the device. See README.md.
"""

from planktosense_common import SensorService, select_hal

from .hal import MockOxygen, RealOxygen


class OxygenService(SensorService):
    name = "oxygen"
    units = {"o2": "%air_sat", "temperature": "degC"}
    default_sample_interval = 1.0


def main():
    OxygenService(select_hal(MockOxygen, RealOxygen)).run()


if __name__ == "__main__":
    main()
