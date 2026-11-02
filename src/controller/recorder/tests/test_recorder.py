# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
import sqlite3

from planktosense_common.testing import attach_fake_client

from recorder.hal import MemoryStore, SqliteStore
from recorder.main import RecorderService


async def test_routes_messages():
    store = MemoryStore()
    service = RecorderService(store)
    attach_fake_client(service)
    await service.handle_message("data/oxygen", {"t": "x", "values": {}, "unit": {}, "seq": 0})
    await service.handle_message("status/pump", {"status": "Done"})
    await service.handle_message("data/spectrometer/chunk", {"path": "/data/spectra/a.bin"})
    await service.handle_message("status/recorder", {"status": "running"})  # own status ignored
    assert store.counts == {"measurement": 1, "status_event": 1, "spectrum_chunk": 1}

    await service.dispatch("sensor/recorder", {"action": "stop"})
    await service.handle_message("data/oxygen", {"t": "x", "values": {}, "unit": {}, "seq": 1})
    assert store.counts["measurement"] == 1


def test_sqlite_schema_and_wal(tmp_path):
    store = SqliteStore(str(tmp_path / "planktosense.db"))
    store.open()
    store.close()
    db = sqlite3.connect(tmp_path / "planktosense.db")
    assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"measurement", "status_event", "spectrum_chunk"} <= tables
