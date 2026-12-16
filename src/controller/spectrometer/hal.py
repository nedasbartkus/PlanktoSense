# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Spectrometer HAL: the ``FrameSource`` interface and its selection.

Sensor: Hamamatsu S11639-01 (2048 px, 200-1000 nm), read out by a Red Pitaya STEMlab 125-14 that
streams frames to the Rock over TCP (``protocol.py``). Implementations (``sources/``):

=============  ================================  =====================================
kind           class                             use
=============  ================================  =====================================
``simulator``  ``SimulatedFrameSource``          ``HAL=mock`` default: laptop, CI
``replay``     ``ReplayFrameSource``             re-play recorded raw chunks
``redpitaya``  ``RedPitayaFrameSource``          ``HAL=real`` default: TCP client
``gaudi``      ``GaudiLabsFrameSource``          fallback: USB camera kit (V4L2)
=============  ================================  =====================================

``SPECTROMETER_SOURCE`` overrides the ``HAL`` mapping. Methods are synchronous (like every
HAL); the service calls them from worker threads.

Bulk data rule: the device produces up to ~19 MB/s. Raw frames NEVER go over MQTT; they stay in
memory (averaging) or go to files (``RawChunkStore``).
"""

import os
from abc import abstractmethod
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any, ClassVar

import numpy as np
from numpy.typing import NDArray

from planktosense_analysis.spectrum import AcquisitionSettings
from planktosense_common import SensorHAL
from planktosense_common.hal import HalMode, hal_mode

from .protocol import FrameHeader


class SourceError(Exception):
    """The device refused a command, did not answer in time, or is not connected."""


class LinkState(StrEnum):
    LOCAL = "local"  # in-process source (simulator, replay)
    IDLE = "idle"  # device released on purpose: no stream requested (Gaudi camera)
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    VERSION_MISMATCH = "version_mismatch"
    NOT_IMPLEMENTED = "not_implemented"


@dataclass
class LinkStats:
    link: LinkState = LinkState.DISCONNECTED
    frames_received: int = 0
    #: Frames missing according to the frame counter (includes server-side drops).
    frames_dropped: int = 0
    #: Frames dropped on the Rock because the consumer was too slow.
    queue_overflows: int = 0
    crc_errors: int = 0
    resyncs: int = 0
    malformed: int = 0
    unknown_messages: int = 0
    reconnects: int = 0
    frame_rate_hz: float = 0.0
    #: Why the link is down (empty while it works).
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["link"] = str(self.link)
        d["frame_rate_hz"] = round(self.frame_rate_hz, 2)
        return d


@dataclass(frozen=True)
class LightChannel:
    name: str
    wavelength_nm: float | None = None


@dataclass(frozen=True)
class SourceInfo:
    kind: str
    device: str = "unknown"
    firmware: str = ""
    n_pixels: int = 2048
    full_scale: int = 16383
    max_lines_per_s: float = 4672.0
    light_channels: dict[int, LightChannel] = field(default_factory=dict)
    #: Wavelength calibration reported by the device (calibration-file dict), if any.
    wavelength_calibration: dict[str, Any] | None = None
    connected: bool = True

    @classmethod
    def from_info(cls, kind: str, info: dict[str, Any], connected: bool = True) -> "SourceInfo":
        channels = {
            int(ch): LightChannel(str(v.get("name", f"channel_{ch}")), v.get("wavelength_nm"))
            for ch, v in (info.get("light_channels") or {}).items()
        }
        return cls(
            kind=kind,
            device=str(info.get("device", "unknown")),
            firmware=str(info.get("firmware", "")),
            n_pixels=int(info.get("n_pixels", 2048)),
            full_scale=int(info.get("full_scale", 16383)),
            max_lines_per_s=float(info.get("max_lines_per_s", 4672.0)),
            light_channels=channels,
            wavelength_calibration=info.get("wavelength_calibration"),
            connected=connected,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "device": self.device,
            "firmware": self.firmware,
            "n_pixels": self.n_pixels,
            "full_scale": self.full_scale,
            "max_lines_per_s": self.max_lines_per_s,
            "light_channels": {
                str(k): {"name": v.name, "wavelength_nm": v.wavelength_nm}
                for k, v in sorted(self.light_channels.items())
            },
            "connected": self.connected,
        }


@dataclass
class FrameBatch:
    """Consecutive frames as arrays (no per-frame Python objects downstream)."""

    pixels: NDArray[np.uint16]  # (N, n_pixels)
    frame_counter: NDArray[np.uint32]
    timestamp_ns: NDArray[np.uint64]
    integration_time_us: NDArray[np.uint32]
    settings_id: NDArray[np.uint16]
    light_channel: NDArray[np.uint8]
    flags: NDArray[np.uint8]
    aux_monitor: NDArray[np.uint32]
    #: Unix time (s) on the Rock when each frame was received / generated.
    received_s: NDArray[np.float64]
    #: Frames lost since the previous batch (counter gaps, queue overflow, reconnect).
    gaps: int = 0

    def __len__(self) -> int:
        return int(self.pixels.shape[0])

    @classmethod
    def empty(cls, n_pixels: int, gaps: int = 0) -> "FrameBatch":
        return cls(
            pixels=np.empty((0, n_pixels), dtype=np.uint16),
            frame_counter=np.empty(0, dtype=np.uint32),
            timestamp_ns=np.empty(0, dtype=np.uint64),
            integration_time_us=np.empty(0, dtype=np.uint32),
            settings_id=np.empty(0, dtype=np.uint16),
            light_channel=np.empty(0, dtype=np.uint8),
            flags=np.empty(0, dtype=np.uint8),
            aux_monitor=np.empty(0, dtype=np.uint32),
            received_s=np.empty(0, dtype=np.float64),
            gaps=gaps,
        )

    @classmethod
    def from_frames(
        cls,
        frames: list[tuple[FrameHeader, NDArray[np.uint16], float]],
        n_pixels: int,
        gaps: int = 0,
    ) -> "FrameBatch":
        if not frames:
            return cls.empty(n_pixels, gaps)
        headers = [f[0] for f in frames]
        return cls(
            pixels=np.stack([f[1] for f in frames]).astype(np.uint16, copy=False),
            frame_counter=np.fromiter((h.frame_counter for h in headers), np.uint32),
            timestamp_ns=np.fromiter((h.timestamp_ns for h in headers), np.uint64),
            integration_time_us=np.fromiter((h.integration_time_us for h in headers), np.uint32),
            settings_id=np.fromiter((h.settings_id for h in headers), np.uint16),
            light_channel=np.fromiter((h.light_channel for h in headers), np.uint8),
            flags=np.fromiter((h.flags for h in headers), np.uint8),
            aux_monitor=np.fromiter((h.aux_monitor for h in headers), np.uint32),
            received_s=np.fromiter((f[2] for f in frames), np.float64),
            gaps=gaps,
        )

    def select(self, mask: NDArray[np.bool_]) -> "FrameBatch":
        return FrameBatch(
            pixels=self.pixels[mask],
            frame_counter=self.frame_counter[mask],
            timestamp_ns=self.timestamp_ns[mask],
            integration_time_us=self.integration_time_us[mask],
            settings_id=self.settings_id[mask],
            light_channel=self.light_channel[mask],
            flags=self.flags[mask],
            aux_monitor=self.aux_monitor[mask],
            received_s=self.received_s[mask],
            gaps=self.gaps,
        )

    def slice(self, start: int, stop: int) -> "FrameBatch":
        """Frames ``start:stop``; the batch's gaps stay with the first slice."""
        mask = np.zeros(len(self), dtype=bool)
        mask[start:stop] = True
        part = self.select(mask)
        part.gaps = self.gaps if start == 0 else 0
        return part

    def head(self, n: int) -> "FrameBatch":
        return self.slice(0, n)


