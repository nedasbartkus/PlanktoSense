# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Session recording: the CSV writer on its own, then record-start / record-stop end to end
with the simulator and with the Gaudi fake camera."""

import asyncio
import csv
import json
from pathlib import Path

import numpy as np
import pytest

from planktosense_common.testing import attach_fake_client, contract_violations
from spectrometer.gaudi_service import GaudiSpectrometerService
from spectrometer.hal import FrameBatch
from spectrometer.protocol import FrameFlags
from spectrometer.session_record import CSV_NAME, META_NAME, SpectrumCsvRecorder, iso_utc
from spectrometer.sources.gaudi import GaudiLabsFrameSource

from .gaudi_fakes import EXTENT, FakeBackend
from .test_gaudi_service import make_config as gaudi_config
from .test_service import dispatch, make_service

TOPIC = "sensor/spectrometer"


def batch(times, values, sid=1, flags=None, gaps=0, n_pixels=8) -> FrameBatch:
    n = len(times)
    return FrameBatch(
        pixels=np.array([[v] * n_pixels for v in values], dtype=np.uint16),
        frame_counter=np.arange(n, dtype=np.uint32),
        timestamp_ns=np.zeros(n, np.uint64),
        integration_time_us=np.full(n, 1000, np.uint32),
        settings_id=np.full(n, sid, np.uint16),
        light_channel=np.zeros(n, np.uint8),
        flags=np.array(flags or [0] * n, np.uint8),
        aux_monitor=np.zeros(n, np.uint32),
        received_s=np.array(times, np.float64),
        gaps=gaps,
    )


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


# --------------------------------------------------------------------------- writer


def test_bins_average_frames_per_interval(tmp_path):
    rec = SpectrumCsvRecorder(tmp_path, t0=100.0, pixels=(2, 5), wavelengths=None, meta={"a": 1})
    rec.add(batch([100.01, 100.05, 100.09, 100.12], [10, 20, 30, 50], gaps=2))
    rec.add(batch([100.25], [7], flags=[int(FrameFlags.SATURATED)]))
    rec.close()
    rows = read_csv(tmp_path / CSV_NAME)
    assert list(rows[0])[-3:] == ["px0002", "px0003", "px0004"]  # only the chosen pixels
    assert [r["n_frames"] for r in rows] == ["3", "1", "1"]
    assert rows[0]["px0002"] == "20.0" and rows[1]["px0004"] == "50.0"
    assert rows[0]["t_rel_s"] == "0.050" and rows[0]["gaps"] == "2"
    assert rows[0]["time_utc"] == iso_utc(100.05)
    assert rows[2]["saturated_frames"] == "1"
    meta = json.loads((tmp_path / META_NAME).read_text())
    assert meta["a"] == 1 and meta["pixels"] == [2, 5] and meta["interval_s"] == 0.1
    assert rec.summary()["rows"] == 3 and rec.summary()["frames"] == 5


def test_new_settings_close_the_row_and_changing_frames_are_skipped(tmp_path):
    rec = SpectrumCsvRecorder(tmp_path, t0=0.0, pixels=(0, 2), wavelengths=np.array([400.0, 401.5]))
    rec.add(batch([0.01, 0.02], [1, 3], sid=1))
    rec.add(batch([0.03, 0.04], [100, 5], sid=2, flags=[int(FrameFlags.SETTINGS_CHANGING), 0]))
    rec.close()
    rows = read_csv(tmp_path / CSV_NAME)
    assert list(rows[0])[-2:] == ["px0000_400.00nm", "px0001_401.50nm"]
    assert [(r["settings_id"], r["n_frames"], r["px0000_400.00nm"]) for r in rows] == [
        ("1", "2", "2.0"),
        ("2", "1", "5.0"),
    ]


def test_snapshot_writes_one_row_of_n_frames(tmp_path):
    rec = SpectrumCsvRecorder(
        tmp_path, t0=0.0, pixels=(0, 1), wavelengths=None, frames_per_row=3, max_rows=1
    )
    rec.add(batch([0.0, 0.5], [1, 2]))
    assert not rec.done
    rec.add(batch([1.0, 1.5], [3, 99]))
    assert rec.done
    rec.close()
    [row] = read_csv(tmp_path / CSV_NAME)
    assert row["n_frames"] == "3" and row["px0000"] == "2.0"


def test_bad_interval_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        SpectrumCsvRecorder(tmp_path, t0=0, pixels=(0, 1), wavelengths=None, interval_s=0)


# --------------------------------------------------------------------------- simulator


async def test_record_start_stop_with_the_simulator(tmp_path):
    service, client = await make_service(tmp_path)
    service.record_root = tmp_path
    try:
        res = await dispatch(service, {"action": "record-start", "dir": "sessions/s1"})
        assert res["recording"] is True
        reply = await service.dispatch(TOPIC, {"action": "measure"})
        assert "session is being recorded" in reply["error"]["message"]
        again = await service.dispatch(TOPIC, {"action": "record-start", "dir": "sessions/s2"})
        assert "already recording" in again["error"]["message"]
        await asyncio.sleep(0.35)
        config = await dispatch(service, {"action": "get-configuration"})
        assert config["recording"]["light_channel"] == 0  # LED placeholder
        res = await dispatch(service, {"action": "record-stop"})
        assert res["recording"] is False and res["rows"] >= 1
        rows = read_csv(tmp_path / "sessions/s1" / CSV_NAME)
        assert len(rows) == res["rows"]
        assert len(rows[0]) == 9 + service.hal.info().n_pixels
        meta = json.loads((tmp_path / "sessions/s1" / META_NAME).read_text())
        assert meta["kind"] == "recording" and meta["light_channel"] == 0
        # measurements work again afterwards
        assert (await dispatch(service, {"action": "measure"}))["measurement_id"]
        reply = await service.dispatch(TOPIC, {"action": "record-stop"})
        assert reply["error"]["message"] == "not recording"
        assert not contract_violations(service, client)
    finally:
        await service.handle_stop({})


async def test_record_dir_must_stay_in_the_data_volume(tmp_path):
    service, _ = await make_service(tmp_path)
    service.record_root = tmp_path / "data"
    reply = await service.dispatch(TOPIC, {"action": "record-start", "dir": "../outside"})
    assert "inside" in reply["error"]["message"]
    reply = await service.dispatch(TOPIC, {"action": "record-start"})
    assert "error" in reply  # dir is required by the contract


async def test_spectrometer_snapshot_with_the_simulator(tmp_path):
    service, _ = await make_service(tmp_path, n_average=5)
    service.record_root = tmp_path
    res = await dispatch(service, {"action": "record-start", "dir": "snap", "snapshot": True})
    assert res["rows"] == 1 and res["snapshot"] is True
    [row] = read_csv(tmp_path / "snap" / CSV_NAME)
    assert row["n_frames"] == "5"
    assert service._recording is None


# --------------------------------------------------------------------------- Gaudi


@pytest.fixture
async def gaudi(tmp_path):
    config = gaudi_config(tmp_path)
    source = GaudiLabsFrameSource(config.gaudi, FakeBackend(), retry_s=0.02, idle_close_s=0.05)
    service = GaudiSpectrometerService(source, config)
    service._default_gaudi = lambda: config.gaudi  # type: ignore[method-assign]
    service.record_root = tmp_path
    client = attach_fake_client(service)
    await service.on_startup()
    yield service, client
    for task in list(service._tasks):
        task.cancel()
    await asyncio.gather(*service._tasks, return_exceptions=True)
    source.close()


async def test_gaudi_recording_keeps_the_extent_and_survives_the_live_view(gaudi, tmp_path):
    service, client = gaudi
    await dispatch(service, {"action": "start-live", "timeout_s": 1})
    await dispatch(service, {"action": "record-start", "dir": "rec", "interval_s": 0.05})
    await dispatch(service, {"action": "stop-live"})
    await asyncio.sleep(0.4)  # the live loop ends meanwhile: the camera must keep streaming
    await dispatch(service, {"action": "set-configuration", "integration_time_us": 20_000})
    await asyncio.sleep(0.3)
    res = await dispatch(service, {"action": "record-stop"})
    rows = read_csv(tmp_path / "rec" / CSV_NAME)
    assert len(rows) == res["rows"] > 4
    assert len(rows[0]) == 9 + EXTENT[1] - EXTENT[0]
    assert list(rows[0])[9] == f"px{EXTENT[0]:04d}"
    assert {r["integration_time_us"] for r in rows} == {"10000", "20000"}
    meta = json.loads((tmp_path / "rec" / META_NAME).read_text())
    assert meta["gaudi"]["extent"] == list(EXTENT) and meta["led"]
    assert not contract_violations(service, client)


async def test_gaudi_snapshot(gaudi, tmp_path):
    service, _ = gaudi
    res = await dispatch(service, {"action": "record-start", "dir": "snap", "snapshot": True})
    [row] = read_csv(tmp_path / "snap" / CSV_NAME)
    assert res["rows"] == 1 and row["n_frames"] == "4"
