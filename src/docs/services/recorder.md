# controller.recorder

The **single writer** to the PlanktoSense SQLite database (`/data/planktosense.db`, WAL mode, so other processes can read at the same time). It subscribes to `data/#` and `status/#`. **This is a stub:** it opens the database and applies the draft [`schema.sql`](../../controller/recorder/schema.sql), but it only counts messages; the INSERTs are TODO.

No other service may write to the database. Services publish on MQTT, and the recorder persists.

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `data/#` | data envelopes go to `measurement` (including `data/spectrometer/spectrum`, `…/chlorophyll`, `…/stats`); `data/spectrometer/chunk` goes to `spectrum_chunk`. Dedicated spectrometer tables are proposed in [spectrometer.md](./spectrometer.md#recorder-proposed-schema-change-not-applied) |
| in | `status/#` | upstream and new statuses go to `status_event` (its own status is ignored) |
| in | `sensor/recorder` | `start` / `stop` (resume / pause recording), `get-configuration` (path + counters), `status` |
| out | `status/recorder` (retained) | `running` while recording, `idle` when paused |
| out | `health/recorder` (retained, Last Will) | `online` / `offline` |

## Store ("HAL")

The recorder has no hardware, so its "HAL" is the storage backend in [`hal.py`](../../controller/recorder/hal.py):
- `RecorderStore` with `add_measurement`, `add_status`, `add_spectrum_chunk`, `describe`.
- `RECORDER_STORE=sqlite` (default) → `SqliteStore`. The path is `RECORDER_DB` (default `$PLANKTOSENSE_DATA_PATH/planktosense.db`).
- `RECORDER_STORE=memory` → `MemoryStore`, for tests.

## TODO(recorder)

- [ ] Write the INSERTs in `SqliteStore`. Batch them in one transaction every N rows or every 1 s.
- [ ] Review `schema.sql` with the data team. Decide JSON columns or a long table. Add migrations (`PRAGMA user_version`).
- [ ] Add deployment / sample metadata tables.
- [ ] Decide the export path (CSV / EcoTaxa / upload) and the retention policy.
- [ ] QoS: data is QoS 0. If losing samples during a reconnect matters, use a persistent session (clean_start = false) for the recorder.
