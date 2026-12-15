# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""SpectrometerService end to end: commands via dispatch, payloads against the contract."""

import asyncio
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from planktosense_analysis.chlorophyll import ChlorophyllCalibration
from planktosense_common.testing import FakeClient, attach_fake_client, contract_violations
from spectrometer.config import ScheduleConfig, SpectrometerConfig, StorageConfig
from spectrometer.fake_redpitaya import FakeRedPitayaServer
from spectrometer.hal import SourceError
from spectrometer.main import PREVIEW_POINTS, SpectrometerService, downsample
from spectrometer.measurement import AcquisitionOptions
from spectrometer.simulator import SimulatorConfig, SpectrumSimulator, scenario_config
from spectrometer.sources.gaudi import GaudiLabsFrameSource
from spectrometer.sources.redpitaya import RedPitayaFrameSource
from spectrometer.sources.simulated import SimulatedFrameSource
from spectrometer.storage import RetentionPolicy

TOPIC = "sensor/spectrometer"


def make_config(tmp_path: Path, **kw: Any) -> SpectrometerConfig:
    stores = kw.pop("stores", ("npz",))
    schedule = kw.pop("schedule", ScheduleConfig(measure_interval_s=0.0))
    return SpectrometerConfig(
        integration_time_us=kw.pop("integration_time_us", 2000),
        acquisition=AcquisitionOptions(n_average=kw.pop("n_average", 30)),
        storage=StorageConfig(
            stores=stores,
            spectra_dir=str(tmp_path / "spectra"),
            raw_chunk_frames=16,
            retention=RetentionPolicy(max_bytes=None, max_age_s=None, min_free_bytes=None),
        ),
        schedule=schedule,
        **kw,
    )


async def make_service(
    tmp_path: Path, scenario: str = "normal", source: Any = None, **kw: Any
) -> tuple[SpectrometerService, FakeClient]:
    if source is None:
        sim = SpectrumSimulator(scenario_config(scenario, seed=7))
        source = SimulatedFrameSource(sim, realtime=False, scenario=scenario)
    service = SpectrometerService(source, make_config(tmp_path, **kw))
    client = attach_fake_client(service)
    await service.on_startup()
    return service, client


def assert_clean(service: SpectrometerService, client: FakeClient) -> None:
    assert not contract_violations(service, client)
    for m in client.messages:  # bulk-data rule: MQTT payloads stay small
        assert len(json.dumps(m.payload)) < 16_000, m.topic


async def dispatch(service: SpectrometerService, payload: dict[str, Any]) -> Any:
    reply = await service.dispatch(TOPIC, payload)
    assert "result" in reply, reply
    return reply["result"]


async def test_measure_publishes_spectra_result_and_preview(tmp_path):
    service, client = await make_service(tmp_path)
    result = await dispatch(service, {"action": "measure"})
    mid = result["measurement_id"]
    [fluo] = result["results"]
    assert fluo["method"] == "fluorescence" and fluo["unit"] == "RFU" and fluo["ok"]
    assert fluo["flags"] == ["UNCALIBRATED"]
    assert Path(result["files"][0]).is_file() and mid in result["files"][0]

    spectra = client.payloads("data/spectrometer/spectrum")
    assert [s["values"]["phase"] for s in spectra] == [
        "dark",
        "sample",
        "sample_620",
        "sample_645",
        "sample_660",
    ]
    assert all(s["values"]["measurement_id"] == mid for s in spectra)
    assert [s["values"]["light_channel"] for s in spectra] == [0, 1, 2, 3, 4]
    [chl] = client.payloads("data/spectrometer/chlorophyll")
    assert chl["values"]["measurement_id"] == mid and chl["unit"]["chlorophyll"] == "RFU"
    assert chl["values"]["chlorophyll"] > 0 and chl["values"]["calibration_version"] == ""
    [preview] = client.payloads("data/spectrometer/preview")
    assert len(preview["values"]["counts"]) == PREVIEW_POINTS
    assert preview["unit"]["counts"] == "counts/ms"
    assert client.payloads("status/spectrometer")[-1]["detail"].startswith(f"last {mid}")
    assert_clean(service, client)


