# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Gaudi Labs fiber spectrometer kit (a USB camera behind a grating): the fallback spectrometer.

``SPECTROMETER_SOURCE=gaudi``. A reader thread owns the camera, so it is opened exactly once
however many consumers there are:

* every frame becomes one ``uint16`` line (``gaudi_band.extract_line``: channel plane -> flip
  to blue-first -> band rows summed; full scale 255 x n_rows) and goes into a bounded queue
  that ``read_frames`` drains (measurements),
* the latest line and camera image are kept for the live preview (``latest()``), which
  therefore never competes with a measurement for frames.

Saturation is taken from the raw pixels before summing and reported in the frame flags
(``FrameFlags.SATURATED``). The frame counter is local; timestamps are capture times on this
machine. The kit has no LED control: ``light_channel`` must be 0.

``apply_settings`` maps ``integration_time_us`` to ``exposure_time_absolute`` (100 us units),
rejects values the camera cannot do, and drops the stale frames the driver still holds.

USB unplug / replug: a read that fails closes the camera; the thread then retries the by-id
path every ``retry_s`` and re-applies the locked controls and the exposure. Each recovery
counts in ``stats().reconnects``, which makes a running measurement restart its phase.

The camera is released ``idle_close_s`` after ``stop_stream`` so another program (the
gaudi_tests CLI) can use it. Only one program can stream at a time: a busy camera shows up as a
clear ``last_error``.

