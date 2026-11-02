# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Spectrometer service (PLACEHOLDER): sensor/spectrometer -> status/spectrometer,
data/spectrometer/chunk, data/spectrometer/preview.

Raw spectra are written to files (SPECTRA_DIR, default /data/spectra); only metadata and a
low-rate downsampled preview go over MQTT. See README.md.
"""

import asyncio
import os
import time
from pathlib import Path
from typing import Any

from planktosense_common import SensorService, select_hal

from .hal import MockSpectrometer, RealSpectrometer, SpectrometerHAL

#: Maximum number of points in data/spectrometer/preview.
PREVIEW_POINTS = 256


def downsample(values: list[float], points: int = PREVIEW_POINTS) -> list[float]:
    """Average consecutive bins down to at most `points` values."""
    if len(values) <= points:
        return list(values)
    step = len(values) / points
    return [
        sum(values[int(i * step) : int((i + 1) * step)])
        / max(1, int((i + 1) * step) - int(i * step))
        for i in range(points)
    ]


class SpectrometerService(SensorService):
    name = "spectrometer"
    data_subtopics = ("chunk", "preview")
    default_sample_interval = 1.0

    hal: SpectrometerHAL

    def __init__(self, hal: SpectrometerHAL) -> None:
        super().__init__(hal)
        data_path = os.environ.get("PLANKTOSENSE_DATA_PATH", "/data")
        self.spectra_dir = Path(os.environ.get("SPECTRA_DIR", os.path.join(data_path, "spectra")))
        self.preview_interval = float(os.environ.get("PREVIEW_INTERVAL", "2.0"))
        self._last_preview = 0.0

    async def acquire_once(self) -> None:
        chunk = await asyncio.to_thread(self.hal.read_chunk, self.spectra_dir)
        await self.publish(
            self.data_topic("chunk"),
            {
                "path": chunk.path,
                "t_start": chunk.t_start,
                "t_end": chunk.t_end,
                "n_spectra": chunk.n_spectra,
            },
        )
        now = time.monotonic()
        if now - self._last_preview >= self.preview_interval:
            self._last_preview = now
            wavelengths = await asyncio.to_thread(self.hal.wavelengths)
            await self.publish_data(
                {
                    "wavelength_nm": [round(w, 2) for w in downsample(wavelengths)],
                    "counts": [round(c, 1) for c in downsample(chunk.last_spectrum)],
                },
                {"wavelength_nm": "nm", "counts": "counts"},
                subtopic="preview",
            )

    async def handle_get_configuration(self, payload: dict[str, Any]) -> Any:
        config = await super().handle_get_configuration(payload)
        return {
            **config,
            "spectra_dir": str(self.spectra_dir),
            "preview_interval": self.preview_interval,
        }


def main():
    SpectrometerService(select_hal(MockSpectrometer, RealSpectrometer)).run()


if __name__ == "__main__":
    main()
