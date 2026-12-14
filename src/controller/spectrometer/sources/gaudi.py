# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Gaudi Labs fiber spectrometer kit (USB camera based). STUB.

The kit images a diffraction pattern on a USB camera; a spectrum is one row (or the mean of a
band of rows) of each video frame.

TODO(spectrometer-hw): implement once the kit arrives:
  * open the camera lazily (OpenCV ``cv2.VideoCapture`` or v4l2; add the library to the
    ``hardware`` dependency group, never import it at module level),
  * choose the row band of the spectrum (config: ``GAUDI_ROWS=start:end``) and sum it to one
    line per frame; convert to uint16 (camera full scale = 255 or 1023 x rows),
  * map exposure to ``integration_time_us`` (``CAP_PROP_EXPOSURE``) and reject unsupported
    values; the kit has no LED control: ``light_channel`` must be 0 or an external LED,
  * fit a wavelength calibration with ``fit_wavelength_calibration`` (CFL / Hg lines),
  * frame counter = local counter, timestamp = capture time.
"""

from typing import Any

from loguru import logger

from planktosense_analysis.spectrum import AcquisitionSettings

from ..hal import FrameBatch, FrameSource, LinkState, LinkStats, SourceInfo


class GaudiLabsFrameSource(FrameSource):
    kind = "gaudi"

    def __init__(self, device: str = "/dev/video0") -> None:
        self.device = device

    def open(self) -> None:
        logger.warning(f"GaudiLabsFrameSource({self.device}) is a stub; no frames will arrive")

    def info(self) -> SourceInfo:
        return SourceInfo(kind=self.kind, device=f"gaudi-labs ({self.device})", connected=False)

    def apply_settings(self, settings: AcquisitionSettings, timeout: float = 5.0) -> int:
        raise NotImplementedError("GaudiLabsFrameSource.apply_settings")

    def start_stream(self, timeout: float = 5.0) -> None:
        raise NotImplementedError("GaudiLabsFrameSource.start_stream")

    def stop_stream(self, timeout: float = 5.0) -> None:
        """Nothing to stop yet."""

    def read_frames(self, max_frames: int, timeout: float) -> FrameBatch:
        raise NotImplementedError("GaudiLabsFrameSource.read_frames")

    def stats(self) -> LinkStats:
        return LinkStats(link=LinkState.NOT_IMPLEMENTED)

    def get_configuration(self) -> dict[str, Any]:
        return {"source": self.kind, "device": self.device}