Development without the camera: ``GAUDI_REPLAY=recording.npz`` plays the raw frames of
``gaudi_tests record`` through the same code path (band, orientation, saturation, live view).
Nothing here imports OpenCV at module level (``gaudi`` dependency group, loaded on open).
"""

import json
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from loguru import logger
from numpy.typing import NDArray

from planktosense_analysis.spectrum import AcquisitionSettings

from ..config import GaudiConfig
from ..hal import FrameBatch, FrameSource, LinkState, LinkStats, SourceError, SourceInfo
from ..protocol import FrameFlags
from .gaudi_band import Band, Line, extract_line, needs_bgr, saturation_level
from .gaudi_camera import (
    EXPOSURE_UNIT_US,
    Camera,
    CameraError,
    CameraSettings,
    ordered_targets,
)

#: Exposure limits (100 us units) of the Suyin camera, used until the camera reports its own.
DEFAULT_EXPOSURE_LIMITS = (50, 10_000)


def default_camera_settings_file() -> Path | None:
    """The shipped ``default-configs/gaudi_camera_settings.json``, if present."""
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidate = parent / "default-configs" / "gaudi_camera_settings.json"
        if candidate.is_file():
            return candidate
    return None


class Backend(Protocol):
    """Where raw frames come from: the camera, a recording, or a fake in the tests."""

    description: str
    width: int
    height: int
    fps: float

    def open(self, exposure: int) -> None: ...
    def close(self) -> None: ...
    def set_exposure(self, exposure: int) -> None: ...
    def exposure_limits(self) -> tuple[int, int]: ...
    def flush(self, n: int) -> None: ...
    def read(
        self, timeout: float, want_bgr: bool
    ) -> tuple[NDArray[np.uint8] | None, NDArray[np.uint8] | None]: ...


class CameraBackend:
    """The real camera: open by path, force the format, re-apply and verify the controls."""

    def __init__(self, device: str, settings: CameraSettings) -> None:
        self.device = device
        self.settings = settings
        self.description = f"gaudi-labs ({device})"
        self.width, self.height, self.fps = settings.width, settings.height, settings.fps
        self._camera: Camera | None = None
        self._limits = DEFAULT_EXPOSURE_LIMITS

    def open(self, exposure: int) -> None:
        self.close()
        camera = Camera(self.device)  # resolves the by-id path again (new node after a replug)
        try:
            s = self.settings
            camera.open(s.fourcc, s.width, s.height, s.fps)
            info = camera.ctl.controls().get("exposure_time_absolute")
            if info is not None and info.min is not None and info.max is not None:
                self._limits = (info.min, info.max)
            controls = {**s.controls, "exposure_time_absolute": int(exposure)}
            camera.set_controls(ordered_targets(controls))
            wrong = camera.verify_controls(controls)
            if wrong:
                raise CameraError(f"controls did not stick on {self.device}: {wrong}")
        except BaseException:
            camera.close()
            raise
        self._camera = camera

    def close(self) -> None:
        if self._camera is not None:
            self._camera.close()
            self._camera = None

    def _require(self) -> Camera:
        if self._camera is None:
            raise CameraError("camera is not open")
        return self._camera

    def set_exposure(self, exposure: int) -> None:
        self._require().set_controls({"exposure_time_absolute": int(exposure)})

    def exposure_limits(self) -> tuple[int, int]:
        return self._limits

    def flush(self, n: int) -> None:
        self._require().flush(n)

    def read(
        self, timeout: float, want_bgr: bool
    ) -> tuple[NDArray[np.uint8] | None, NDArray[np.uint8] | None]:
        return self._require().read(timeout, want_bgr)


class ReplayBackend:
    """Plays the raw frames of a ``gaudi_tests record`` ``recording.npz`` in a loop.

    The exposure cannot really change: frames are scaled by ``exposure / recorded exposure``
    and clipped, which is enough to try the exposure control and the saturation warning.
    """

    def __init__(self, path: str | Path, fps: float | None = None) -> None:
        self.path = Path(path)
        if not self.path.is_file():
            raise ValueError(f"GAUDI_REPLAY: {self.path} does not exist")
        with np.load(self.path, allow_pickle=False) as data:
            y = np.asarray(data["y"], np.uint8) if "y" in data.files else None
            frames = np.asarray(data["frames"], np.uint8) if "frames" in data.files else None
            settings = json.loads(str(data["settings"])) if "settings" in data.files else {}
        self._y: NDArray[np.uint8] | None = y if y is not None and y.ndim == 3 else None
        self._bgr: NDArray[np.uint8] | None = (
            frames if frames is not None and frames.ndim == 4 else None
        )
        first = self._y if self._y is not None else self._bgr
        if first is None or not len(first):
            raise ValueError(f"GAUDI_REPLAY: {self.path} has no frames (arrays `y` or `frames`)")
        shape = first.shape
        self._n, self.height, self.width = int(shape[0]), int(shape[1]), int(shape[2])
        self.fps = float(fps or settings.get("fps") or 10.0)
        controls = settings.get("controls") or {}
        self._recorded_exposure = int(controls.get("exposure_time_absolute", 100))
        self._exposure = self._recorded_exposure
        self._i = 0
        self._next = 0.0
        self.description = f"gaudi-labs replay ({self.path.name}, {self._n} frames)"

    def open(self, exposure: int) -> None:
        self._exposure = int(exposure)
        self._next = time.monotonic()

    def close(self) -> None:
        pass

    def set_exposure(self, exposure: int) -> None:
        self._exposure = int(exposure)

    def exposure_limits(self) -> tuple[int, int]:
        return DEFAULT_EXPOSURE_LIMITS

    def flush(self, n: int) -> None:
        pass

    def _scaled(self, frame: NDArray[np.uint8], top: int) -> NDArray[np.uint8]:
        if self._exposure == self._recorded_exposure:
            return frame
        gain = self._exposure / self._recorded_exposure
        return np.clip(frame.astype(np.float32) * gain, 0, top).astype(np.uint8)

    def read(
        self, timeout: float, want_bgr: bool
    ) -> tuple[NDArray[np.uint8] | None, NDArray[np.uint8] | None]:
        self._next += 1.0 / self.fps
        delay = self._next - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        else:
            self._next = time.monotonic()
        i = self._i
        self._i = (i + 1) % self._n
        y = None if self._y is None else self._scaled(self._y[i], saturation_level("Y"))
        bgr = None
        if want_bgr or y is None:
            if self._bgr is not None:
                bgr = self._scaled(self._bgr[i], 255)
            elif y is not None:
                bgr = np.repeat(y[..., None], 3, axis=-1)
        if y is None and bgr is not None:
            y = bgr.mean(axis=-1).astype(np.uint8)
        return y, bgr


@dataclass(frozen=True)
class Latest:
    """The newest frame, for the live preview. ``plane`` is oriented (blue end left)."""

    line: Line
    plane: NDArray[np.uint8]
    band: Band
    frame_counter: int
    integration_time_us: int
    settings_id: int
    time_s: float


def band_of(config: GaudiConfig) -> Band:
    return Band(
        rows=config.rows,
        extent=config.extent,
        channel=config.channel,
        flip=config.orientation == "blue_right",
    )


def make_backend(config: GaudiConfig) -> Backend:
    if config.replay:
        return ReplayBackend(config.replay)
    path = config.camera_settings or default_camera_settings_file()
    if not path:
        raise ValueError("no camera settings: set GAUDI_CAMERA_SETTINGS (camera_settings.json)")
    return CameraBackend(config.device, CameraSettings.load(path))


class GaudiLabsFrameSource(FrameSource):
    kind = "gaudi"

    def __init__(
        self,
        config: GaudiConfig | None = None,
        backend: Backend | None = None,
        retry_s: float = 1.0,
        idle_close_s: float = 3.0,
        queue_frames: int = 256,
    ) -> None:
        self.config = config or GaudiConfig()
        self.backend: Backend = backend or make_backend(self.config)
        self.retry_s = retry_s
        self.idle_close_s = idle_close_s
        self._band = band_of(self.config)
        self._band.check(self.backend.width, self.backend.height)
        self._cond = threading.Condition()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._queue: deque[tuple[int, int, int, int, int, NDArray[np.uint16], float]] = deque()
        self._queue_frames = queue_frames
        self._overflow = 0
        self._last_read = 0.0
        self._want = False
        self._idle_since = 0.0
        self._exposure = self.exposure_for(self.config.integration_time_us)
        self._applied_exposure: int | None = None
        self._sid = 0
        self._frame_sid = 0
        self._counter = 0
        self._latest: Latest | None = None
        self._open = False
        self._lost = False
        self._stats = LinkStats(link=LinkState.IDLE)
        self._rate_window = (time.monotonic(), 0)

    # ------------------------------------------------------------------ lifecycle

    def open(self) -> None:
        logger.info(
            f"Gaudi Labs source: {self.backend.description}, rows "
            f"{self._band.rows[0]}:{self._band.rows[1]}, channel {self._band.channel}; the "
            "camera is opened when a stream is requested"
        )

    def close(self) -> None:
        self._stop.set()
        with self._cond:
            self._want = False
            self._cond.notify_all()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
            self._thread = None
        self._close_backend()

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, name="gaudi-camera", daemon=True)
            self._thread.start()

    # ------------------------------------------------------------------ settings

    def exposure_limits_us(self) -> tuple[int, int]:
        lo, hi = self.backend.exposure_limits()
        return lo * EXPOSURE_UNIT_US, hi * EXPOSURE_UNIT_US

    def exposure_for(self, integration_time_us: int) -> int:
        """``exposure_time_absolute`` for an integration time; ``ValueError`` if impossible."""
        us = int(integration_time_us)
        lo, hi = self.backend.exposure_limits()
        if us % EXPOSURE_UNIT_US:
            raise ValueError(
                f"integration_time_us {us}: the camera exposure has {EXPOSURE_UNIT_US} us steps"
            )
        exposure = us // EXPOSURE_UNIT_US
        if not lo <= exposure <= hi:
            raise ValueError(
                f"integration_time_us {us} outside the camera range "
                f"{lo * EXPOSURE_UNIT_US}..{hi * EXPOSURE_UNIT_US} us"
            )
        return exposure

    @property
    def band(self) -> Band:
        return self._band

    def set_band(self, band: Band) -> None:
        """Change rows / extent / channel / orientation; applies from the next frame.

        The line scale changes with the rows, so callers re-apply the settings afterwards
        (new ``settings_id``): frames of the two bands are never averaged together.
        """
        band.check(self.backend.width, self.backend.height)
        with self._cond:
            self._band = band

    def apply_settings(self, settings: AcquisitionSettings, timeout: float = 5.0) -> int:
        if settings.light_channel != 0:
            raise SourceError(
                f"the Gaudi Labs kit has no LED control: light_channel must be 0, "
                f"got {settings.light_channel}"
            )
        try:
            exposure = self.exposure_for(settings.integration_time_us)
        except ValueError as e:
            raise SourceError(str(e)) from None
        deadline = time.monotonic() + timeout
        with self._cond:
            self._sid = (self._sid + 1) & 0xFFFF
            sid = self._sid
            self._exposure = exposure
            self._queue.clear()
            self._overflow = 0
            self._last_read = time.monotonic()
            if not self._want:
                return sid  # applied when the stream starts
            self._cond.notify_all()
            while self._frame_sid != sid:
                left = deadline - time.monotonic()
                if left <= 0:
                    detail = self._stats.last_error or "the camera did not take the settings"
                    raise SourceError(f"camera not ready: {detail}")
                self._cond.wait(min(left, 0.2))
        return sid

    def start_stream(self, timeout: float = 5.0) -> None:
        with self._cond:
            self._want = True
            self._cond.notify_all()
        self._ensure_thread()

    def stop_stream(self, timeout: float = 5.0) -> None:
        """Stop streaming. The camera itself is released ``idle_close_s`` later."""
        with self._cond:
            if self._want:
                self._want = False
                self._idle_since = time.monotonic()

    # -------------------------------------------------------------------- reading

    def read_frames(self, max_frames: int, timeout: float) -> FrameBatch:
        n_pixels = self.backend.width
        deadline = time.monotonic() + timeout
        with self._cond:
            self._last_read = time.monotonic()
            while not self._queue:
                left = deadline - time.monotonic()
                if left <= 0:
                    gaps, self._overflow = self._overflow, 0
                    return FrameBatch.empty(n_pixels, gaps)
                self._cond.wait(left)
            frames = [self._queue.popleft() for _ in range(min(max_frames, len(self._queue)))]
            gaps, self._overflow = self._overflow, 0
            self._last_read = time.monotonic()
        n = len(frames)
        return FrameBatch(
            pixels=np.stack([f[5] for f in frames]).astype(np.uint16, copy=False),
            frame_counter=np.fromiter((f[0] for f in frames), np.uint32, n),
            timestamp_ns=np.fromiter((f[1] for f in frames), np.uint64, n),
            integration_time_us=np.fromiter((f[2] for f in frames), np.uint32, n),
            settings_id=np.fromiter((f[3] for f in frames), np.uint16, n),
            light_channel=np.zeros(n, np.uint8),
            flags=np.fromiter((f[4] for f in frames), np.uint8, n),
            aux_monitor=np.zeros(n, np.uint32),
            received_s=np.fromiter((f[6] for f in frames), np.float64, n),
            gaps=gaps,
        )

    def latest(self) -> Latest | None:
        with self._cond:
            return self._latest

    def wait_latest(self, timeout: float, newer_than: int = -1) -> Latest | None:
        """The newest frame, waiting up to ``timeout`` s for one newer than ``newer_than``."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._latest is None or self._latest.frame_counter <= newer_than:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)
            return self._latest

    # ----------------------------------------------------------------------- info

    def info(self) -> SourceInfo:
        band = self._band
        return SourceInfo(
            kind=self.kind,
            device=self.backend.description,
            n_pixels=self.backend.width,
            full_scale=band.full_scale,
            max_lines_per_s=self.backend.fps,
            connected=self._stats.link is LinkState.CONNECTED,
        )

    def stats(self) -> LinkStats:
        with self._cond:
            return replace(self._stats)

    def get_configuration(self) -> dict[str, Any]:
        band = self._band
        return {
            "source": self.kind,
            "device": self.backend.description,
            "rows": list(band.rows),
            "extent": list(band.extent),
            "channel": band.channel,
            "orientation": "blue_right" if band.flip else "blue_left",
            "width": self.backend.width,
            "height": self.backend.height,
            "full_scale": band.full_scale,
            "light_control": "manual / embedded control not connected",
        }

    # --------------------------------------------------------------------- thread

    def _close_backend(self) -> None:
        try:
            self.backend.close()
        except Exception as e:  # a vanished USB device can fail in release()
            logger.debug(f"closing the camera: {e}")
        self._open = False
        self._applied_exposure = None

    def _fail(self, error: Exception) -> None:
        message = str(error)
        with self._cond:
            if self._stats.last_error != message:
                logger.warning(f"Gaudi camera: {message}")
            self._stats.last_error = message
            self._stats.link = LinkState.DISCONNECTED
            self._cond.notify_all()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._cond:
                wanted = self._want or time.monotonic() - self._idle_since < self.idle_close_s
                exposure, target_sid = self._exposure, self._sid
            if not wanted:
                if self._open:
                    self._close_backend()
                    logger.info("Gaudi camera released (no stream requested)")
                with self._cond:
                    self._lost = False
                    self._stats.link = LinkState.IDLE
                    self._stats.frame_rate_hz = 0.0
                    self._cond.wait(0.2)
                continue
            if not self._open:
                with self._cond:
                    self._stats.link = LinkState.CONNECTING
                try:
                    self.backend.open(exposure)
                except ImportError as e:
                    self._close_backend()
                    self._fail(CameraError(f"{e}: install OpenCV with `uv sync --group gaudi`"))
                    self._stop.wait(self.retry_s)
                    continue
                except (CameraError, OSError, ValueError) as e:
                    self._close_backend()
                    self._fail(e)
                    self._stop.wait(self.retry_s)
                    continue
                self._open = True
                self._applied_exposure = exposure
                with self._cond:
                    if self._lost:
                        self._stats.reconnects += 1
                        logger.success("Gaudi camera reconnected")
                    self._lost = False
                    self._stats.link = LinkState.CONNECTED
                    self._stats.last_error = ""
                    self._queue.clear()
                    self._frame_sid = target_sid
                    self._cond.notify_all()
            try:
                if target_sid != self._frame_sid:
                    if exposure != self._applied_exposure:
                        self.backend.set_exposure(exposure)
                        self.backend.flush(self.config.flush_frames)
                        self._applied_exposure = exposure
                    with self._cond:
                        self._queue.clear()
                        self._frame_sid = target_sid
                        self._cond.notify_all()
                band = self._band
                timeout = max(2.0, 4.0 * exposure * EXPOSURE_UNIT_US * 1e-6)
                y, bgr = self.backend.read(timeout, needs_bgr(band.channel))
            except (CameraError, OSError) as e:
                self._close_backend()
                with self._cond:
                    self._lost = True
                self._fail(e)
                self._stop.wait(self.retry_s)
                continue
            try:
                line, plane = extract_line(y, bgr, band)
            except ValueError as e:
                self._fail(e)
                continue
            self._publish(line, plane, band, exposure * EXPOSURE_UNIT_US)
        self._close_backend()

    def _publish(
        self, line: Line, plane: NDArray[np.uint8], band: Band, integration_us: int
    ) -> None:
        now = time.time()
        mono = time.monotonic()
        flags = int(FrameFlags.SATURATED) if line.saturated else 0
        with self._cond:
            self._counter = (self._counter + 1) & 0xFFFFFFFF
            sid = self._frame_sid
            self._latest = Latest(line, plane, band, self._counter, integration_us, sid, now)
            if len(self._queue) >= self._queue_frames:
                self._queue.popleft()
                if mono - self._last_read < 2.0:  # only a loss while someone is reading
                    self._overflow += 1
                    self._stats.queue_overflows += 1
                    self._stats.frames_dropped += 1
            self._queue.append(
                (self._counter, time.time_ns(), integration_us, sid, flags, line.counts, now)
            )
            self._stats.frames_received += 1
            start, count = self._rate_window
            count += 1
            if mono - start >= 2.0:
                self._stats.frame_rate_hz = count / (mono - start)
                self._rate_window = (mono, 0)
            else:
                self._rate_window = (start, count)
            self._cond.notify_all()
