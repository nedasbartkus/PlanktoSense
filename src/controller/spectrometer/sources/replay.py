# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Replay raw chunks recorded by ``RawChunkStore`` (``SPECTROMETER_SOURCE=replay``).

``REPLAY_PATH`` is a ``.bin`` chunk or a directory searched recursively. Recorded settings
cannot be changed, so ``apply_settings`` *seeks*: it moves to the next chunk recorded with the
requested integration time and light channel. A measurement sequence recorded with raw storage
therefore replays phase by phase, and can be re-processed with other methods or calibrations.
"""

import time
from pathlib import Path
from typing import Any

import numpy as np

from planktosense_analysis.spectrum import AcquisitionSettings

from ..hal import FrameBatch, FrameSource, LinkState, LinkStats, SourceError, SourceInfo
from ..protocol import FrameFlags
from ..storage.raw import read_raw_chunk


class ReplayFrameSource(FrameSource):
    kind = "replay"

    def __init__(self, path: str | Path, loop: bool = True) -> None:
        root = Path(path)
        self.files = sorted(root.rglob("*.bin")) if root.is_dir() else [root]
        if not self.files:
            raise ValueError(f"no raw chunks (*.bin) under {root}")
        self.loop = loop
        self._meta = [read_raw_chunk(f)[0] for f in self.files]
        self._index = 0
        self._pos = 0
        self._pixels: np.ndarray | None = None
        self._settings_id = 0
        self._streaming = False
        self._exhausted = False
        self._stats = LinkStats(link=LinkState.LOCAL)

    def _settings_of(self, i: int) -> AcquisitionSettings:
        s = self._meta[i]["settings"]
        return AcquisitionSettings(int(s["integration_time_us"]), int(s["light_channel"]))

    def info(self) -> SourceInfo:
        channels = sorted({self._settings_of(i).light_channel for i in range(len(self.files))})
        return SourceInfo.from_info(
            self.kind,
            {
                "device": f"replay ({len(self.files)} chunks)",
                "n_pixels": int(self._meta[0]["shape"][1]),
                "light_channels": {str(c): {"name": f"recorded_{c}"} for c in channels if c},
            },
        )

    def get_configuration(self) -> dict[str, Any]:
        return {"source": self.kind, "files": len(self.files), "loop": self.loop}

    def _candidates(self) -> list[int]:
        """Chunk indices to try next, in order (wrapping around when looping)."""
        n = len(self.files)
        start = 0 if self._pixels is None else self._index + 1
        if self.loop:
            return [(start + k) % n for k in range(n)]
        return list(range(start, n))

    def apply_settings(self, settings: AcquisitionSettings, timeout: float = 5.0) -> int:
        for i in self._candidates():
            if self._settings_of(i) == settings:
                self._load(i)
                self._settings_id = (self._settings_id + 1) & 0xFFFF
                return self._settings_id
        raise SourceError(f"no recorded chunk with {settings}")

    def _load(self, i: int) -> None:
        self._index = i
        self._pos = 0
        self._pixels = read_raw_chunk(self.files[i])[1]
        self._exhausted = False

    def _advance(self) -> bool:
        """Move to the next chunk with the same settings; False when there is none."""
        current = self._settings_of(self._index)
        for i in self._candidates():
            if self._settings_of(i) == current:
                self._load(i)
                return True
        return False

    def start_stream(self, timeout: float = 5.0) -> None:
        self._streaming = True

    def stop_stream(self, timeout: float = 5.0) -> None:
        self._streaming = False

    def stats(self) -> LinkStats:
        return LinkStats(**self._stats.__dict__)

    def read_frames(self, max_frames: int, timeout: float) -> FrameBatch:
        n_pixels = int(self._meta[0]["shape"][1])
        if not self._streaming or self._pixels is None or self._exhausted:
            time.sleep(min(timeout, 0.05))
            return FrameBatch.empty(n_pixels)
        if self._pos >= len(self._pixels) and not self._advance():
            self._exhausted = True
            return FrameBatch.empty(n_pixels)
        meta = self._meta[self._index]
        sl = slice(self._pos, min(self._pos + max_frames, len(self._pixels)))
        self._pos = sl.stop
        pixels = self._pixels[sl]
        n = len(pixels)
        flags = np.asarray(meta["flags"][sl], dtype=np.uint8) & np.uint8(
            ~FrameFlags.SETTINGS_CHANGING & 0xFF
        )
        self._stats.frames_received += n
        return FrameBatch(
            pixels=pixels,
            frame_counter=np.asarray(meta["frame_counter"][sl], dtype=np.uint32),
            timestamp_ns=np.asarray(meta["timestamp_ns"][sl], dtype=np.uint64),
            integration_time_us=np.asarray(meta["integration_time_us"][sl], dtype=np.uint32),
            settings_id=np.full(n, self._settings_id, dtype=np.uint16),
            light_channel=np.asarray(meta["light_channel"][sl], dtype=np.uint8),
            flags=flags,
            aux_monitor=np.asarray(meta["aux_monitor"][sl], dtype=np.uint32),
            received_s=np.asarray(meta["received_s"][sl], dtype=np.float64),
        )
