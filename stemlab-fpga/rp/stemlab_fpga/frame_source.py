"""Frame sources for simulated and, once specified, hardware acquisition."""

import time
from abc import ABC, abstractmethod
from typing import Optional

import numpy as np

from . import N_PIXELS


class FrameSource(ABC):
    """Source of one-dimensional uint16 pixel frames."""

    def __init__(self, n_pixels: int = N_PIXELS) -> None:
        if n_pixels <= 0:
            raise ValueError("n_pixels must be positive")
        self.n_pixels = n_pixels

    @abstractmethod
    def open(self) -> None:
        """Prepare the source for acquisition."""

    @abstractmethod
    def close(self) -> None:
        """Release source resources."""

    @abstractmethod
    def read_frame(self, timeout: Optional[float] = None) -> np.ndarray:
        """Block for a frame, or raise TimeoutError if timeout expires."""


class SimulatedSource(FrameSource):
    """Generate a plausible spectrum with peaks, a baseline and sensor noise."""

    def __init__(
        self,
        n_pixels: int = N_PIXELS,
        line_rate_hz: float = 10.0,
        seed: Optional[int] = None,
    ) -> None:
        super().__init__(n_pixels=n_pixels)
        if line_rate_hz <= 0:
            raise ValueError("line_rate_hz must be positive")
        self.line_rate_hz = float(line_rate_hz)
        self._random = np.random.default_rng(seed)
        self._next_frame_time: Optional[float] = None

    def open(self) -> None:
        self._next_frame_time = time.monotonic()

    def close(self) -> None:
        self._next_frame_time = None

    def read_frame(self, timeout: Optional[float] = None) -> np.ndarray:
        if self._next_frame_time is None:
            raise RuntimeError("source is not open")
        if timeout is not None and timeout < 0:
            raise ValueError("timeout must not be negative")

        now = time.monotonic()
        wait_s = max(0.0, self._next_frame_time - now)
        if timeout is not None and wait_s > timeout:
            raise TimeoutError("no simulated frame became ready before timeout")
        if wait_s:
            time.sleep(wait_s)

        self._next_frame_time = time.monotonic() + 1.0 / self.line_rate_hz
        x = np.arange(self.n_pixels, dtype=np.float64)
        spectrum = 450.0 + 80.0 * x / max(1, self.n_pixels - 1)
        for center, height, width in (
            (0.22 * self.n_pixels, 900.0, 0.025 * self.n_pixels),
            (0.56 * self.n_pixels, 1600.0, 0.018 * self.n_pixels),
            (0.81 * self.n_pixels, 700.0, 0.035 * self.n_pixels),
        ):
            spectrum += height * np.exp(-0.5 * ((x - center) / width) ** 2)
        spectrum += self._random.normal(0.0, 8.0, size=self.n_pixels)
        return np.clip(np.rint(spectrum), 0, np.iinfo(np.uint16).max).astype(
            np.uint16
        )


class HardwareSource(FrameSource):
    """Placeholder for the FPGA interface, which has not been specified."""

    _INTERFACE_TODO = (
        "TODO(interface): provide the bitstream/overlay loading method; register "
        "map; DMA buffer address, size and cache/ownership rules; frame-ready "
        "trigger and detection; pixel count, sample width, byte order and units; "
        "FPGA dark-subtraction/averaging behavior; test-pattern mode; and "
        "expected line rate."
    )

    def open(self) -> None:
        raise NotImplementedError(self._INTERFACE_TODO)

    def close(self) -> None:
        raise NotImplementedError(self._INTERFACE_TODO)

    def read_frame(self, timeout: Optional[float] = None) -> np.ndarray:
        raise NotImplementedError(self._INTERFACE_TODO)
