# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""GaudiSpectrometerService end to end against a fake camera: captures, live view, settings,
calibration, listing and CSV; every publish checked against the contract."""

import asyncio
import json
import time
import tomllib
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from planktosense_common.testing import FakeClient, attach_fake_client, contract_violations
from spectrometer import gaudi_settings as gs
from spectrometer.config import SpectrometerConfig, StorageConfig
from spectrometer.gaudi_service import LED_STATUS, GaudiSpectrometerService
from spectrometer.hal import LinkState
from spectrometer.sources.gaudi import GaudiLabsFrameSource, ReplayBackend
from spectrometer.storage import NpzStore, RetentionPolicy

from .gaudi_fakes import (
    BLUE,
    EXTENT,
    FIXTURE,
    ROWS,
    SECOND,
    WIDTH,
    FakeBackend,
    scene,
    small_config,
)

TOPIC = "sensor/spectrometer"
N_ROWS = ROWS[1] - ROWS[0]


def make_config(tmp_path: Path, **gaudi: Any) -> SpectrometerConfig:
    return SpectrometerConfig(
        storage=StorageConfig(
            spectra_dir=str(tmp_path / "spectra"),
            retention=RetentionPolicy(max_bytes=None, max_age_s=None, min_free_bytes=None),
        ),
        gaudi=small_config(
            settings_file=str(tmp_path / "config" / "spectrometer.gaudi.toml"),
            calibration_dir=str(tmp_path / "config" / "calibration"),
            **gaudi,
        ),
    )


class Harness:
    def __init__(self, tmp_path: Path, backend: Any = None, **gaudi: Any) -> None:
        self.config = make_config(tmp_path, **gaudi)
        self.backend = backend or FakeBackend()
        self.source = GaudiLabsFrameSource(
            self.config.gaudi, self.backend, retry_s=0.02, idle_close_s=0.05
        )
        self.service = GaudiSpectrometerService(self.source, self.config)
        self.service._default_gaudi = lambda: self.config.gaudi  # type: ignore[method-assign]
        self.client: FakeClient = attach_fake_client(self.service)

    async def start(self) -> "Harness":
        await self.service.on_startup()
        return self

    async def call(self, action: str, **params: Any) -> Any:
        reply = await self.service.dispatch(TOPIC, {"action": action, **params})
        assert "result" in reply, reply
        return reply["result"]

    async def error(self, action: str, **params: Any) -> str:
        reply = await self.service.dispatch(TOPIC, {"action": action, **params})
        assert "error" in reply, reply
        return reply["error"]["message"]

    def data(self, sub: str) -> list[Any]:
        return self.client.payloads(f"data/spectrometer/{sub}")

    def assert_clean(self) -> None:
        assert not contract_violations(self.service, self.client)
        for m in self.client.messages:  # bulk-data rule; only the camera view may be bigger
            limit = 64_000 if m.topic == "data/spectrometer/frame" else 16_000
            assert len(json.dumps(m.payload)) < limit, m.topic

    async def close(self) -> None:
        for task in list(self.service._tasks):
            task.cancel()
        await asyncio.gather(*self.service._tasks, return_exceptions=True)
        self.source.close()


@pytest.fixture
async def h(tmp_path):
    harness = await Harness(tmp_path).start()
    yield harness
    await harness.close()


async def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        await asyncio.sleep(0.01)


async def test_capture_without_dark_stores_raw_counts_and_metadata(h):
    result = await h.call("measure", label="torch on paper")
    assert result["label"] == "torch on paper" and result["results"] == []
    loaded = NpzStore(h.service.spectra_dir).read_measurement(result["files"][0])
    [avg] = loaded.averaged
    assert avg.phase == "sample" and avg.n_averaged == 4 and avg.settings.light_channel == 0
    assert avg.mean[BLUE] == pytest.approx(100 * N_ROWS)  # raw summed counts
    sample = loaded.processed["sample"]
    assert "NO_DARK" in {str(f) for f in sample.flags}
    assert sample.values[BLUE] == pytest.approx(100 * N_ROWS / 10.0)  # counts per ms

    meta = loaded.metadata["metadata"]
    assert meta["label"] == "torch on paper" and meta["source_kind"] == "gaudi"
    assert meta["dark_id"] is None and meta["led"] == LED_STATUS
    assert meta["gaudi"] == {
        "device": "gaudi-labs fake",
        "rows": list(ROWS),
        "channel": "Y",
        "orientation": "blue_left",
        "extent": list(EXTENT),
        "integration_time_us": 10_000,
        "exposure_time_absolute": 100,
        "n_average": 4,
        "full_scale": 255 * N_ROWS,
        "pixel_saturation_level": 235,
        "saturated_frames": 0,
        "max_pixel": 100,
        "saturated_pct": 0.0,
    }
    assert loaded.metadata["wavelength_calibration"]["version"] == gs.UNCALIBRATED_VERSION
    assert loaded.metadata["t_start"].endswith("Z")

    [spectrum] = h.data("spectrum")
    assert spectrum["values"]["light_channel"] == 0 and spectrum["values"]["kind"] == "measurement"
    assert not h.data("chlorophyll")  # no chlorophyll estimate with this source
    assert "capture" in await h.error("capture-reference")
    h.assert_clean()


async def test_dark_is_subtracted_and_referenced(h):
    h.backend.image = np.full_like(scene(), 5)
    dark = await h.call("capture-dark", label="cap on")
    assert dark["kind"] == "dark" and "references" in dark["files"][0]
    h.backend.image = scene(level=100, dark=5)
    result = await h.call("measure")
    loaded = NpzStore(h.service.spectra_dir).read_measurement(result["files"][0])
    assert loaded.metadata["metadata"]["dark_id"] == dark["measurement_id"]
    sample = loaded.processed["sample"]
    assert not sample.flags
    assert sample.values[BLUE] == pytest.approx((100 - 5) * N_ROWS / 10.0)
    assert sample.values[5] == pytest.approx(0.0)

    info = (await h.call("get-configuration"))["dark"]
    assert info["measurement_id"] == dark["measurement_id"] and info["usable"]
    assert 0 <= info["age_s"] < 60
    # another exposure or another band: that dark no longer fits
    await h.call("set-configuration", integration_time_us=20_000)
    assert not (await h.call("get-configuration"))["dark"]["usable"]
    await h.call("set-configuration", integration_time_us=10_000, gaudi_rows=[41, 51])
    assert not (await h.call("get-configuration"))["dark"]["usable"]
    result = await h.call("measure")
    loaded = NpzStore(h.service.spectra_dir).read_measurement(result["files"][0])
    assert loaded.metadata["metadata"]["dark_id"] is None
    h.assert_clean()


async def test_saturation_is_recorded(h):
    h.backend.image = scene(level=235)
    result = await h.call("measure")
    loaded = NpzStore(h.service.spectra_dir).read_measurement(result["files"][0])
    assert loaded.averaged[0].n_saturated_frames == 4
    assert "SATURATED" in {str(f) for f in loaded.processed["sample"].flags}
    assert loaded.metadata["metadata"]["gaudi"]["saturated_frames"] == 4
    assert h.data("spectrum")[0]["values"]["saturated_frames"] == 4


async def test_list_and_export_csv(h):
    assert "start the live view" in await h.error("export-csv")  # nothing live yet
    h.backend.image = np.full_like(scene(), 5)
    await h.call("capture-dark")
    await asyncio.sleep(1.1)  # measurement ids have 1 s resolution
    h.backend.image = scene(level=100, dark=5)
    first = await h.call("measure", label="one")
    await asyncio.sleep(1.1)  # measurement ids have 1 s resolution
    second = await h.call("measure", label="two")
    listed = (await h.call("list-measurements"))["measurements"]
    assert [m["label"] for m in listed[:2]] == ["two", "one"]
    assert {m["kind"] for m in listed} == {"measurement", "dark"} and len(listed) == 3
    assert listed[0]["measurement_id"] == second["measurement_id"]
    assert listed[0]["integration_time_us"] == 10_000 and listed[0]["n_averaged"] == 4
    assert listed[0]["dark_id"] and listed[0]["rows"] == list(ROWS)
    assert len((await h.call("list-measurements", limit=1))["measurements"]) == 1

    out = await h.call("export-csv", measurement_id=first["measurement_id"])
    assert out["filename"] == f"spectrum_{first['measurement_id']}.csv"
    lines = out["csv"].splitlines()
    body = [x for x in lines if not x.startswith("#")]
    assert "# label: one" in lines and any("dark_id: 2" in x for x in lines)
    assert body[0] == "pixel,wavelength_nm,raw_counts,dark_subtracted_counts,counts_per_ms"
    assert len(body) == 1 + EXTENT[1] - EXTENT[0]
    row = dict(zip(body[0].split(","), body[1 + BLUE - EXTENT[0]].split(","), strict=True))
    assert row["pixel"] == str(BLUE) and row["wavelength_nm"] == ""  # not calibrated yet
    assert float(row["raw_counts"]) == 100 * N_ROWS
    assert float(row["dark_subtracted_counts"]) == pytest.approx(95 * N_ROWS)
    assert float(row["counts_per_ms"]) == pytest.approx(9.5 * N_ROWS)
    assert "no stored measurement" in await h.error("export-csv", measurement_id="nope")


async def test_live_view_publishes_line_and_camera_image(h):
    result = await h.call("start-live", frames=True, timeout_s=5)
    assert result == {"live": True, "frames": True, "timeout_s": 5.0}
    await wait_until(lambda: len(h.data("live")) >= 3 and len(h.data("frame")) >= 2)
    live = h.data("live")[-1]["values"]
    assert len(live["counts"]) == WIDTH and live["counts"][BLUE] == 100 * N_ROWS
    assert live["full_scale"] == 255 * N_ROWS and live["max_pixel"] == 100
    assert live["saturated"] is False and live["rows"] == list(ROWS)
    assert live["wavelength_cal_version"] == gs.UNCALIBRATED_VERSION
    frame = h.data("frame")[-1]["values"]
    assert frame["row0"] == 0 and frame["width"] == WIDTH and frame["orientation"] == "blue_left"
    assert frame["rows"] == list(ROWS) and frame["extent"] == list(EXTENT)
    assert frame["max_pixel"] == 100 and frame["saturated_pct"] == 0.0
    assert (await h.call("get-configuration"))["gaudi"]["live"] is True

    csv = (await h.call("export-csv"))["csv"]  # the live spectrum, never stored
    assert "# live spectrum (not a stored capture)" in csv
    assert not list(Path(h.service.spectra_dir).rglob("*.npz"))

    assert await h.call("stop-live") == {"live": False}
    await wait_until(lambda: not h.service.live)
    await wait_until(lambda: h.source.stats().link is LinkState.IDLE)
    assert h.data("stats")[-1]["values"]["source"] == "gaudi"
    h.assert_clean()


async def test_camera_view_is_rate_limited(tmp_path):
    h = await Harness(tmp_path, frame_interval_s=0.25, live_interval_s=0.1).start()
    try:
        await h.call("start-live", frames=True, timeout_s=5)
        await wait_until(lambda: len(h.data("frame")) >= 1)
        start, n0, l0 = time.monotonic(), len(h.data("frame")), len(h.data("live"))
        await asyncio.sleep(1.0)
        elapsed = time.monotonic() - start
        assert 2 <= len(h.data("frame")) - n0 <= elapsed / 0.25 + 1  # camera at 500 fps
        assert len(h.data("live")) - l0 <= elapsed / 0.1 + 1
    finally:
        await h.close()


async def test_live_view_stops_without_keep_alive(h):
    await h.call("start-live", frames=True, timeout_s=1)
    await wait_until(lambda: len(h.data("frame")) >= 1)
    await asyncio.sleep(0.5)
    await h.call("start-live", frames=True, timeout_s=1)  # keep-alive
    await asyncio.sleep(0.7)
    assert h.service.live  # still alive past the first deadline
    await wait_until(lambda: not h.service.live, timeout=3.0)
    await wait_until(lambda: not h.backend.is_open)  # camera released
    count = len(h.data("frame")) + len(h.data("live"))
    await asyncio.sleep(0.3)
    assert len(h.data("frame")) + len(h.data("live")) == count


async def test_capture_during_live_uses_the_same_stream(h):
    await h.call("start-live", frames=True, timeout_s=10)
    await wait_until(lambda: len(h.data("live")) >= 2)
    before = len(h.data("live"))
    result = await h.call("measure")
    assert Path(result["files"][0]).is_file()
    assert len(h.backend.opens) == 1  # the camera was opened once, never twice
    await wait_until(lambda: len(h.data("live")) > before + 2)  # preview carries on
    assert h.service.live and len(h.backend.opens) == 1


async def test_live_filter_smooths_only_the_preview(h):
    await h.call("set-configuration", live_filter=0.9)
    await h.call("start-live", timeout_s=10)
    await wait_until(lambda: len(h.data("live")) >= 2)
    h.backend.image = scene(level=200)
    n = len(h.data("live"))
    await wait_until(lambda: len(h.data("live")) > n)
    smoothed = h.data("live")[-1]["values"]
    assert smoothed["filter"] == 0.9 and 100 * N_ROWS < smoothed["counts"][BLUE] < 200 * N_ROWS
    result = await h.call("measure")  # stored captures: plain frame average, no EMA
    loaded = NpzStore(h.service.spectra_dir).read_measurement(result["files"][0])
    assert loaded.averaged[0].mean[BLUE] == pytest.approx(200 * N_ROWS)
    assert "invalid payload" in await h.error("set-configuration", live_filter=0.95)


async def test_settings_from_the_ui_and_rejections(h):
    cfg = await h.call(
        "set-configuration",
        gaudi_rows=[38, 54],
        gaudi_extent=[20, 300],
        gaudi_channel="gray",
        gaudi_orientation="blue_right",
        integration_time_us=56_800,
        n_average=8,
        live_filter=0.5,
    )
    g = cfg["gaudi"]
    assert (g["rows"], g["extent"], g["channel"]) == ([38, 54], [20, 300], "gray")
    assert g["orientation"] == "blue_right" and g["integration_time_us"] == 56_800
    assert cfg["integration_time_us"] == 56_800 and cfg["n_average"] == 8
    assert g["full_scale"] == 255 * 16 and g["pixel_saturation_level"] == 255
    assert (g["integration_time_min_us"], g["integration_time_max_us"]) == (5_000, 1_000_000)
    assert cfg["led"] == LED_STATUS and cfg["source"]["light_control"] == LED_STATUS
    assert h.source.band.flip and h.source.band.rows == (38, 54)

    assert "100 us steps" in await h.error("set-configuration", integration_time_us=10_050)
    assert "camera range" in await h.error("set-configuration", integration_time_us=2_000)
    assert "outside" in await h.error("set-configuration", gaudi_rows=[90, 200])
    assert "outside" in await h.error("set-configuration", gaudi_extent=[0, 5000])
    assert "invalid payload" in await h.error("set-configuration", gaudi_channel="X")
    assert (await h.call("get-configuration"))["gaudi"]["rows"] == [38, 54]  # unchanged


async def test_auto_band_sets_the_rows(h):
    await h.call("set-configuration", gaudi_rows=[10, 20])
    h.backend.image = np.roll(scene(), 6, axis=0)
    result = await h.call("auto-band")
    assert result == {"rows": [ROWS[0] + 6, ROWS[1] + 6]}
    assert h.source.band.rows == (ROWS[0] + 6, ROWS[1] + 6)
    await wait_until(lambda: not h.backend.is_open)  # it only borrowed the camera
    h.backend.image = np.full_like(scene(), 5)
    await asyncio.sleep(0.1)
    assert "no band" in await h.error("auto-band")


async def test_store_settings_survives_a_restart_and_reset_goes_back(tmp_path):
    h = await Harness(tmp_path).start()
    try:
        await h.call(
            "set-configuration", gaudi_rows=[38, 54], integration_time_us=56_800, live_filter=0.5
        )
        stored = await h.call("store-settings")
        path = Path(stored["path"])
        assert stored["stored"]["rows"] == [38, 54]
        assert tomllib.loads(path.read_text())["gaudi"]["integration_time_us"] == 56_800
        assert (await h.call("get-configuration"))["gaudi"]["settings_stored"] is True
    finally:
        await h.close()

    # "restart": the config layering finds the stored file again
    from spectrometer.config import load_config

    env = {"SPECTROMETER_SOURCE": "gaudi", "GAUDI_SETTINGS_FILE": str(path)}
    restarted = load_config(env=env).gaudi
    assert restarted.rows == (38, 54) and restarted.integration_time_us == 56_800
    assert restarted.live_filter == 0.5

    h2 = Harness(tmp_path)
    h2.service.config = h2.service.config  # same defaults as the first run
    await h2.start()
    try:
        await h2.call("set-configuration", gaudi_rows=[38, 54], integration_time_us=56_800)
        cfg = await h2.call("reset-settings")
        assert cfg["removed"] is True and not path.exists()
        assert cfg["gaudi"]["rows"] == list(ROWS) and cfg["gaudi"]["integration_time_us"] == 10_000
        assert cfg["gaudi"]["settings_stored"] is False and h2.source.band.rows == ROWS
        assert (await h2.call("reset-settings"))["removed"] is False
    finally:
        await h2.close()


async def test_two_point_calibration_is_saved_versioned_and_reloaded(tmp_path):
    h = await Harness(tmp_path).start()
    try:
        before = await h.call("get-configuration")
        assert before["wavelength"]["calibrated"] is False
        assert before["wavelength"]["version"] == gs.UNCALIBRATED_VERSION
        result = await h.call(
            "calibrate", kind="wavelength", points=[[BLUE, 450], [SECOND, 900]], source="torch"
        )
        wl = result["wavelength"]
        version = result["version"]
        assert version.startswith("gaudi-2pt-") and wl["calibrated"] and wl["degree"] == 1
        assert wl["warnings"] == [gs.TWO_POINT_WARNING]
        assert wl["rms_residual_nm"] is None and wl["points"] == [[BLUE, 450.0], [SECOND, 900.0]]
        assert Path(result["path"]).is_file() and version in result["path"]
        assert result["wavelength_calibration"] == version

        capture = await h.call("measure")
        loaded = NpzStore(h.service.spectra_dir).read_measurement(capture["files"][0])
        assert loaded.metadata["wavelength_calibration"]["version"] == version
        assert h.data("spectrum")[-1]["values"]["wavelength_cal_version"] == version
        csv = (await h.call("export-csv", measurement_id=capture["measurement_id"]))["csv"]
        body = [x for x in csv.splitlines() if not x.startswith("#")]
        assert body[1 + BLUE - EXTENT[0]].split(",")[:2] == [str(BLUE), "450"]

        await h.call("set-configuration", gaudi_orientation="blue_right")
        warnings = (await h.call("get-configuration"))["wavelength"]["warnings"]
        assert any("calibrate again" in w for w in warnings)
        assert "too short" in await h.error("calibrate", kind="wavelength", points=[[1, 2]])
        assert "duplicate" in await h.error(
            "calibrate", kind="wavelength", points=[[5, 450], [5, 900]]
        )
        h.assert_clean()
    finally:
        await h.close()

    h2 = await Harness(tmp_path).start()  # a restart loads the newest calibration
    try:
        info = (await h2.call("get-configuration"))["wavelength"]
        assert info["version"] == version and info["calibrated"]
        # an N-point calibration replaces it and has a residual
        points = [[40, 400], [BLUE, 450], [150, 675], [200, 800], [SECOND, 925]]
        await asyncio.sleep(1.1)
        better = await h2.call("calibrate", kind="wavelength", points=points)
        assert better["version"].startswith("gaudi-5pt-") and better["version"] != version
        assert better["wavelength"]["rms_residual_nm"] is not None
        assert gs.TWO_POINT_WARNING not in better["wavelength"]["warnings"]
        assert len(list((tmp_path / "config" / "calibration").glob("*.json"))) == 2
        # an existing calibration file can still be loaded by path
        old = await h2.call("calibrate", kind="wavelength", path=result["path"])
        assert old["wavelength"]["version"] == version
    finally:
        await h2.close()


async def test_unplugged_camera_is_reported_and_recovers(h):
    await h.call("start-live", timeout_s=20)
    await wait_until(lambda: len(h.data("live")) >= 1)
    h.backend.unplugged = True
    status = lambda: (h.client.payloads("status/spectrometer") or [{}])[-1]  # noqa: E731
    await wait_until(lambda: status().get("status") == "error")
    assert status()["detail"].startswith("camera: ")
    assert "spectrometer: " in await h.error("measure")  # a clear error, not a hang
    h.backend.unplugged = False
    n = len(h.data("live"))
    await wait_until(lambda: len(h.data("live")) > n + 1, timeout=10.0)
    assert h.client.payloads("status/spectrometer")[-1]["detail"] == "camera connected"
    stats = h.source.stats()
    assert stats.reconnects >= 1 and stats.link is LinkState.CONNECTED
    result = await h.call("measure")  # works again, no service restart
    assert Path(result["files"][0]).is_file()
    h.assert_clean()


async def test_replay_recording_runs_the_whole_service(tmp_path):
    h = await Harness(tmp_path, backend=ReplayBackend(FIXTURE, fps=200)).start()
    try:
        await h.call("start-live", frames=True, timeout_s=5)
        await wait_until(lambda: len(h.data("frame")) >= 1 and len(h.data("live")) >= 1)
        counts = h.data("live")[-1]["values"]["counts"]
        assert abs(int(np.argmax(counts)) - BLUE) <= 1
        assert (await h.call("auto-band"))["rows"][0] in range(ROWS[0] - 3, ROWS[0] + 4)
        result = await h.call("measure", label="replay")
        assert Path(result["files"][0]).is_file()
        h.assert_clean()
    finally:
        await h.close()
