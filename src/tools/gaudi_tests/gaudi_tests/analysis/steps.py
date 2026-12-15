# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Steps in a per-frame signal (band mean): where they happen and how long they take to settle.

"Settled" = every following frame within ``tolerance`` x step size of the new level (2 % by
default), the usual definition of settling time; using the step size, not the new level, keeps
it meaningful when the new level is near 0 (fiber covered).
"""

from dataclasses import asdict, dataclass

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]


def detect_steps(
    signal: NDArray[np.floating], low: float = 0.35, high: float = 0.65, min_range: float = 1.0
) -> list[tuple[int, str]]:
    """Transitions between a low and a high level, with hysteresis.

    Levels are the 5th/95th percentiles; a frame is "high" above ``high`` and "low" below
    ``low`` of the way between them. Returns ``(index of the first frame in the new state,
    "up" | "down")``. No steps if the levels differ by less than ``min_range``.
    """
    s = np.asarray(signal, np.float64)
    lo, hi = np.percentile(s, 5), np.percentile(s, 95)
    if hi - lo < min_range:
        return []
    t_lo, t_hi = lo + low * (hi - lo), lo + high * (hi - lo)
    state: str | None = None
    steps: list[tuple[int, str]] = []
    for i, v in enumerate(s):
        new = "high" if v >= t_hi else "low" if v <= t_lo else state
        if state is not None and new != state:
            steps.append((i, "up" if new == "high" else "down"))
        state = new
    return steps


@dataclass(frozen=True)
class Settle:
    start: int  # reference frame: the step (or the frame index of the command)
    onset: int  # first frame that left the old level (> tolerance x step)
    settled: int  # first frame from which every frame is within tolerance of the new level
    old_level: float
    new_level: float

    @property
    def latency(self) -> int:
        """Frames from ``start`` until the change shows (stale buffers for a command)."""
        return self.onset - self.start

    @property
    def frames(self) -> int:
        """Frames from the first changed frame until settled."""
        return self.settled - self.onset

    @property
    def total(self) -> int:
        """Frames from ``start`` until settled (what must be discarded after a change)."""
        return self.settled - self.start

    def to_dict(self) -> dict[str, float | int]:
        return {**asdict(self), "latency": self.latency, "frames": self.frames, "total": self.total}


def settle_after(
    signal: NDArray[np.floating],
    start: int,
    end: int | None = None,
    tolerance: float = 0.02,
    before: int | None = None,
    tail: float = 0.3,
    search_back: int = 0,
    min_step: float = 0.0,
) -> Settle | None:
    """Settling of a step at or after ``start`` (within ``signal[start:end]``).

    Old level: median of the frames before ``start`` (from ``before``); new level: median of the
    last ``tail`` fraction of the segment. ``search_back`` lets the onset precede ``start``
    (a hand-made step starts before the frame that crosses the mid level). None if the
    segment is too short or the step is smaller than ``min_step`` (noise, not a step).
    """
    s = np.asarray(signal, np.float64)
    end = len(s) if end is None else end
    b = 0 if before is None else before
    if start - b < 1 or end - start < 3:
        return None
    old = float(np.median(s[b:start]))
    k = max(1, int(round((end - start) * tail)))
    new = float(np.median(s[end - k : end]))
    step = new - old
    if step == 0 or abs(step) < min_step:
        return None
    tol = tolerance * abs(step)
    lo_i = max(b, start - search_back)
    seg = s[lo_i:end]
    off_old = np.flatnonzero(np.abs(seg - old) > tol)
    onset = lo_i + int(off_old[0]) if off_old.size else start
    outside = np.flatnonzero(np.abs(s[onset:end] - new) > tol)
    settled = onset + int(outside[-1]) + 1 if outside.size else onset
    return Settle(start=start, onset=onset, settled=settled, old_level=old, new_level=new)


def settle_by_diff(
    signal: NDArray[np.floating],
    start: int,
    end: int | None = None,
    before: int | None = None,
    search_back: int = 0,
    quiet: int = 3,
    k: float = 5.0,
    tolerance: float = 0.02,
    min_step: float = 0.0,
) -> Settle | None:
    """Settling of a step at or after ``start``, judged by frame-to-frame changes.

    Robust to a slowly drifting light, unlike comparing with a final level. Noise = robust std
    (MAD) of the frame-to-frame differences before ``start``; a change is a difference above
    ``max(k x noise, tolerance x step)``. Onset = first such change (from ``start -
    search_back``); settled = first frame after which the next ``quiet`` differences are all
    small. Old level: median of up to 10 frames before ``start``; new level: median of the
    ``quiet + 1`` frames from ``settled``. None if there is no change or the step (median of
    the segment minus the old level) is below ``min_step``.
    """
    s = np.asarray(signal, np.float64)
    end = len(s) if end is None else end
    b = 0 if before is None else before
    if start - b < 3 or end - start < quiet + 2:
        return None
    pre = np.diff(s[b:start])
    noise = 1.4826 * float(np.median(np.abs(pre - np.median(pre))))
    old = float(np.median(s[max(b, start - 10) : start]))
    step = float(np.median(s[start:end])) - old
    if step == 0 or abs(step) < min_step:
        return None
    thr = max(k * noise, tolerance * abs(step))
    jump = np.zeros(len(s), bool)  # jump[i]: frame i differs from frame i - 1
    jump[1:] = np.abs(np.diff(s)) > thr
    lo = max(b + 1, start - search_back)
    hits = np.flatnonzero(jump[lo:end])
    if not hits.size:
        return None
    onset = lo + int(hits[0])
    settled = None
    for i in range(onset, end - quiet):
        if not jump[i + 1 : i + 1 + quiet].any():
            settled = i
            break
    if settled is None:
        return None
    new = float(np.median(s[settled : settled + quiet + 1]))
    return Settle(start=start, onset=onset, settled=settled, old_level=old, new_level=new)
