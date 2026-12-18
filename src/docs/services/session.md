# controller.session

One **Record** button for the camera and the spectrometer, a **Snapshot** of both, and the
downloads. Each recording or snapshot is a **session**: one folder on the Rock, one row on the
Data page, one zip.

The environmental sensors aren't recorded yet. The zip already has per-group checkboxes, so
they can be added as another group later.

```
Preview page ──HTTP /sessions/──▶ session ──HTTP /frame.jpg, /save-frame──▶ camviewer ──▶ Pi camera
Data page    ──HTTP /sessions/──▶   │
                                    └──MQTT sensor/spectrometer record-start / record-stop──▶ spectrometer
                                                     (writes spectrometer.csv itself)
```

Code: [`controller/session/`](../../controller/session). [`main.py`](../../controller/session/main.py) holds the service and HTTP API, [`manager.py`](../../controller/session/manager.py) the recording and snapshot logic, and [`store.py`](../../controller/session/store.py) the folders, index, zip and delete.

## What gets saved

`/data/sessions/<id>/` (on the Rock: `/mnt/ssd/planktosense/sessions/`, the NVMe SSD). `<id>` is `rec-YYYYmmdd-HHMMSS` or `snap-YYYYmmdd-HHMMSS` (UTC).

| File | Recording | Snapshot |
|---|---|---|
| `session.json` | start/stop time, note, camera status at start, frame and spectra counters, errors, stop reason | same, plus snapshot size |
| `images/` | `frame_000001.jpg`, … every camera frame, as the camera sent it (no re-encoding) | the full-resolution JPEG + DNG |
| `frames.csv` | per frame: `file, time_utc, t_unix, t_rel_s, camviewer_seq, skipped_before, bytes` | – |
| `spectrometer.csv` | one row per **0.1 s** (10/s) | one row of `n_average` frames |
| `spectrometer.json` | settings, wavelength calibration, dark id, LED, pixel range | same |
| `index.csv` | each frame with the nearest spectrum row (`spectrum_row`, `dt_ms`) | – |

### spectrometer.csv

```
time_utc, t_unix, t_rel_s, n_frames, integration_time_us, light_channel, settings_id,
saturated_frames, gaps, px0316_405.12nm, px0317_405.98nm, …
```

- Values are the **raw mean counts** of the frames in the 0.1 s bin. They aren't dark-subtracted and aren't per ms, so they can be reprocessed later with the dark and calibration named in `spectrometer.json`.
- The column names carry the wavelength once a calibration is loaded. Without one they're just `px0316`.
- With the Gaudi kit, only the band extent is written. With the Red Pitaya, all 2048 pixels are.
- A settings change (exposure, band) closes the row early, so a row never mixes settings.

**Why CSV.** It opens anywhere: Excel, pandas, MATLAB. At 10 rows/s it's about 430 MB/h for 2048 pixels, and less with the Gaudi extent. If sessions grow to many hours, Parquet would be about 5× smaller. That isn't needed yet.

### Camera size

A recording saves every camera frame at the **current stream size and rate** (Preview page → Sensor & stream). At 10 fps:

| Stream | ≈ per frame (quality 90) | ≈ per hour |
|---|---|---|
| 4056×3040 (max 11.7 fps) | 3–8 MB | 100–250 GB |
| 2028×1520 | ~1 MB | ~36 GB |
| 1332×990 | ~0.4 MB | ~15 GB |

The Preview page shows the estimate (current frame size × camera fps) next to the Record button. A recording **stops by itself** when less than `SESSION_MIN_FREE_GB` (default 2 GB) is left on the data volume. A new one can't start below that.

### Timing

- All times are Unix seconds on the Rock clock.
- **Frame time** = when the camviewer got the frame from the Pi (arrival minus `X-Frame-Age-Ms`). The Pi's capture-to-send latency (about 0.1 s) isn't subtracted. It's stored in `session.json` as `camera.status_at_start.latency_ms`.
- **Spectrum time** = the mean receive time of the frames in its bin.
- `index.csv` pairs them by nearest time. `dt_ms` is at most half a bin (50 ms) while both run.
- Frames the camera produced but the session didn't fetch in time show up as `skipped_before` in `frames.csv`.

### LED

The spectroscopy LED isn't switched for recordings yet. `RECORD_LIGHT_CHANNEL = 0` in [`spectrometer/main.py`](../../controller/spectrometer/main.py) is the placeholder. The Gaudi kit has no LED control anyway.

## Failure handling

- **No spectrometer reply** (service down, camera unplugged): the session records the camera alone. `session.json` and the Preview page show the spectrometer error.
- **Camera offline:** the session keeps retrying every second and saves frames once it's back. `last_error` is shown on the Preview page.
- **Snapshot:** it fails only if both parts fail, and then the empty folder is removed.
- **Service restart while recording:** the folder is kept and listed as `incomplete`.
- While a session records, the spectrometer refuses `measure` (and the `start` schedule pauses). The live spectrum view keeps working.

## HTTP API

Behind the proxy at `http://<rock>/sessions/` (port 80; the frontend uses `makeUrl`, so pages on `:3000` reach it too).

| Method | Path | |
|---|---|---|
| GET | `/api/status` | running session (frames, fps, spectra rows, errors) + disk space |
| GET | `/api/sessions` | all sessions, newest first, + disk space and total session size |
| POST | `/api/sessions/start` | `{"note"?}` |
| POST | `/api/sessions/stop` | |
| POST | `/api/sessions/snapshot` | `{"note"?}` |
| GET | `/api/sessions/<id>/download?include=camera,spectrometer` | streamed zip; `session.json` and `index.csv` are always in it |
| DELETE | `/api/sessions/<id>` | removes it from the Rock (not while it records) |

Snapshots taken before sessions existed (`/data/planktocam/`) are listed as one entry, `planktocam` ("Older snapshots"). They can be downloaded and deleted like a session.

## MQTT

- `sensor/session` takes `start`, `stop`, `snapshot` and `status` (for Node-RED and scripts).
- The service publishes `status/session` (`running` while recording) and `health/session`.
- It asks the spectrometer with MQTT v5 request/response on `sensor/spectrometer` and reads replies on `session/reply/<instance>/<id>`.

## Settings

| Variable | Default | |
|---|---|---|
| `CAMVIEWER_URL` | `http://camviewer:8080` | where frames and snapshots come from |
| `SESSION_PORT` | `8090` | HTTP port (the proxy forwards `/sessions/` here) |
| `SESSIONS_DIR` | `/data/sessions` | |
| `SESSION_MIN_FREE_GB` | `2` | stop / refuse recording below this much free space |
