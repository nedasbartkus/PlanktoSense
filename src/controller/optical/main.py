# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Optical absorbance (3 photodiodes + 620 nm LEDs) service: sensor/optical -> status/optical, data/optical.

All logic is in planktosense_common.SensorService (start/stop/calibrate/configuration and
the acquisition loop); this file only declares the device. See README.md.
"""

from planktosense_common import SensorService, select_hal

from .hal import MockOptical, RealOptical


class OpticalService(SensorService):
    name = "optical"
    units = {"pd1": "V", "pd2": "V", "pd3": "V", "led_on": "bool"}
    default_sample_interval = 1.0


def main():
    OpticalService(select_hal(MockOptical, RealOptical)).run()


if __name__ == "__main__":
    main()
