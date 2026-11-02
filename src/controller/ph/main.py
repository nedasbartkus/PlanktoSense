# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""pH service: sensor/ph -> status/ph, data/ph.

All logic is in planktosense_common.SensorService (start/stop/calibrate/configuration and
the acquisition loop); this file only declares the device. See README.md.
"""

from planktosense_common import SensorService, select_hal

from .hal import MockPh, RealPh


class PhService(SensorService):
    name = "ph"
    units = {"ph": "pH", "temperature": "degC"}
    default_sample_interval = 1.0


def main():
    PhService(select_hal(MockPh, RealPh)).run()


if __name__ == "__main__":
    main()