class FrameSource(SensorHAL):
    """Where frames come from. Synchronous; called from worker threads."""

    kind: ClassVar[str] = ""

    def read(self) -> dict[str, Any]:
        raise NotImplementedError("the spectrometer uses read_frames(), not read()")

    @abstractmethod
    def info(self) -> SourceInfo:
        """Device description (pixels, full scale, light channels, wavelength calibration)."""

    @abstractmethod
    def apply_settings(self, settings: AcquisitionSettings, timeout: float = 5.0) -> int:
        """Apply settings; block until the device acknowledges; return the new settings_id.

        Frames taken with these settings carry this settings_id. Raises ``SourceError``.
        """

    @abstractmethod
    def start_stream(self, timeout: float = 5.0) -> None: ...

    @abstractmethod
    def stop_stream(self, timeout: float = 5.0) -> None:
        """Stop streaming and switch the spectrometer LEDs off."""

    @abstractmethod
    def read_frames(self, max_frames: int, timeout: float) -> FrameBatch:
        """Up to ``max_frames`` frames; waits at most ``timeout`` s for the first one."""

    @abstractmethod
    def stats(self) -> LinkStats: ...

    def get_configuration(self) -> dict[str, Any]:
        return {"source": self.kind}


def env_float(name: str, default: float | None) -> float | None:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


