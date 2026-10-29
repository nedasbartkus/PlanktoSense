# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Classifier backend abstraction. PLACEHOLDER.

Target: plankton classification on the RK3588 NPU via RKNN (rknn-toolkit-lite2 /
rknnlite, ARM64 only). The model and its input (segmenter object crops) are not decided.
"""

import random
from typing import Any

from planktosense_common import SensorHAL

LABELS = ["copepoda", "diatom", "dinoflagellate", "detritus", "bubble", "other"]


class ClassifierHAL(SensorHAL):
    """read() returns {label, confidence} for the next object to classify."""


class MockClassifier(ClassifierHAL):
    def read(self) -> dict[str, Any]:
        return {"label": random.choice(LABELS), "confidence": round(random.uniform(0.5, 0.99), 3)}


class RealClassifier(ClassifierHAL):
    """TODO(classifier): RKNN on the RK3588 NPU.

    TODO(classifier): open(): `from rknnlite.api import RKNNLite`, load the .rknn model
                      (path from env, e.g. /data/models/classifier.rknn), init_runtime().
    TODO(classifier): decide the input: segmenter crops on /data (status/segmenter/object_id
                      announces them) instead of polling read() on a timer; then this service
                      should subscribe to the segmenter rather than use the sample loop.
    TODO(classifier): publish label + confidence (+ object id) on data/classifier.
    """

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("RealClassifier.read (RKNN inference)")
