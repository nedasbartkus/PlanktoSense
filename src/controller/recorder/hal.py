# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Recorder storage backend ("HAL" of a service without hardware).

RECORDER_STORE=sqlite (default) -> SqliteStore: opens /data/planktosense.db in WAL mode and
applies schema.sql. Inserts are TODO; it only counts what it would write.
RECORDER_STORE=memory -> MemoryStore: keeps rows in lists (tests, quick experiments).
"""

import os
import sqlite3
from abc import ABC, abstractmethod
from collections import Counter
from pathlib import Path
from typing import Any

from loguru import logger

SCHEMA = Path(__file__).with_name("schema.sql")


class RecorderStore(ABC):
    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()

    def open(self) -> None: ...

    def close(self) -> None: ...

    @abstractmethod
    def add_measurement(self, service: str, topic: str, payload: dict[str, Any]) -> None: ...

    @abstractmethod
    def add_status(self, service: str, topic: str, payload: Any) -> None: ...

    @abstractmethod
    def add_spectrum_chunk(self, payload: dict[str, Any]) -> None: ...

    def describe(self) -> dict[str, Any]:
        return {"store": type(self).__name__, "counts": dict(self.counts)}


class MemoryStore(RecorderStore):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[tuple[str, str, Any]] = []

    def add_measurement(self, service: str, topic: str, payload: dict[str, Any]) -> None:
        self.counts["measurement"] += 1
        self.rows.append(("measurement", topic, payload))

    def add_status(self, service: str, topic: str, payload: Any) -> None:
        self.counts["status_event"] += 1
        self.rows.append(("status_event", topic, payload))

    def add_spectrum_chunk(self, payload: dict[str, Any]) -> None:
        self.counts["spectrum_chunk"] += 1
        self.rows.append(("spectrum_chunk", "data/spectrometer/chunk", payload))


class SqliteStore(RecorderStore):
    """Single writer to SQLite (WAL). Called from a worker thread, one call at a time."""

    def __init__(self, path: str | None = None) -> None:
        super().__init__()
        data_path = os.environ.get("PLANKTOSENSE_DATA_PATH", "/data")
        self.path = path or os.environ.get(
            "RECORDER_DB", os.path.join(data_path, "planktosense.db")
        )
        self.db: sqlite3.Connection | None = None

    def open(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript(SCHEMA.read_text())
        mode = self.db.execute("PRAGMA journal_mode").fetchone()[0]
        logger.info(f"recorder database {self.path} (journal_mode={mode})")

    def close(self) -> None:
        if self.db is not None:
            self.db.close()
            self.db = None

    def add_measurement(self, service: str, topic: str, payload: dict[str, Any]) -> None:
        # TODO(recorder): INSERT INTO measurement (service, topic, t, seq, values_json, unit_json)
        # TODO(recorder): batch inserts (e.g. commit every N rows / 1 s) instead of per message.
        self.counts["measurement"] += 1

    def add_status(self, service: str, topic: str, payload: Any) -> None:
        # TODO(recorder): INSERT INTO status_event (service, topic, status, payload_json)
        self.counts["status_event"] += 1

    def add_spectrum_chunk(self, payload: dict[str, Any]) -> None:
        # TODO(recorder): INSERT OR IGNORE INTO spectrum_chunk (path, t_start, t_end, n_spectra)
        self.counts["spectrum_chunk"] += 1

    def describe(self) -> dict[str, Any]:
        return {**super().describe(), "path": self.path}


def make_store() -> RecorderStore:
    kind = os.environ.get("RECORDER_STORE", "sqlite")
    if kind == "memory":
        return MemoryStore()
    if kind == "sqlite":
        return SqliteStore()
    raise ValueError(f"RECORDER_STORE must be 'sqlite' or 'memory', got {kind!r}")
