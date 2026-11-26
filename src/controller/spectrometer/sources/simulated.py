# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""In-process simulated spectrometer (``HAL=mock`` default)."""

import time

import numpy as np

from planktosense_analysis.spectrum import AcquisitionSettings

from ..hal import FrameBatch, FrameSource, LinkState, LinkStats, SourceInfo
from ..protocol import FrameFlags
from ..simulator import SpectrumSimulator

#: Frames a real device would buffer before dropping (~2 s at full rate).
BACKLOG_LIMIT_S = 2.0


class SimulatedFrameSource(FrameSource):
    """Frames from ``SpectrumSimulator``.

    ``realtime=True`` paces frames like the sensor (frame period from integration time and the
    readout limit); a consumer that falls more than ``BACKLOG_LIMIT_S`` behind loses frames, and
    the loss is reported as gaps, like the real device. ``realtime=False`` returns frames
    immediately (tests).
    """

    kind = "simulator"

    def __init__(
        self,
        simulator: SpectrumSimulator | None = None,
        realtime: bool = True,
        chunk: int = 256,
        scenario: str = "normal",
    ) -> None:
        self.sim = simulator or SpectrumSimulator()
        self.realtime = realtime
        self.chunk = chunk
        self.scenario = scenario
        self._settings = AcquisitionSettings(10_000, 0)
        self._settings_id = 0
        self._streaming = False
        self._changing = False
        self._counter = 0
        self._sim_time = 0.0
        self._next_wall = 0.0
        self._stats = LinkStats(link=LinkState.LOCAL)
        self._rate_window: tuple[float, int] = (time.monotonic(), 0)

    @property
    def streaming(self) -> bool:
        return self._streaming

    def info(self) -> SourceInfo:
        return SourceInfo.from_info(self.kind, self.sim.info())

    def apply_settings(self, settings: AcquisitionSettings, timeout: float = 5.0) -> int:
        self.sim.validate(settings)
        self._settings = settings
        self._settings_id = (self._settings_id + 1) & 0xFFFF
        self._changing = self._streaming
        return self._settings_id

    def start_stream(self, timeout: float = 5.0) -> None:
        if not self._streaming:
            self._streaming = True
            self._next_wall = time.monotonic()

    def stop_stream(self, timeout: float = 5.0) -> None:
        self._streaming = False
        self._settings = AcquisitionSettings(self._settings.integration_time_us, 0)

    def stats(self) -> LinkStats:
        return LinkStats(**{**self._stats.__dict__})

    def get_configuration(self) -> dict[str, object]:
        return {"source": self.kind, "scenario": self.scenario, "realtime": self.realtime}

    def read_frames(self, max_frames: int, timeout: float) -> FrameBatch:
        n_pixels = self.sim.config.n_pixels
        if not self._streaming:
            time.sleep(min(timeout, 0.05))
            return FrameBatch.empty(n_pixels)
        period = self.sim.frame_period_s(self._settings.integration_time_us)
        gaps = 0
        if self.realtime:
            now = time.monotonic()
            if now < self._next_wall + period:
                wait = self._next_wall + period - now
                if wait > timeout:
                    time.sleep(timeout)
                    return FrameBatch.empty(n_pixels)
                time.sleep(wait)
                now = time.monotonic()
            due = int((now - self._next_wall) / period)
            backlog = int(BACKLOG_LIMIT_S / period)
            if due > backlog:  # consumer too slow: the device would have overrun
                gaps = due - backlog
                self._counter += gaps
                self._sim_time += gaps * period
                self._next_wall += gaps * period
                due = backlog
            n = max(1, min(due, max_frames, self.chunk))
            self._next_wall += n * period
        else:
            n = max(1, min(max_frames, self.chunk))

        pixels = self.sim.frames(self._settings, n, self._sim_time)
        flags = np.zeros(n, dtype=np.uint8)
        flags[self.sim.is_saturated(pixels)] |= np.uint8(FrameFlags.SATURATED)
        if gaps:
            flags[0] |= np.uint8(FrameFlags.OVERRUN)
        if self._changing:
            flags[0] |= np.uint8(FrameFlags.SETTINGS_CHANGING)
            self._changing = False
        counters = (np.arange(n, dtype=np.uint64) + self._counter) % (1 << 32)
        times = self._sim_time + np.arange(1, n + 1) * period
        self._counter = (self._counter + n) % (1 << 32)
        self._sim_time += n * period
        wall = time.time()
        batch = FrameBatch(
            pixels=pixels,
            frame_counter=counters.astype(np.uint32),
            timestamp_ns=(times * 1e9).astype(np.uint64),
            integration_time_us=np.full(n, self._settings.integration_time_us, np.uint32),
            settings_id=np.full(n, self._settings_id, np.uint16),
            light_channel=np.full(n, self._settings.light_channel, np.uint8),
            flags=flags,
            aux_monitor=np.zeros(n, np.uint32),
            received_s=wall - (times[-1] - times),
            gaps=gaps,
        )
        self._count(n, gaps)
        return batch

    def _count(self, n: int, gaps: int) -> None:
        s = self._stats
        s.frames_received += n
        s.frames_dropped += gaps
        start, count = self._rate_window
        now = time.monotonic()
        count += n
        if now - start >= 1.0:
            s.frame_rate_hz = count / (now - start)
            self._rate_window = (now, 0)
        else:
            self._rate_window = (start, count)
