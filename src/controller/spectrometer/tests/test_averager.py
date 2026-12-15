# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import numpy as np
import pytest

from planktosense_analysis.spectrum import PhaseRole
from spectrometer.averager import FrameAverager, GroupKey
from spectrometer.hal import FrameBatch
from spectrometer.protocol import FrameFlags

P = 8


def batch(pixels, sid, integ=1000, channel=0, flags=None, gaps=0, t0=1_700_000_000.0):
    pixels = np.asarray(pixels, dtype=np.uint16)
    n = len(pixels)
    as_arr = lambda v, dt: np.broadcast_to(np.asarray(v, dtype=dt), (n,)).copy()  # noqa: E731
    return FrameBatch(
        pixels=pixels,
        frame_counter=np.arange(n, dtype=np.uint32),
        timestamp_ns=np.arange(n, dtype=np.uint64),
        integration_time_us=as_arr(integ, np.uint32),
        settings_id=as_arr(sid, np.uint16),
        light_channel=as_arr(channel, np.uint8),
        flags=np.zeros(n, np.uint8) if flags is None else np.asarray(flags, np.uint8),
        aux_monitor=np.zeros(n, np.uint32),
        received_s=t0 + np.arange(n, dtype=np.float64),
        gaps=gaps,
    )


def test_groups_never_mix():
    frames = np.array([[100] * P, [200] * P, [100] * P, [200] * P])
    b = batch(frames, sid=[1, 2, 1, 2], channel=[0, 1, 0, 1])
    avg = FrameAverager(P, saturation_threshold=16383)
    used = avg.add(b, "sample")
    k1, k2 = GroupKey("sample", 1, 1000, 0), GroupKey("sample", 2, 1000, 1)
    assert set(used) == {k1, k2}
    np.testing.assert_allclose(avg.result(k1, PhaseRole.SAMPLE).mean, 100)
    np.testing.assert_allclose(avg.result(k2, PhaseRole.SAMPLE).mean, 200)
    assert avg.result(k2, PhaseRole.SAMPLE).settings.light_channel == 1
    # Same settings in another phase is another group too.
    avg.add(batch([[50] * P], sid=1), "dark")
    assert avg.count(GroupKey("dark", 1, 1000, 0)) == 1 and avg.count(k1) == 2


def test_changing_and_settling_frames_are_discarded():
    flags = [FrameFlags.SETTINGS_CHANGING, 0, 0, 0, 0]
    frames = np.array([[999] * P, [1] * P, [2] * P, [10] * P, [20] * P])
    avg = FrameAverager(P, 16383, settle_frames=2)
    avg.add(batch(frames, sid=3, flags=flags), "s")
    key = GroupKey("s", 3, 1000, 0)
    r = avg.result(key, PhaseRole.SAMPLE)
    assert r.n_averaged == 2
    np.testing.assert_allclose(r.mean, 15)
    assert avg.discarded_changing == 1 and avg.discarded_settling == 2


def test_saturation_policies():
    frames = np.array([[100] * P, [16383] + [100] * (P - 1), [100] * P])
    key = GroupKey("s", 1, 1000, 0)
    flag = FrameAverager(P, 16383, "flag")
    flag.add(batch(frames, sid=1), "s")
    r = flag.result(key, PhaseRole.SAMPLE)
    assert r.n_saturated_frames == 1 and r.n_averaged == 3
    drop = FrameAverager(P, 16000, "drop")
    drop.add(batch(frames, sid=1), "s")
    r = drop.result(key, PhaseRole.SAMPLE)
    assert r.n_saturated_frames == 1 and r.n_averaged == 2
    np.testing.assert_allclose(r.mean, 100)
    with pytest.raises(ValueError):
        FrameAverager(P, 16383, "ignore")  # type: ignore[arg-type]


def test_mean_and_std_are_exact_with_large_offsets():
    rng = np.random.default_rng(0)
    frames = (12000 + rng.normal(0, 3, (5000, P))).round().astype(np.uint16)
    avg = FrameAverager(P, 16383)
    for chunk in np.array_split(frames, 7):
        avg.add(batch(chunk, sid=1), "s")
    r = avg.result(GroupKey("s", 1, 1000, 0), PhaseRole.SAMPLE)
    np.testing.assert_allclose(r.mean, frames.mean(axis=0), rtol=1e-12)
    np.testing.assert_allclose(r.std, frames.std(axis=0, ddof=1), rtol=1e-9)


def test_max_frames_gaps_and_times():
    avg = FrameAverager(P, 16383, max_frames=3)
    avg.add(batch(np.ones((5, P)), sid=1, gaps=2), "s")
    key = GroupKey("s", 1, 1000, 0)
    r = avg.result(key, PhaseRole.SAMPLE)
    assert r.n_averaged == 3
    assert r.n_dropped_frames == 2
    assert r.t_start.endswith("Z") and r.t_start < r.t_end
    with pytest.raises(ValueError, match="no frames"):
        avg.result(GroupKey("x", 1, 1000, 0), PhaseRole.SAMPLE)


def test_pixel_count_checked():
    with pytest.raises(ValueError, match="pixels"):
        FrameAverager(4, 16383).add(batch(np.ones((1, P)), sid=1), "s")
