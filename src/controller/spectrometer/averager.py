# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Frame averaging on the Rock.

Frames are grouped by ``(phase, settings_id, integration_time_us, light_channel)`` and each group
is averaged separately, so frames taken with different settings are never mixed. Frames flagged
``SETTINGS_CHANGING`` are discarded, and so are the first ``settle_frames`` of every group.

Saturation is checked on the raw frames, before averaging (an average can hide a clipped
frame): a frame is saturated if any pixel reaches ``saturation_threshold`` or the source flagged it
(``FrameFlags.SATURATED``). Policy ``flag`` keeps
saturated frames and counts them; ``drop`` excludes them from the average (still counted).

Running sums (shifted by the first frame for numerical stability), so memory does not grow with
the number of frames.
"""

import datetime as dt
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from planktosense_analysis.spectrum import AcquisitionSettings, AveragedSpectrum, PhaseRole

from .hal import FrameBatch
from .protocol import FrameFlags

SaturationPolicy = Literal["flag", "drop"]
SATURATION_POLICIES: tuple[SaturationPolicy, ...] = ("flag", "drop")


def iso_utc(t: float) -> str:
    return (
        dt.datetime.fromtimestamp(t, dt.UTC)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


@dataclass(frozen=True)
class GroupKey:
    phase: str
    settings_id: int
    integration_time_us: int
    light_channel: int

    @property
    def settings(self) -> AcquisitionSettings:
        return AcquisitionSettings(self.integration_time_us, self.light_channel)


class _Group:
    def __init__(self, n_pixels: int, settle: int) -> None:
        self.shift: NDArray[np.float64] | None = None
        self.sum = np.zeros(n_pixels)
        self.sumsq = np.zeros(n_pixels)
        self.count = 0
        self.saturated = 0
        self.settle_left = settle
        self.aux_sum = 0.0
        self.t_first: float | None = None
        self.t_last: float | None = None

    def add(
        self,
        pixels: NDArray[np.uint16],
        saturated: NDArray[np.bool_],
        aux: NDArray[np.uint32],
        received: NDArray[np.float64],
        policy: SaturationPolicy,
    ) -> NDArray[np.bool_]:
        """Accumulate; returns which of the given frames were used."""
        used = np.ones(len(pixels), dtype=bool)
        if policy == "drop":
            used &= ~saturated
        self.saturated += int(saturated.sum())
        if not used.any():
            return used
        p = pixels[used].astype(np.float64)
        if self.shift is None:
            self.shift = p[0].copy()
            self.t_first = float(received[used][0])
        p -= self.shift
        self.sum += p.sum(axis=0)
        self.sumsq += np.einsum("ij,ij->j", p, p)
        self.count += int(used.sum())
        self.aux_sum += float(aux[used].sum())
        self.t_last = float(received[used][-1])
        return used


class FrameAverager:
    def __init__(
        self,
        n_pixels: int,
        saturation_threshold: int,
        saturation_policy: SaturationPolicy = "flag",
        settle_frames: int = 0,
        max_frames: int | None = None,
    ) -> None:
        if saturation_policy not in SATURATION_POLICIES:
            raise ValueError(f"saturation_policy must be one of {SATURATION_POLICIES}")
        self.n_pixels = n_pixels
        self.saturation_threshold = saturation_threshold
        self.saturation_policy: SaturationPolicy = saturation_policy
        self.settle_frames = settle_frames
        #: Stop accepting frames into a group once it has this many.
        self.max_frames = max_frames
        self.groups: dict[GroupKey, _Group] = {}
        self.discarded_changing = 0
        self.discarded_settling = 0
        self.dropped: dict[str, int] = {}

    def add(self, batch: FrameBatch, phase: str) -> dict[GroupKey, FrameBatch]:
        """Add a batch of frames taken during ``phase``; returns the frames used, per group."""
        self.dropped[phase] = self.dropped.get(phase, 0) + batch.gaps
        if not len(batch):
            return {}
        if batch.pixels.shape[1] != self.n_pixels:
            raise ValueError(f"expected {self.n_pixels} pixels, got {batch.pixels.shape[1]}")
        changing = (batch.flags & np.uint8(FrameFlags.SETTINGS_CHANGING)) != 0
        self.discarded_changing += int(changing.sum())
        keys = np.stack(
            [
                batch.settings_id.astype(np.int64),
                batch.integration_time_us.astype(np.int64),
                batch.light_channel.astype(np.int64),
            ],
            axis=1,
        )
        # A source that sums pixels (Gaudi camera) can only see a clipped pixel before summing,
        # so its SATURATED frame flag counts as well.
        saturated = (batch.pixels.max(axis=1) >= self.saturation_threshold) | (
            (batch.flags & np.uint8(FrameFlags.SATURATED)) != 0
        )
        used_by_group: dict[GroupKey, FrameBatch] = {}
        for sid, integ, channel in np.unique(keys[~changing], axis=0):
            key = GroupKey(phase, int(sid), int(integ), int(channel))
            group = self.groups.get(key)
            if group is None:
                group = self.groups[key] = _Group(self.n_pixels, self.settle_frames)
            idx = np.flatnonzero(
                ~changing & (keys[:, 0] == sid) & (keys[:, 1] == integ) & (keys[:, 2] == channel)
            )
            if group.settle_left:
                skip = min(group.settle_left, len(idx))
                group.settle_left -= skip
                self.discarded_settling += skip
                idx = idx[skip:]
            if self.max_frames is not None:
                idx = idx[: max(0, self.max_frames - group.count)]
            if not len(idx):
                continue
            used = group.add(
                batch.pixels[idx],
                saturated[idx],
                batch.aux_monitor[idx],
                batch.received_s[idx],
                self.saturation_policy,
            )
            mask = np.zeros(len(batch), dtype=bool)
            mask[idx[used]] = True
            used_by_group[key] = batch.select(mask)
        return used_by_group

    def count(self, key: GroupKey) -> int:
        group = self.groups.get(key)
        return 0 if group is None else group.count

    def result(
        self, key: GroupKey, role: PhaseRole, dropped: int | None = None
    ) -> AveragedSpectrum:
        group = self.groups.get(key)
        if group is None or group.count == 0 or group.shift is None:
            raise ValueError(f"no frames for {key}")
        n = group.count
        mean_shifted = group.sum / n
        var = np.zeros(self.n_pixels)
        if n > 1:
            var = np.clip((group.sumsq - n * mean_shifted**2) / (n - 1), 0.0, None)
        aux = group.aux_sum / n
        assert group.t_first is not None and group.t_last is not None
        return AveragedSpectrum(
            phase=key.phase,
            role=role,
            settings=key.settings,
            mean=group.shift + mean_shifted,
            std=np.sqrt(var),
            n_averaged=n,
            t_start=iso_utc(group.t_first),
            t_end=iso_utc(group.t_last),
            n_saturated_frames=group.saturated,
            n_dropped_frames=self.dropped.get(key.phase, 0) if dropped is None else dropped,
            settings_id=key.settings_id,
            aux_monitor=aux if aux > 0 else None,
        )
