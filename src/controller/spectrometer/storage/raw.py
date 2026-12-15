# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``RawChunkStore``: raw frames as ``uint16`` little-endian ``.bin`` + JSON sidecar.

Off by default: at the full line rate raw frames are ~19 MB/s (~69 GB/h). Enable with
``SPECTRUM_STORE=...,raw``. Only the frames used by measurements are written.

* ``.bin``: row-major ``[n_frames][n_pixels]`` ``uint16`` LE, no header (same as the old
  placeholder format, so ``data/spectrometer/chunk`` consumers keep working).
* ``.json`` sidecar (``format: planktosense-raw-v1``): measurement id, phase, settings, shape and
  per-frame ``frame_counter``, ``timestamp_ns`` (Red Pitaya clock), ``settings_id``, ``flags``,
  ``aux_monitor``, ``received_s`` (Rock clock), plus the wavelength calibration version.

A chunk holds frames of one phase only, at most ``chunk_frames``. Files are written by a
background thread (atomic: temp + rename, sidecar after the ``.bin``), so disk latency never
stalls acquisition; if the writer falls behind by ``max_pending`` chunks, new chunks are dropped
and counted. ``paused`` (set by retention when the disk is nearly full) skips raw writing.
"""

import json
import queue
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger
from numpy.typing import NDArray

from ..averager import iso_utc
from ..hal import FrameBatch
from .atomic import atomic_path, atomic_write_bytes
from .base import LoadedMeasurement, MeasurementRecord, RawChunk, SpectrumStore, StoredFile, day_of

RAW_FORMAT = "planktosense-raw-v1"


@dataclass
class _Job:
    path: Path
    pixels: NDArray[np.uint16]
    sidecar: dict[str, Any]


class RawChunkStore(SpectrumStore):
    store_name = "raw"
    extension = ".bin"

    def __init__(
        self,
        root: str | Path,
        chunk_frames: int = 1024,
        max_pending: int = 16,
        wavelength_cal_version: str = "",
        source: str = "",
    ) -> None:
        super().__init__(root)
        self.chunk_frames = chunk_frames
        self.wavelength_cal_version = wavelength_cal_version
        self.source = source
        self.paused = False
        self.dropped_chunks = 0
        self.skipped_frames = 0
        self._buffer: list[FrameBatch] = []
        self._buffered = 0
        self._current: tuple[str, str] | None = None
        self._seq: dict[tuple[str, str], int] = {}
        self._jobs: queue.Queue[_Job | None] = queue.Queue(maxsize=max_pending)
        self._done: list[RawChunk] = []
        self._lock = threading.Lock()
        self._writer = threading.Thread(target=self._write_loop, name="raw-writer", daemon=True)
        self._writer.start()

    # ------------------------------------------------------------- frames

    def write_frames(self, batch: FrameBatch, measurement_id: str, phase: str) -> None:
        if not len(batch):
            return
        if self.paused:
            self.skipped_frames += len(batch)
            return
        if self._current != (measurement_id, phase):
            self.flush()
            self._current = (measurement_id, phase)
        start = 0
        while start < len(batch):
            take = min(self.chunk_frames - self._buffered, len(batch) - start)
            self._buffer.append(batch.slice(start, start + take))
            self._buffered += take
            start += take
            if self._buffered >= self.chunk_frames:
                self.flush()

    def flush(self) -> None:
        if not self._buffer or self._current is None:
            return
        measurement_id, phase = self._current
        batches, self._buffer, self._buffered = self._buffer, [], 0
        seq = self._seq.get(self._current, 0)
        self._seq[self._current] = seq + 1
        cat = lambda attr: np.concatenate([getattr(b, attr) for b in batches])  # noqa: E731
        pixels = np.ascontiguousarray(cat("pixels"), dtype="<u2")
        received = cat("received_s")
        integ = cat("integration_time_us")
        channel = cat("light_channel")
        sidecar: dict[str, Any] = {
            "format": RAW_FORMAT,
            "dtype": "uint16",
            "byte_order": "little",
            "shape": list(pixels.shape),
            "measurement_id": measurement_id,
            "phase": phase,
            "settings": {
                "integration_time_us": int(integ[0]),
                "light_channel": int(channel[0]),
            },
            "t_start": iso_utc(float(received[0])),
            "t_end": iso_utc(float(received[-1])),
            "gaps": sum(b.gaps for b in batches),
            "frame_counter": cat("frame_counter").tolist(),
            "timestamp_ns": cat("timestamp_ns").tolist(),
            "settings_id": cat("settings_id").tolist(),
            "integration_time_us": integ.tolist(),
            "light_channel": channel.tolist(),
            "flags": cat("flags").tolist(),
            "aux_monitor": cat("aux_monitor").tolist(),
            "received_s": received.tolist(),
            "wavelength_cal_version": self.wavelength_cal_version,
            "source": self.source,
        }
        path = (
            self.root / "raw" / day_of(measurement_id) / f"{measurement_id}_{phase}_{seq:04d}.bin"
        )
        try:
            self._jobs.put_nowait(_Job(path, pixels, sidecar))
        except queue.Full:
            self.dropped_chunks += 1
            logger.warning(f"raw writer behind: dropped chunk {path.name}")

    def _write_loop(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            try:
                with atomic_path(job.path) as tmp:
                    job.pixels.tofile(tmp)
                sidecar_path = job.path.with_suffix(".json")
                atomic_write_bytes(sidecar_path, json.dumps(job.sidecar).encode())
                chunk = RawChunk(
                    path=str(job.path),
                    sidecar=str(sidecar_path),
                    t_start=job.sidecar["t_start"],
                    t_end=job.sidecar["t_end"],
                    n_spectra=int(job.pixels.shape[0]),
                    measurement_id=job.sidecar["measurement_id"],
                    phase=job.sidecar["phase"],
                )
                with self._lock:
                    self._done.append(chunk)
            except OSError as e:
                logger.error(f"raw chunk {job.path} not written: {e}")
            finally:
                self._jobs.task_done()

    def completed_chunks(self) -> list[RawChunk]:
        with self._lock:
            done, self._done = self._done, []
        return done

    def wait_idle(self) -> None:
        """Block until every queued chunk is on disk (tests, shutdown)."""
        self._jobs.join()

    def close(self) -> None:
        self.flush()
        self._jobs.put(None)
        self._writer.join(timeout=30)

    # ------------------------------------------------------- measurements

    def write_measurement(self, record: MeasurementRecord) -> list[StoredFile]:
        return []  # raw frames were written as they came

    def read_measurement(self, path: str | Path) -> LoadedMeasurement:
        raise NotImplementedError("RawChunkStore holds raw frames: use read_raw_chunk()")


def read_raw_chunk(path: str | Path) -> tuple[dict[str, Any], NDArray[np.uint16]]:
    """Load a ``.bin`` chunk and its sidecar; returns ``(sidecar, pixels[n, n_pixels])``."""
    path = Path(path)
    sidecar = json.loads(path.with_suffix(".json").read_text())
    if sidecar.get("format") != RAW_FORMAT:
        raise ValueError(f"{path}: unsupported raw format {sidecar.get('format')!r}")
    pixels = np.fromfile(path, dtype="<u2").reshape(sidecar["shape"])
    return sidecar, pixels
