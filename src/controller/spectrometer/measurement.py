# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Measurement sequences and the controller that runs them.

A measurement is a sequence of **phases** (``dark``, ``sample``, ``reference``, one per LED for
absorbance...). Sequences come from configuration, not code. For each phase the controller:

1. sends the phase settings to the source and waits for the acknowledgement (``settings_id``),
2. keeps only frames carrying that ``settings_id`` (the averager also drops
   ``SETTINGS_CHANGING`` frames and the first ``settle_frames``),
3. averages ``n_average`` frames into an ``AveragedSpectrum`` tagged with phase and settings,
4. counts frames lost on the way (counter gaps, overflows, reconnects) -> ``FRAMES_DROPPED``.

Blocking; the service runs it in a worker thread and can cancel it with a ``threading.Event``.
"""

import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from planktosense_analysis.spectrum import AcquisitionSettings, AveragedSpectrum, PhaseRole

from .averager import SATURATION_POLICIES, FrameAverager, GroupKey, SaturationPolicy
from .hal import FrameBatch, FrameSource, SourceError


class MeasurementCancelled(Exception):
    """The measurement was cancelled (``stop`` / shutdown)."""


@dataclass(frozen=True)
class Phase:
    name: str
    role: PhaseRole
    integration_time_us: int
    light_channel: int = 0
    #: Overrides ``AcquisitionOptions.n_average`` for this phase.
    n_average: int | None = None

    def __post_init__(self) -> None:
        if not self.name or not self.name.replace("_", "").replace("-", "").isalnum():
            raise ValueError(f"phase name must be alphanumeric (with _ or -), got {self.name!r}")
        AcquisitionSettings(self.integration_time_us, self.light_channel)  # validates
        if self.n_average is not None and self.n_average < 1:
            raise ValueError("n_average must be >= 1")

    @property
    def settings(self) -> AcquisitionSettings:
        return AcquisitionSettings(self.integration_time_us, self.light_channel)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "role": str(self.role),
            "integration_time_us": self.integration_time_us,
            "light_channel": self.light_channel,
        }
        if self.n_average is not None:
            d["n_average"] = self.n_average
        return d

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], default_integration_time_us: int) -> "Phase":
        unknown = set(data) - {"name", "role", "integration_time_us", "light_channel", "n_average"}
        if unknown:
            raise ValueError(f"unknown phase settings: {sorted(unknown)}")
        try:
            role = PhaseRole(data["role"])
        except (KeyError, ValueError):
            raise ValueError(
                f"phase {data.get('name')!r}: role must be one of {[str(r) for r in PhaseRole]}"
            ) from None
        n_avg = data.get("n_average")
        return cls(
            name=str(data["name"]),
            role=role,
            integration_time_us=int(data.get("integration_time_us", default_integration_time_us)),
            light_channel=int(data.get("light_channel", 0)),
            n_average=None if n_avg is None else int(n_avg),
        )


@dataclass(frozen=True)
class MeasurementSequence:
    name: str
    phases: tuple[Phase, ...]

    def __post_init__(self) -> None:
        if not self.phases:
            raise ValueError(f"sequence {self.name!r} has no phases")
        names = [p.name for p in self.phases]
        if len(set(names)) != len(names):
            raise ValueError(f"sequence {self.name!r} has duplicate phase names: {names}")

    def without_roles(self, roles: Iterable[str]) -> "MeasurementSequence":
        drop = {PhaseRole(r) for r in roles}
        kept = tuple(p for p in self.phases if p.role not in drop)
        return replace(self, phases=kept) if kept else self

    def merged_with(self, other: "MeasurementSequence", name: str) -> "MeasurementSequence":
        """Union by phase name (first definition wins), e.g. fluorescence + absorbance."""
        seen = {p.name for p in self.phases}
        extra = tuple(p for p in other.phases if p.name not in seen)
        return MeasurementSequence(name, self.phases + extra)

    def with_integration_time(self, integration_time_us: int) -> "MeasurementSequence":
        return replace(
            self,
            phases=tuple(replace(p, integration_time_us=integration_time_us) for p in self.phases),
        )

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "phases": [p.to_dict() for p in self.phases]}

    @classmethod
    def from_dict(
        cls, name: str, data: Mapping[str, Any], default_integration_time_us: int
    ) -> "MeasurementSequence":
        phases = data.get("phases")
        if not isinstance(phases, list):
            raise ValueError(f"sequence {name!r} needs a 'phases' list")
        return cls(name, tuple(Phase.from_dict(p, default_integration_time_us) for p in phases))


@dataclass(frozen=True)
class AcquisitionOptions:
    n_average: int = 100
    settle_frames: int = 2
    saturation_threshold: int = 16383
    saturation_policy: SaturationPolicy = "flag"
    settings_timeout_s: float = 5.0
    #: Extra time allowed per phase on top of the expected acquisition time.
    phase_margin_s: float = 10.0
    read_batch: int = 512

    def __post_init__(self) -> None:
        if self.n_average < 1:
            raise ValueError("n_average must be >= 1")
        if self.settle_frames < 0:
            raise ValueError("settle_frames must be >= 0")
        if self.saturation_threshold < 1:
            raise ValueError("saturation_threshold must be >= 1")
        if self.saturation_policy not in SATURATION_POLICIES:
            raise ValueError(f"saturation_policy must be one of {SATURATION_POLICIES}")


FramesHook = Callable[[FrameBatch, Phase], None]
PhaseHook = Callable[[Phase, int, int], None]
LightChannelHook = Callable[[int], None]


@dataclass
class MeasurementController:
    source: FrameSource
    options: AcquisitionOptions = field(default_factory=AcquisitionOptions)
    #: Called with the frames used for a phase (raw storage, live preview).
    on_frames: FramesHook | None = None
    #: Called when a phase starts: (phase, index, total).
    on_phase: PhaseHook | None = None
    #: Switch the external STEMlab LED before applying the matching acquisition settings.
    on_light_channel: LightChannelHook | None = None

    def run(
        self,
        sequence: MeasurementSequence,
        cancel: threading.Event | None = None,
        stop_after: bool = True,
    ) -> list[AveragedSpectrum]:
        """Run every phase; LEDs are switched off afterwards (``stop_after``)."""
        results: list[AveragedSpectrum] = []
        try:
            self.source.start_stream(self.options.settings_timeout_s)
            total = len(sequence.phases)
            for index, phase in enumerate(sequence.phases):
                if self.on_phase is not None:
                    self.on_phase(phase, index, total)
                results.append(self.run_phase(phase, cancel))
        finally:
            if stop_after:
                try:
                    if self.on_light_channel is not None:
                        self.on_light_channel(0)
                finally:
                    try:
                        self.source.stop_stream(self.options.settings_timeout_s)
                    except (SourceError, OSError):
                        pass
        return results

    def _phase_timeout(self, phase: Phase, n: int) -> float:
        max_lines = max(self.source.info().max_lines_per_s, 1.0)
        period = max(phase.integration_time_us * 1e-6, 1.0 / max_lines)
        return (n + self.options.settle_frames + 2) * period * 2.0 + self.options.phase_margin_s

    def run_phase(self, phase: Phase, cancel: threading.Event | None = None) -> AveragedSpectrum:
        opts = self.options
        n = phase.n_average or opts.n_average
        info = self.source.info()
        averager = FrameAverager(
            info.n_pixels,
            opts.saturation_threshold,
            opts.saturation_policy,
            settle_frames=opts.settle_frames,
            max_frames=n,
        )
        reconnects = self.source.stats().reconnects
        if self.on_light_channel is not None:
            self.on_light_channel(phase.light_channel)
        sid = self.source.apply_settings(phase.settings, opts.settings_timeout_s)
        key = GroupKey(phase.name, sid, phase.integration_time_us, phase.light_channel)
        dropped = 0
        deadline = time.monotonic() + self._phase_timeout(phase, n)
        while averager.count(key) < n:
            if cancel is not None and cancel.is_set():
                raise MeasurementCancelled(phase.name)
            if time.monotonic() > deadline:
                raise SourceError(
                    f"phase {phase.name!r}: {averager.count(key)}/{n} frames before timeout"
                )
            batch = self.source.read_frames(opts.read_batch, 0.2)
            dropped += batch.gaps
            stats = self.source.stats()
            if stats.reconnects != reconnects:
                # The link dropped: settings were re-applied with a new settings_id. Restart
                # the phase cleanly and remember that frames were lost.
                reconnects = stats.reconnects
                dropped += 1
                if self.on_light_channel is not None:
                    self.on_light_channel(phase.light_channel)
                sid = self.source.apply_settings(phase.settings, opts.settings_timeout_s)
                key = GroupKey(phase.name, sid, phase.integration_time_us, phase.light_channel)
                averager = FrameAverager(
                    info.n_pixels,
                    opts.saturation_threshold,
                    opts.saturation_policy,
                    settle_frames=opts.settle_frames,
                    max_frames=n,
                )
                continue
            used = averager.add(batch, phase.name)
            if self.on_frames is not None and key in used:
                self.on_frames(used[key], phase)
        return averager.result(key, phase.role, dropped=dropped)
