# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Classifier service (PLACEHOLDER): sensor/classifier -> status/classifier, data/classifier."""

from planktosense_common import SensorService, select_hal

from .hal import MockClassifier, RealClassifier


class ClassifierService(SensorService):
    name = "classifier"
    units = {"label": "class", "confidence": "1"}
    default_sample_interval = 5.0


def main():
    ClassifierService(select_hal(MockClassifier, RealClassifier)).run()


if __name__ == "__main__":
    main()
