# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""A fake camera backend for the Gaudi Labs source tests (no camera, no OpenCV)."""

import threading
import time
from pathlib import Path

import numpy as np

from spectrometer.config import GaudiConfig
from spectrometer.sources.gaudi_camera import CameraError

FIXTURE = Path(__file__).parent / "fixtures" / "gaudi_synthetic.npz"
WIDTH, HEIGHT = 320, 96
ROWS = (40, 52)
EXTENT = (30, 290)
BLUE, SECOND = 60, 250


def small_config(**kw: object) -> GaudiConfig:
    """Config for the 320 x 96 synthetic frames; fast intervals for the tests."""
    values: dict[str, object] = {
        "rows": ROWS,
        "extent": EXTENT,
        "integration_time_us": 10_000,  # the FakeBackend's levels are for 10 ms
        "n_average": 4,
        "settle_frames": 0,
        "live_interval_s": 0.01,
        "frame_interval_s": 0.05,
        **kw,
    }
    return GaudiConfig(**values)  # type: ignore[arg-type]


def scene(level: int = 100, dark: int = 5) -> np.ndarray:
    """A (HEIGHT, WIDTH) uint8 image: dark level, a band on ROWS with a peak at BLUE."""
    img = np.full((HEIGHT, WIDTH), dark, np.uint8)
    img[ROWS[0] : ROWS[1], EXTENT[0] : EXTENT[1]] = dark + 10
    img[ROWS[0] : ROWS[1], BLUE - 2 : BLUE + 3] = level
    img[ROWS[0] : ROWS[1], SECOND - 2 : SECOND + 3] = dark + 30
    return img


class FakeBackend:
    """Frames from ``image`` at ``fps``; ``unplugged`` / ``busy`` make it fail like a camera."""

    description = "gaudi-labs fake"

    def __init__(self, image: np.ndarray | None = None, fps: float = 500.0) -> None:
        self.image = scene() if image is None else image
        self.height, self.width = self.image.shape
        self.fps = fps
        self.unplugged = False
        self.busy = False
        self.is_open = False
        self.opens: list[int] = []
        self.exposures: list[int] = []
        self.flushed: list[int] = []
        self.lock = threading.Lock()

    def open(self, exposure: int) -> None:
        if self.busy:
            raise CameraError("cannot open the camera: is another program using the camera?")
        if self.unplugged:
            raise CameraError("camera path does not exist")
        self.opens.append(exposure)
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def set_exposure(self, exposure: int) -> None:
        self.exposures.append(exposure)

    def exposure_limits(self) -> tuple[int, int]:
        return 50, 10_000

    def flush(self, n: int) -> None:
        self.flushed.append(n)

    def read(self, timeout: float, want_bgr: bool) -> tuple[np.ndarray, np.ndarray | None]:
        time.sleep(1.0 / self.fps)
        if self.unplugged:
            raise CameraError("no frame: camera unplugged")
        with self.lock:
            y = self.image.copy()
        bgr = np.repeat(y[..., None], 3, axis=-1) if want_bgr else None
        return y, bgr