async def test_start_runs_measurements_until_stop(tmp_path):
    service, client = await make_service(tmp_path)
    await dispatch(service, {"action": "start"})
    deadline = time.monotonic() + 20
    while len(client.payloads("data/spectrometer/chlorophyll")) < 2:
        assert time.monotonic() < deadline, "no measurements"
        await asyncio.sleep(0.05)
    await dispatch(service, {"action": "stop"})
    assert client.payloads("status/spectrometer")[-1]["status"] == "idle"
    assert isinstance(service.hal, SimulatedFrameSource) and not service.hal.streaming  # LEDs off
    stats = client.payloads("data/spectrometer/stats")
    assert stats and stats[-1]["values"]["link"] == "local"
    assert_clean(service, client)


async def test_absorbance_needs_reference(tmp_path):
    service, client = await make_service(tmp_path, method="absorbance")
    result = await dispatch(service, {"action": "measure"})
    [r] = result["results"]
    assert not r["ok"] and r["value"] is None
    assert "NO_REFERENCE" in r["flags"] and "PLACEHOLDER_COEFFICIENTS" in r["flags"]
    [chl] = client.payloads("data/spectrometer/chlorophyll")
    assert "chlorophyll" not in chl["values"] and chl["values"]["placeholder_coefficients"]

    ref = await dispatch(service, {"action": "capture-reference"})
    assert ref["kind"] == "reference" and ref["results"] == []
    assert "/references/reference_" in ref["files"][0]
    [r] = (await dispatch(service, {"action": "measure"}))["results"]
    assert "NO_REFERENCE" not in r["flags"] and r["value"] is not None
    assert_clean(service, client)


async def test_both_methods(tmp_path):
    service, client = await make_service(tmp_path, method="both")
    await dispatch(service, {"action": "capture-reference"})
    result = await dispatch(service, {"action": "measure"})
    assert [r["method"] for r in result["results"]] == ["fluorescence", "absorbance"]
    assert len(client.payloads("data/spectrometer/chlorophyll")) == 2
    assert_clean(service, client)


async def test_calibrate_gives_ug_per_l(tmp_path):
    service, client = await make_service(tmp_path)
    cal = ChlorophyllCalibration("fluo-test", "fluorescence", "RFU", 0.002, 0.0, (0.0, 1e6))
    cal.save(tmp_path / "cal.json")
    reply = await dispatch(
        service, {"action": "calibrate", "kind": "chlorophyll", "path": str(tmp_path / "cal.json")}
    )
    assert reply["version"] == "fluo-test"
    [r] = (await dispatch(service, {"action": "measure"}))["results"]
    assert r["unit"] == "ug/L" and "UNCALIBRATED" not in r["flags"]
    chl = client.payloads("data/spectrometer/chlorophyll")[-1]
    assert chl["values"]["calibration_version"] == "fluo-test"
    assert chl["values"]["chlorophyll"] == pytest.approx(0.002 * chl["values"]["relative_value"])

    bad = await service.dispatch(
        TOPIC, {"action": "calibrate", "kind": "chlorophyll", "path": "/nope.json"}
    )
    assert "cannot read" in bad["error"]["message"]
    invalid = await service.dispatch(TOPIC, {"action": "calibrate"})
    assert "invalid payload" in invalid["error"]["message"]
    assert_clean(service, client)


async def test_configuration(tmp_path):
    service, client = await make_service(tmp_path)
    config = await dispatch(service, {"action": "get-configuration"})
    assert config["n_average"] == 30 and config["source"]["source"] == "simulator"
    assert config["device"]["n_pixels"] == 2048 and config["reference"] is None
    updated = await dispatch(
        service,
        {"action": "set-configuration", "n_average": 12, "integration_time_us": 3000,
         "method": "both", "sample_interval": 0.2},
    )  # fmt: skip
    assert updated["n_average"] == 12 and updated["sample_interval"] == 0.2
    assert updated["sequence"] == "both"
    bad = await service.dispatch(TOPIC, {"action": "set-configuration", "sequence": "nope"})
    assert "unknown sequence" in bad["error"]["message"]
    unknown = await service.dispatch(TOPIC, {"action": "set-configuration", "colour": 1})
    assert "invalid payload" in unknown["error"]["message"]
    result = await dispatch(service, {"action": "measure"})
    assert len(result["results"]) == 2


