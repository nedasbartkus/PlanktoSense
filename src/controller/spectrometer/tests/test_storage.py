# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import json
import os
import time

import numpy as np
import pytest

from planktosense_analysis.chlorophyll import FluorescenceBandIntegral
from planktosense_analysis.processing import process_measurement
from planktosense_analysis.spectrum import PhaseRole
from planktosense_analysis.wavelength import SIMULATOR_DEFAULT
from spectrometer.measurement import (
    AcquisitionOptions,
    FramesHook,
    MeasurementController,
    MeasurementSequence,
    Phase,
)
from spectrometer.simulator import SimulatorConfig, SpectrumSimulator
from spectrometer.sources.replay import ReplayFrameSource
from spectrometer.sources.simulated import SimulatedFrameSource
from spectrometer.storage import (
    MeasurementRecord,
    NpzStore,
    RawChunkStore,
    RetentionManager,
    RetentionPolicy,
    make_stores,
    new_measurement_id,
)
from spectrometer.storage.atomic import atomic_path
from spectrometer.storage.base import day_of
from spectrometer.storage.raw import read_raw_chunk

SEQ = MeasurementSequence(
    "fluorescence",
    (Phase("dark", PhaseRole.DARK, 2000), Phase("sample", PhaseRole.SAMPLE, 2000, 1)),
)


def measure(on_frames: FramesHook | None = None, kind: str = "measurement") -> MeasurementRecord:
    src = SimulatedFrameSource(SpectrumSimulator(SimulatorConfig(seed=5)), realtime=False)
    averaged = MeasurementController(src, AcquisitionOptions(n_average=40), on_frames).run(SEQ)
    processed = process_measurement(averaged, SIMULATOR_DEFAULT)
    result = FluorescenceBandIntegral().estimate(processed)
    return MeasurementRecord(
        measurement_id=new_measurement_id(),
        kind=kind,
        sequence=SEQ.name,
        t_start=averaged[0].t_start,
        t_end=averaged[-1].t_end,
        averaged=averaged,
        processed=processed,
        results=[result],
        wavelength_cal=SIMULATOR_DEFAULT,
        metadata={"source": "simulator"},
    )


def assert_round_trip(record, loaded):
    assert loaded.measurement_id == record.measurement_id
    assert [a.phase for a in loaded.averaged] == ["dark", "sample"]
    for a, b in zip(record.averaged, loaded.averaged, strict=True):
        np.testing.assert_array_equal(a.mean, b.mean)
        np.testing.assert_array_equal(a.std, b.std)
        assert a.metadata() == b.metadata()
    s, t = record.processed["sample"], loaded.processed["sample"]
    np.testing.assert_array_equal(s.values, t.values)
    np.testing.assert_array_equal(s.wavelength_nm, t.wavelength_nm)
    assert s.flags == t.flags and s.settings == t.settings
    assert loaded.metadata["results"][0]["method"] == "fluorescence"
    assert loaded.metadata["wavelength_calibration"]["version"] == SIMULATOR_DEFAULT.version


def test_measurement_id():
    mid = new_measurement_id()
    assert len(mid) == 23 and mid[8] == "T" and mid[15] == "Z"
    assert day_of("20261126T120000Z-a1b2c3") == "2026-11-26"
    assert day_of("garbage") == "undated"
    assert new_measurement_id() != new_measurement_id()


def test_npz_round_trip(tmp_path):
    record = measure()
    store = NpzStore(tmp_path)
    [stored] = store.write_measurement(record)
    assert (
        stored.path.endswith(".npz")
        and f"/measurements/{day_of(record.measurement_id)}/" in stored.path
    )
    assert_round_trip(record, store.read_measurement(stored.path))
    with np.load(stored.path, allow_pickle=False) as data:  # plain numpy can read it
        assert "averaged/sample/mean" in data.files


def test_references_go_to_their_own_folder(tmp_path):
    [stored] = NpzStore(tmp_path).write_measurement(measure(kind="reference"))
    assert "/references/reference_" in stored.path


def test_hdf5_round_trip(tmp_path):
    pytest.importorskip("h5py")
    from spectrometer.storage.hdf5 import Hdf5Store

    record = measure()
    store = Hdf5Store(tmp_path)
    [stored] = store.write_measurement(record)
    assert stored.path.endswith(".h5")
    assert_round_trip(record, store.read_measurement(stored.path))


def test_atomic_write_leaves_nothing_on_failure(tmp_path):
    target = tmp_path / "x.bin"
    target.write_bytes(b"old")
    with pytest.raises(RuntimeError):
        with atomic_path(target) as tmp:
            tmp.write_bytes(b"half")
            raise RuntimeError("crash mid-write")
    assert target.read_bytes() == b"old"
    assert os.listdir(tmp_path) == ["x.bin"]
    with atomic_path(target) as tmp:
        assert tmp.parent == tmp_path and tmp.name.startswith(".x.bin.")
        tmp.write_bytes(b"new")
    assert target.read_bytes() == b"new" and os.listdir(tmp_path) == ["x.bin"]


