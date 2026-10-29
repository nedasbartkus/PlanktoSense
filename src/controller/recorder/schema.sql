-- SPDX-License-Identifier: GPL-3.0-or-later
-- DRAFT schema for /data/planktosense.db. The recorder is the ONLY writer (WAL mode, so
-- other processes can read concurrently). TODO(recorder): review with the data team; add
-- migrations (PRAGMA user_version) before the first real deployment.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- Every data/<name> envelope {"t", "values", "unit", "seq"}.
CREATE TABLE IF NOT EXISTS measurement (
    id          INTEGER PRIMARY KEY,
    service     TEXT    NOT NULL,              -- "oxygen", "ph", ...
    topic       TEXT    NOT NULL,              -- full topic, e.g. data/oxygen
    t           TEXT    NOT NULL,              -- ISO 8601 UTC from the payload
    seq         INTEGER,
    values_json TEXT    NOT NULL,              -- {"o2": 97.4, "temperature": 15.2}
    unit_json   TEXT    NOT NULL,              -- {"o2": "%air_sat", ...}
    received_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS measurement_service_t ON measurement (service, t);
-- TODO(recorder): long/narrow table (one row per quantity) or JSON columns? JSON is simplest now.

-- Every status/<name> message (upstream free-text statuses and the new enum).
CREATE TABLE IF NOT EXISTS status_event (
    id           INTEGER PRIMARY KEY,
    service      TEXT NOT NULL,
    topic        TEXT NOT NULL,
    status       TEXT,                         -- payload["status"] when present
    payload_json TEXT NOT NULL,
    received_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS status_event_service ON status_event (service, received_at);

-- data/spectrometer/chunk: index of raw spectra files on disk (/data/spectra/).
CREATE TABLE IF NOT EXISTS spectrum_chunk (
    id          INTEGER PRIMARY KEY,
    path        TEXT    NOT NULL UNIQUE,
    t_start     TEXT    NOT NULL,
    t_end       TEXT    NOT NULL,
    n_spectra   INTEGER NOT NULL,
    received_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX IF NOT EXISTS spectrum_chunk_t ON spectrum_chunk (t_start);

-- TODO(recorder): deployment / sample metadata (cruise, station, operator) linking rows above.
