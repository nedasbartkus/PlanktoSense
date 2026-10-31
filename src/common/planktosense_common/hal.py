# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Hardware abstraction layer (HAL) helpers.

Every service defines, in its own ``hal.py``:

* an abstract interface (``class PumpHAL(ABC)``),
* a ``Mock...`` implementation returning plausible fake data,
* a ``Real...`` implementation talking to the hardware (a stub raising
  ``NotImplementedError`` until a teammate writes the driver).

The implementation is picked at startup from the ``HAL`` environment variable
(``mock`` by default, ``real`` on the Rock 5B). Real drivers must import their
hardware libraries lazily (inside ``__init__``/``open``) so mock mode never needs
spidev, pyserial, picamera2, rknn, ...
"""

import os
from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Any, TypeVar

from loguru import logger


class HalMode(StrEnum):
    MOCK = "mock"
    REAL = "real"


def hal_mode() -> HalMode:
    """Return the HAL mode selected by the ``HAL`` environment variable."""
    value = os.environ.get("HAL", HalMode.MOCK).strip().lower()
    try:
        return HalMode(value)
    except ValueError:
        raise ValueError(f"HAL must be 'mock' or 'real', got {value!r}") from None


T = TypeVar("T")


def select_hal(mock_cls: type[T], real_cls: type[T], *args: Any, **kwargs: Any) -> T:
    """Instantiate the mock or real HAL depending on ``HAL``."""
    mode = hal_mode()
    cls = real_cls if mode is HalMode.REAL else mock_cls
    logger.info(f"HAL={mode}: using {cls.__name__}")
    return cls(*args, **kwargs)


class SensorHAL(ABC):
    """Interface shared by all measuring devices driven by ``SensorService``.

    Methods are synchronous on purpose: most drivers (pyserial, smbus, ftdi) are
    blocking. ``SensorService`` calls them through ``asyncio.to_thread``.
    """

    def open(self) -> None:
        """Open the device (serial port, USB handle, ...). Called once at startup."""

    def close(self) -> None:
        """Release the device. Called once at shutdown."""

    @abstractmethod
    def read(self) -> dict[str, Any]:
        """Take one measurement and return ``{quantity: value}``.

        Keys must match the service's ``units`` and the ``data/<name>`` schema.
        """

    def calibrate(self, params: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("calibration is not implemented for this device")

    def get_configuration(self) -> dict[str, Any]:
        return {}

    def set_configuration(self, config: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError("configuration is not implemented for this device")