async def test_missing_dark_and_capture_dark(tmp_path):
    service, client = await make_service(tmp_path, scenario="missing_dark")
    [r] = (await dispatch(service, {"action": "measure"}))["results"]
    assert "NO_DARK" in r["flags"] and not r["ok"]
    await dispatch(service, {"action": "capture-dark"})
    [r] = (await dispatch(service, {"action": "measure"}))["results"]
    assert "NO_DARK" not in r["flags"] and r["ok"]  # the captured dark is the fallback
    assert_clean(service, client)


async def test_saturated_scenario(tmp_path):
    service, client = await make_service(tmp_path, scenario="saturated")
    [r] = (await dispatch(service, {"action": "measure"}))["results"]
    assert "SATURATED" in r["flags"] and not r["ok"]
    assert client.payloads("data/spectrometer/spectrum")[1]["values"]["saturated_frames"] == 30


async def test_stale_reference_and_reload(tmp_path):
    service, _ = await make_service(tmp_path, method="absorbance")
    await dispatch(service, {"action": "capture-reference"})
    assert service.reference is not None
    service.reference.time -= 48 * 3600
    [r] = (await dispatch(service, {"action": "measure"}))["results"]
    assert "STALE_REFERENCE" in r["flags"]
    # A restarted service picks up the stored reference.
    again, _ = await make_service(tmp_path, method="absorbance")
    assert again.reference is not None
    assert again.reference.measurement_id == service.reference.measurement_id


async def test_raw_chunks_are_announced(tmp_path):
    service, client = await make_service(tmp_path, stores=("npz", "raw"))
    await dispatch(service, {"action": "measure"})
    for store in service.stores:
        if hasattr(store, "wait_idle"):
            store.wait_idle()
    await service.periodic(force=True)
    chunks = client.payloads("data/spectrometer/chunk")
    assert sum(c["n_spectra"] for c in chunks) == 150  # 5 phases x 30 frames
    assert all(os.path.getsize(c["path"]) == c["n_spectra"] * 4096 for c in chunks)
    stats = client.payloads("data/spectrometer/stats")[-1]["values"]
    assert stats["measurements"] == 1 and stats["storage_used_bytes"] > 0
    assert_clean(service, client)
    await service.on_shutdown()


async def test_storage_warning_goes_to_status(tmp_path):
    service, client = await make_service(tmp_path)
    result = await dispatch(service, {"action": "measure"})
    used = os.path.getsize(result["files"][0])
    # Just above the current use: over the 90 % warning threshold, nothing gets deleted.
    service.retention.policy = RetentionPolicy(
        max_bytes=int(used / 0.95), max_age_s=None, min_free_bytes=None
    )
    await service.periodic(force=True)
    assert Path(result["files"][0]).exists()
    status = client.payloads("status/spectrometer")[-1]
    assert "storage" in status["detail"]
    assert client.payloads("data/spectrometer/stats")[-1]["values"]["storage_warning"]
    assert_clean(service, client)


class BrokenLink(SimulatedFrameSource):
    def apply_settings(self, settings: Any, timeout: float = 5.0) -> int:
        raise SourceError("Red Pitaya not connected")


async def test_link_errors_are_reported_and_retried(tmp_path):
    service, client = await make_service(tmp_path, source=BrokenLink())
    await service.acquire_once()  # must not raise
    status = client.payloads("status/spectrometer")[-1]
    assert status["status"] == "error" and "not connected" in status["detail"]
    reply = await service.dispatch(TOPIC, {"action": "measure"})
    assert "not connected" in reply["error"]["message"]
    assert_clean(service, client)


