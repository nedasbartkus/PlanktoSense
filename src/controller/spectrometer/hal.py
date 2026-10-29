# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Spectrometer hardware abstraction. PLACEHOLDER: the hardware is not decided yet.

Candidates:
* Hamamatsu S11639 linear image sensor read out by an FPGA, streamed over FT232H USB,
* a Gaudi Labs spectrometer kit.

Bulk data rule: the device produces ~19 MB/s. Raw spectra NEVER go over MQTT. The HAL
writes chunk files under the spectra directory; the service only announces them on
data/spectrometer/chunk and publishes a downsampled preview at low rate.
"""

import datetime as dt
import math
import os
import random
import time
from abc import abstractmethod
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from planktosense_common import SensorHAL


@dataclass
class Chunk:
    path: str
    t_start: str
    t_end: str
    n_spectra: int
    #: Last spectrum of the chunk (full resolution), used for the preview.
    last_spectrum: list[float]


def _iso(t: float) -> str:
    return (
        dt.datetime.fromtimestamp(t, dt.UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class SpectrometerHAL(SensorHAL):
    @abstractmethod
    def wavelengths(self) -> list[float]:
        """Wavelength (nm) of each pixel."""

    @abstractmethod
    def read_chunk(self, directory: Path) -> Chunk:
        """Acquire spectra for one chunk, write them to a file in `directory`, return its info.

        Blocking; called in a worker thread.
        """

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("the spectrometer uses read_chunk(), not read()")


class MockSpectrometer(SpectrometerHAL):
    """Fake 2048-pixel spectra (340-1020 nm, like the S11639), uint16 little-endian.

    Writes small chunks (64 spectra = 256 KiB) and keeps only the newest `keep` files so a
    laptop disk does not fill up. The real device will write far more.
    """

    PIXELS = 2048
    SPECTRA_PER_CHUNK = 64

    def __init__(self, keep: int = 20) -> None:
        self.keep = keep
        self._seq = 0

    def wavelengths(self) -> list[float]:
        return [340 + i * (1020 - 340) / (self.PIXELS - 1) for i in range(self.PIXELS)]

    def _spectrum(self, t: float) -> list[float]:
        peak = 600 + 40 * math.sin(t / 30)
        return [
            1000 + 30000 * math.exp(-(((w - peak) / 60) ** 2)) + random.gauss(0, 80)
            for w in self.wavelengths()
        ]

    def read_chunk(self, directory: Path) -> Chunk:
        directory.mkdir(parents=True, exist_ok=True)
        t_start = time.time()
        data = array("H")
        spectrum: list[float] = []
        for _ in range(self.SPECTRA_PER_CHUNK):
            spectrum = self._spectrum(time.time())
            data.extend(max(0, min(65535, int(v))) for v in spectrum)
        t_end = time.time()
        name = f"{_iso(t_start).replace(':', '-')}_{self._seq:06d}.bin"
        self._seq += 1
        path = directory / name
        with open(path, "wb") as f:
            data.tofile(f)
        self._prune(directory)
        return Chunk(str(path), _iso(t_start), _iso(t_end), self.SPECTRA_PER_CHUNK, spectrum)

    def _prune(self, directory: Path) -> None:
        files = sorted(directory.glob("*.bin"), key=os.path.getmtime)
        for old in files[: -self.keep]:
            old.unlink(missing_ok=True)


class RealSpectrometer(SpectrometerHAL):
    """TODO(spectrometer): hardware undecided (S11639 + FPGA + FT232H, or Gaudi Labs kit).

    TODO(spectrometer): open the FT232H (pyftdi / ftd2xx) or vendor SDK, lazily imported.
    TODO(spectrometer): decide the chunk file format (raw uint16 + JSON sidecar? HDF5? npy?)
                        and document it in README.md; keep writes sequential and large.
    TODO(spectrometer): integration time / trigger configuration via set_configuration.
    TODO(spectrometer): dark / reference calibration via calibrate.
    """

    def wavelengths(self) -> list[float]:
        raise NotImplementedError("RealSpectrometer.wavelengths")

    def read_chunk(self, directory: Path) -> Chunk:
        raise NotImplementedError("RealSpectrometer.read_chunk")