def test_raw_chunks_and_replay(tmp_path):
    raw = RawChunkStore(tmp_path, chunk_frames=16, source="simulator")
    mid = new_measurement_id()
    record = measure(on_frames=lambda batch, phase: raw.write_frames(batch, mid, phase.name))
    raw.flush()
    raw.wait_idle()
    chunks = raw.completed_chunks()
    assert raw.completed_chunks() == []  # drained
    # 40 frames per phase, at most 16 per chunk, one phase per chunk -> 3 + 3 chunks.
    assert [c.phase for c in chunks] == ["dark"] * 3 + ["sample"] * 3
    assert sum(c.n_spectra for c in chunks) == 80
    first = chunks[0]
    assert os.path.getsize(first.path) == first.n_spectra * 2048 * 2
    sidecar, pixels = read_raw_chunk(first.path)
    assert sidecar["measurement_id"] == mid and sidecar["settings"]["light_channel"] == 0
    assert pixels.shape == (first.n_spectra, 2048) and pixels.dtype == np.dtype("<u2")
    assert len(sidecar["frame_counter"]) == first.n_spectra
    assert not any(n.endswith(".tmp") for n in os.listdir(os.path.dirname(first.path)))

    # Replaying the raw chunks through the same sequence reproduces the averages exactly.
    replay = ReplayFrameSource(tmp_path / "raw", loop=False)
    replayed = MeasurementController(replay, AcquisitionOptions(n_average=40, settle_frames=0)).run(
        SEQ
    )
    for original, again in zip(record.averaged, replayed, strict=True):
        np.testing.assert_allclose(again.mean, original.mean)
        assert again.settings == original.settings
    raw.close()


def test_raw_paused_and_queue_full(tmp_path):
    raw = RawChunkStore(tmp_path, chunk_frames=4, max_pending=1)
    raw.paused = True
    src = SimulatedFrameSource(SpectrumSimulator(SimulatorConfig(seed=1)), realtime=False)
    src.start_stream()
    raw.write_frames(src.read_frames(8, 1), "m", "dark")
    assert raw.skipped_frames == 8 and raw.completed_chunks() == []
    raw.paused = False
    raw._jobs.put(None)  # stop the writer thread so the queue stays full
    raw._writer.join()
    raw._jobs.put_nowait(None)  # occupy the single slot
    raw.write_frames(src.read_frames(8, 1), "m", "dark")  # two chunks of 4, both dropped
    assert raw.dropped_chunks == 2


def test_make_stores(tmp_path):
    stores = make_stores(["npz", " raw ", "npz"], tmp_path)
    assert [s.store_name for s in stores] == ["npz", "raw"]
    for s in stores:
        s.close()
    with pytest.raises(ValueError, match="unknown spectrum store"):
        make_stores(["parquet"], tmp_path)


# ------------------------------------------------------------------ retention


def touch(path, size, age_s, now):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0" * size)
    os.utime(path, (now - age_s, now - age_s))
    return path


def test_retention_age_and_size(tmp_path):
    now = time.time()
    old = touch(tmp_path / "measurements/d1/old.npz", 100, 40 * 86400, now)
    raw_bin = touch(tmp_path / "raw/d2/a_dark_0000.bin", 1000, 3600, now)
    raw_json = touch(tmp_path / "raw/d2/a_dark_0000.json", 50, 3600, now)
    newer_raw = touch(tmp_path / "raw/d2/b_dark_0000.bin", 1000, 60, now)
    meas = touch(tmp_path / "measurements/d2/m.npz", 500, 7200, now)
    ref_old = touch(tmp_path / "references/reference_r1.npz", 300, 50 * 86400, now)
    ref_new = touch(tmp_path / "references/reference_r2.npz", 300, 100, now)
    stale_tmp = touch(tmp_path / "raw/d2/.x.bin.abc.tmp", 10, 7200, now)

    policy = RetentionPolicy(max_bytes=2500, max_age_s=30 * 86400, min_free_bytes=None)
    report = RetentionManager(tmp_path, policy).enforce(now)
    assert not old.exists() and not ref_old.exists()  # age
    assert not stale_tmp.exists()
    # 1000 + 50 + 1000 + 500 + 300 = 2850 > 2500: the oldest raw chunk goes, with its sidecar.
    assert not raw_bin.exists() and not raw_json.exists()
    assert newer_raw.exists() and meas.exists() and ref_new.exists()
    assert report.used_bytes == 1800 and not report.raw_paused
    assert report.warning is False


def test_retention_keeps_newest_reference_and_pauses_raw(tmp_path):
    now = time.time()
    ref = touch(tmp_path / "references/reference_r.npz", 300, 100 * 86400, now)
    dark = touch(tmp_path / "references/dark_d.npz", 300, 10, now)  # newer, other kind
    touch(tmp_path / "raw/d/a_s_0000.bin", 1000, 10, now)
    policy = RetentionPolicy(max_bytes=100, max_age_s=86400, min_free_bytes=None)
    report = RetentionManager(tmp_path, policy).enforce(now)
    assert ref.exists() and dark.exists()  # never delete the reference / dark in use
    assert report.raw_paused and report.warning
    assert report.to_dict()["storage_used_bytes"] == 600


def test_retention_min_free(tmp_path):
    now = time.time()
    a = touch(tmp_path / "raw/d/a_s_0000.bin", 1000, 300, now)
    b = touch(tmp_path / "raw/d/b_s_0000.bin", 1000, 200, now)
    free = {"bytes": 500}

    def disk_usage(_):
        deleted = sum(not p.exists() for p in (a, b)) * 1000
        return (10_000, 0, free["bytes"] + deleted)

    policy = RetentionPolicy(max_bytes=None, max_age_s=None, min_free_bytes=1200)
    report = RetentionManager(tmp_path, policy, disk_usage).enforce(now)
    assert not a.exists() and b.exists()
    assert not report.raw_paused
    assert report.free_bytes == 1500


def test_retention_warning_threshold(tmp_path):
    now = time.time()
    touch(tmp_path / "measurements/d/m.npz", 950, 10, now)
    report = RetentionManager(
        tmp_path, RetentionPolicy(max_bytes=1000, min_free_bytes=None)
    ).enforce(now)
    assert report.warning and not report.raw_paused
    assert "95%" in report.messages[0]
    assert json.dumps(report.to_dict())