async def test_stub_source_reports_not_implemented(tmp_path):
    service, client = await make_service(tmp_path, source=GaudiLabsFrameSource())
    await dispatch(service, {"action": "start"})
    deadline = time.monotonic() + 5
    while client.payloads("status/spectrometer")[-1]["status"] != "error":
        assert time.monotonic() < deadline
        await asyncio.sleep(0.02)
    assert "not implemented" in client.payloads("status/spectrometer")[-1]["detail"]


async def test_live_preview_between_measurements(tmp_path):
    service, client = await make_service(
        tmp_path, schedule=ScheduleConfig(measure_interval_s=3600, idle_mode="live")
    )
    service.config = replace(
        service.config, publish=replace(service.config.publish, preview_interval_s=0)
    )
    await service.acquire_once()  # measurement
    await service.acquire_once()  # live step
    previews = client.payloads("data/spectrometer/preview")
    assert previews[-1]["values"]["phase"] == "live" and previews[-1]["unit"]["counts"] == "counts"
    await dispatch(service, {"action": "stop"})
    assert isinstance(service.hal, SimulatedFrameSource) and not service.hal.streaming
    assert_clean(service, client)


async def test_full_pipeline_against_fake_red_pitaya(tmp_path):
    server = FakeRedPitayaServer(simulator=SpectrumSimulator(SimulatorConfig(seed=8))).start()
    source = RedPitayaFrameSource("127.0.0.1", server.port, backoff_min=0.05)
    source.open()
    try:
        assert source.wait_connected(5)
        service, client = await make_service(tmp_path, source=source)
        result = await dispatch(service, {"action": "measure"})
        [r] = result["results"]
        assert r["ok"] and r["value"] > 0
        await service.periodic(force=True)
        stats = client.payloads("data/spectrometer/stats")[-1]["values"]
        assert stats["source"] == "redpitaya" and stats["link"] == "connected"
        assert stats["frames_received"] >= 60
        assert_clean(service, client)
    finally:
        source.close()
        server.stop()


async def test_stemlab_light_command_waits_for_matching_mqtt_ack(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECTROMETER_LIGHT_CONTROL", "1")
    monkeypatch.setenv("STEMLAB_FPGA_DEVICE_ID", "stemlab-1")
    service, _ = await make_service(tmp_path)
    sent = []

    class Publisher:
        async def publish(self, topic, payload, qos, retain):
            sent.append((topic, json.loads(payload), qos, retain))

    service.client = Publisher()
    request = asyncio.create_task(service._set_stemlab_light(3))
    await asyncio.sleep(0)

    topic, command, qos, retain = sent[0]
    assert topic == "actuator/stemlab-fpga/stemlab-1/light"
    assert command["light_channel"] == 3 and qos == 1 and not retain
    await service.handle_message(
        "status/stemlab-fpga/stemlab-1/light",
        {"request_id": command["request_id"], "ok": True, "light_channel": 3},
    )
    await request


async def test_stemlab_light_rejection_fails_the_phase(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECTROMETER_LIGHT_CONTROL", "1")
    monkeypatch.setenv("STEMLAB_FPGA_DEVICE_ID", "stemlab-1")
    service, _ = await make_service(tmp_path)

    class Publisher:
        async def publish(self, topic, payload, qos, retain):
            self.command = json.loads(payload)

    service.client = Publisher()
    request = asyncio.create_task(service._set_stemlab_light(4))
    await asyncio.sleep(0)
    await service.handle_message(
        "status/stemlab-fpga/stemlab-1/light",
        {
            "request_id": service.client.command["request_id"],
            "ok": False,
            "light_channel": 4,
            "error": "current not configured",
        },
    )
    with pytest.raises(SourceError, match="current not configured"):
        await request


def test_downsample():
    assert downsample([1.0, 3.0, 5.0, 7.0], 2) == [2.0, 6.0]
    assert downsample([1.0], 4) == [1.0]
    assert len(downsample(list(range(2048)), 256)) == 256