def env_int(name: str, default: int | None) -> int | None:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


SOURCE_KINDS = ("simulator", "replay", "redpitaya", "gaudi")


def default_source_kind() -> str:
    explicit = os.environ.get("SPECTROMETER_SOURCE", "").strip().lower()
    if explicit:
        if explicit not in SOURCE_KINDS:
            raise ValueError(f"SPECTROMETER_SOURCE must be one of {SOURCE_KINDS}, got {explicit!r}")
        return explicit
    return "redpitaya" if hal_mode() is HalMode.REAL else "simulator"


def select_source(kind: str | None = None, config: Any = None) -> FrameSource:
    """Build the frame source from the environment (see docs/services/spectrometer.md)."""
    kind = kind or default_source_kind()
    if kind == "simulator":
        from .simulator import SpectrumSimulator, scenario_config
        from .sources.simulated import SimulatedFrameSource

        overrides: dict[str, Any] = {"seed": env_int("SIM_SEED", None)}
        if (conc := env_float("SIM_CONCENTRATION", None)) is not None:
            overrides["chlorophyll_ug_per_l"] = conc
        scenario = os.environ.get("SIM_SCENARIO", "normal").strip() or "normal"
        sim = SpectrumSimulator(scenario_config(scenario, **overrides))
        return SimulatedFrameSource(sim, scenario=scenario)
    if kind == "redpitaya":
        from .protocol import DEFAULT_PORT
        from .sources.redpitaya import RedPitayaFrameSource

        host = os.environ.get("REDPITAYA_HOST", "redpitaya.local")
        port = env_int("REDPITAYA_PORT", DEFAULT_PORT) or DEFAULT_PORT
        return RedPitayaFrameSource(host, port)
    if kind == "replay":
        path = os.environ.get("REPLAY_PATH", "").strip()
        if not path:
            raise ValueError("SPECTROMETER_SOURCE=replay needs REPLAY_PATH")
        from .sources.replay import ReplayFrameSource

        return ReplayFrameSource(path, loop=os.environ.get("REPLAY_LOOP", "1") != "0")
    if kind == "gaudi":
        from .config import load_config
        from .sources.gaudi import GaudiLabsFrameSource

        # ``config``: a SpectrometerConfig; its [gaudi] section holds device, rows, channel...
        return GaudiLabsFrameSource((config or load_config()).gaudi)
    raise ValueError(f"unknown frame source {kind!r}; known: {SOURCE_KINDS}")
