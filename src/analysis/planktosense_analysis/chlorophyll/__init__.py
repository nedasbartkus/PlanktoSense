# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Pluggable chlorophyll estimation methods.

``get_method("fluorescence")`` / ``get_method("absorbance")``; ``METHOD_NAMES`` lists them.
"""

from typing import Any

from .absorbance import AbsorbanceConfig, AbsorbanceMultiWavelength
from .base import ChlorophyllMethod, ChlorophyllResult, RelativeEstimate
from .calibration import UG_PER_L, ChlorophyllCalibration
from .fluorescence import FluorescenceBandIntegral, FluorescenceConfig

METHODS: dict[str, type[ChlorophyllMethod[Any]]] = {
    FluorescenceBandIntegral.name: FluorescenceBandIntegral,
    AbsorbanceMultiWavelength.name: AbsorbanceMultiWavelength,
}
METHOD_NAMES = tuple(METHODS)


def get_method(name: str) -> ChlorophyllMethod[Any]:
    try:
        return METHODS[name]()
    except KeyError:
        raise ValueError(f"unknown chlorophyll method {name!r}; known: {METHOD_NAMES}") from None


__all__ = [
    "METHODS",
    "METHOD_NAMES",
    "UG_PER_L",
    "AbsorbanceConfig",
    "AbsorbanceMultiWavelength",
    "ChlorophyllCalibration",
    "ChlorophyllMethod",
    "ChlorophyllResult",
    "FluorescenceBandIntegral",
    "FluorescenceConfig",
    "RelativeEstimate",
    "get_method",
]
