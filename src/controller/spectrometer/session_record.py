# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Session recording of the spectrometer: averaged spectra written to a CSV, row by row.

The session service (``controller/session``) records the camera and the spectrometer side by
side. For the spectrometer it sends ``record-start`` with a session folder; the service then
streams frames and this writer averages them into fixed time bins (``interval_s``, 0.1 s =
10 rows/s by default) and appends one CSV row per bin:

    time_utc, t_unix, t_rel_s, n_frames, integration_time_us, light_channel, settings_id,
    saturated_frames, gaps, px0000[_<nm>nm], px0001..., ...

* Values are the **raw mean counts** of the frames in the bin (no dark subtraction, no /ms),
  so the data can be processed again later. The dark, calibration and settings in use are in
  the ``spectrometer.json`` written next to the CSV.
* A bin never mixes settings: a new ``settings_id`` (exposure, band...) closes the row early.
* ``time_utc`` / ``t_unix`` are the mean receive time of the frames in the bin, on the Rock
  clock; the session service pairs camera images with rows on that clock.
* Snapshot mode (``frames_per_row`` + ``max_rows=1``): one row from that many frames.

Pure file writing, no MQTT, no hardware: tested on its own.
"""

import csv
import io
import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
from numpy.typing import NDArray

from .hal import FrameBatch
from .protocol import FrameFlags

CSV_NAME = "spectrometer.csv"
META_NAME = "spectrometer.json"
FIXED_COLUMNS = (
    "time_utc",
    "t_unix",
    "t_rel_s",
    "n_frames",
    "integration_time_us",
    "light_channel",
    "settings_id",
    "saturated_frames",
    "gaps",
)


def iso_utc(t: float) -> str:
    """Unix time -> ``2026-12-18T18:10:38.503Z``."""
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def pixel_columns(first: int, last: int, wavelengths: NDArray[np.float64] | None) -> list[str]:
    """``px0412_655.31nm`` with a calibration, ``px0412`` without."""
    if wavelengths is None:
        return [f"px{i:04d}" for i in range(first, last)]
    return [f"px{i:04d}_{wavelengths[i]:.2f}nm" for i in range(first, last)]


class SpectrumCsvRecorder:
    """Averages frame batches into time bins and appends them to ``spectrometer.csv``."""

    def __init__(
        self,
        folder: Path,
        *,
        t0: float,
        pixels: tuple[int, int],
        wavelengths: NDArray[np.float64] | None,
        interval_s: float = 0.1,
        frames_per_row: int | None = None,
        max_rows: int | None = None,
        meta: dict[str, Any] | None = None,
    ) -> None:
        if not (interval_s > 0 and math.isfinite(interval_s)):
            raise ValueError("interval_s must be > 0")
        if frames_per_row is not None and frames_per_row < 1:
            raise ValueError("frames_per_row must be >= 1")
        self.folder = folder
        self.path = folder / CSV_NAME
        self.t0 = t0
        self.first, self.last = pixels
        self.interval_s = interval_s
        self.frames_per_row = frames_per_row
        self.max_rows = max_rows
        self.rows = 0
        self.frames = 0
        self.gaps = 0
        self.saturated = 0
        folder.mkdir(parents=True, exist_ok=True)
        if meta is not None:
            meta = {
                **meta,
                "csv": CSV_NAME,
                "interval_s": interval_s,
                "frames_per_row": frames_per_row,
                "pixels": [self.first, self.last],
            }
            (folder / META_NAME).write_text(json.dumps(meta, indent=2, default=str) + "\n")
        self._file = open(self.path, "w", newline="", encoding="utf-8")  # noqa: SIM115
        self._file.write(
            ",".join([*FIXED_COLUMNS, *pixel_columns(self.first, self.last, wavelengths)]) + "\n"
        )
        self._reset_bin()

    # ------------------------------------------------------------------ binning

    def _reset_bin(self) -> None:
        self._bin: int | None = None
        self._key: tuple[int, int, int] | None = None  # settings_id, integration, light
        self._sum: NDArray[np.float64] | None = None
        self._n = 0
        self._t_sum = 0.0
        self._sat = 0
        self._gaps = 0

    @property
    def done(self) -> bool:
        return self.max_rows is not None and self.rows >= self.max_rows

    def add(self, batch: FrameBatch) -> int:
        """Add frames; returns the number of rows written by this call."""
        written = 0
        self.gaps += batch.gaps
        self._gaps += batch.gaps
        usable = (batch.flags & int(FrameFlags.SETTINGS_CHANGING)) == 0
        for i in np.flatnonzero(usable):
            if self.done:
                break
            t = float(batch.received_s[i])
            key = (
                int(batch.settings_id[i]),
                int(batch.integration_time_us[i]),
                int(batch.light_channel[i]),
            )
            if self.frames_per_row is None:
                b = math.floor((t - self.t0) / self.interval_s)
                if self._n and (b != self._bin or key != self._key):
                    written += self._flush()
            elif self._n and key != self._key:
                self._reset_bin()  # snapshot: start again with the new settings
            if self._n == 0:
                self._bin = math.floor((t - self.t0) / self.interval_s)
                self._key = key
                self._sum = np.zeros(self.last - self.first, dtype=np.float64)
            assert self._sum is not None
            self._sum += batch.pixels[i, self.first : self.last]
            self._n += 1
            self._t_sum += t
            self.frames += 1
            if int(batch.flags[i]) & int(FrameFlags.SATURATED):
                self._sat += 1
                self.saturated += 1
            if self.frames_per_row is not None and self._n >= self.frames_per_row:
                written += self._flush()
        if not self.done:
            self._file.flush()
        return written

    def _flush(self) -> int:
        if not self._n or self._sum is None or self._key is None:
            return 0
        t = self._t_sum / self._n
        mean = self._sum / self._n
        sid, integration, light = self._key
        out = io.StringIO()
        csv.writer(out, lineterminator="").writerow(
            (
                iso_utc(t),
                f"{t:.3f}",
                f"{t - self.t0:.3f}",
                self._n,
                integration,
                light,
                sid,
                self._sat,
                self._gaps,
            )
        )
        out.write(",")
        out.write(",".join(f"{v:.1f}" for v in mean))
        out.write("\n")
        self._file.write(out.getvalue())
        self.rows += 1
        self._reset_bin()
        return 1

    def close(self) -> None:
        """Write the last (partial) bin, unless a snapshot is still short of frames."""
        if self._file.closed:
            return
        if self.frames_per_row is None:
            self._flush()
        self._file.flush()
        os.fsync(self._file.fileno())
        self._file.close()

    def summary(self) -> dict[str, Any]:
        return {
            "file": str(self.path),
            "rows": self.rows,
            "frames": self.frames,
            "gaps": self.gaps,
            "saturated_frames": self.saturated,
            "interval_s": self.interval_s,
        }
