# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import os

from planktosense_common.testing import attach_fake_client, contract_violations

from spectrometer.hal import MockSpectrometer
from spectrometer.main import PREVIEW_POINTS, SpectrometerService, downsample


async def test_chunk_written_and_announced(tmp_path, monkeypatch):
    monkeypatch.setenv("SPECTRA_DIR", str(tmp_path))
    service = SpectrometerService(MockSpectrometer(keep=2))
    client = attach_fake_client(service)
    for _ in range(3):
        await service.acquire_once()

    chunks = client.payloads("data/spectrometer/chunk")
    assert len(chunks) == 3
    assert os.path.getsize(chunks[-1]["path"]) == 64 * 2048 * 2
    assert len(list(tmp_path.glob("*.bin"))) == 2  # mock prunes old chunks

    [preview] = client.payloads("data/spectrometer/preview")  # rate-limited
    assert len(preview["values"]["counts"]) == PREVIEW_POINTS
    assert not contract_violations(service, client)


def test_no_bulk_data_on_mqtt(tmp_path, monkeypatch):
    """Guard for the bulk-data rule: MQTT payloads stay small."""
    import asyncio
    import json

    monkeypatch.setenv("SPECTRA_DIR", str(tmp_path))
    service = SpectrometerService(MockSpectrometer())
    client = attach_fake_client(service)
    asyncio.run(service.acquire_once())
    for m in client.messages:
        assert len(json.dumps(m.payload)) < 16_000, m.topic


def test_downsample():
    assert downsample([1.0, 3.0, 5.0, 7.0], 2) == [2.0, 6.0]
    assert downsample([1.0], 4) == [1.0]
