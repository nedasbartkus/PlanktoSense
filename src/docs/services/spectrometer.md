# controller.spectrometer

Measures chlorophyll-a with a **Hamamatsu S11639-01** CMOS linear image sensor (2048 px,
200–1000 nm, up to 4672 lines/s). A **Red Pitaya STEMlab 125-14** reads it out: its FPGA does
pixel-synced capture and combines the ~12 ADC samples of each pixel, and a small program on its
ARM core streams frames to the Rock 5B over TCP. Everything after that runs on the Rock, in this
service:

```
Red Pitaya ──TCP (PSF0)──▶ acquisition client ─▶ measurement controller ─▶ frame averager
                                                  (phases, settings)       (N frames → 1)
   ─▶ processing ─▶ chlorophyll method ─▶ storage (npz / hdf5 / raw) + MQTT (results, status)
      (dark, nm, /ms)  (fluorescence / absorbance)

Rock ──MQTT request/ack──▶ STEMlab LP5814 ──I²C──▶ spectroscopy LEDs
```

The agreed data flow is [`diagrams/spectrometer-dataflow.d2`](../../../diagrams/spectrometer-dataflow.d2).
The binary protocol is specified in [spectrometer-protocol.md](spectrometer-protocol.md).
The old design (AD9266 + Arty S7 + FT232H USB) is obsolete.

**Status:** the Rock acquisition pipeline is tested against a simulator and fake Red Pitaya
server. LP5814 register writes and MQTT request/acknowledgements have hardware-free tests, but
have not been exercised on a STEMlab board. Real use still needs the Red Pitaya frame server,
verified I2C device mapping and LED currents, wavelength calibration and chlorophyll standards.
See [What's left for real hardware](#whats-left-for-real-hardware).

## The bulk-data rule

At the full line rate the sensor produces about **19 MB/s. Raw frames never go over MQTT.**

1. Frames are averaged in memory on the Rock.
2. Averaged spectra, processed spectra and results go to files under `SPECTRA_DIR` (default `/data/spectra`, the NVMe SSD on the Rock).
3. MQTT carries only metadata, results, stats and a small preview (at most 256 points). The broker rejects packets over 256 KiB; spectrometer payloads stay under 16 kB (tested). One exception: the Gaudi camera view on `data/spectrometer/frame` (a JPEG crop, base64) may reach 64 kB; it is only sent while a page asks for it.
4. Raw frames are stored only if you ask for them (`SPECTRUM_STORE=...,raw`, about 69 GB/h at full rate). Each raw chunk file is announced on `data/spectrometer/chunk`, which the recorder indexes.

## Architecture

| Stage | Module | What it does |
|---|---|---|
| Frame source (HAL) | [`hal.py`](../../controller/spectrometer/hal.py), [`sources/`](../../controller/spectrometer/sources) | `FrameSource`: `apply_settings()` → `settings_id`, `start_stream()`, `stop_stream()`, `read_frames()` → `FrameBatch` arrays, `stats()` |
| Protocol | [`protocol.py`](../../controller/spectrometer/protocol.py) | PSF0 v0 envelope, CRC, FRAME/COMMAND/REPLY/INFO/HEARTBEAT, resyncing `StreamDecoder`. Shared by the client and the fake server |
| Measurement controller | [`measurement.py`](../../controller/spectrometer/measurement.py) | switches and acknowledges the spectroscopy LED, applies acquisition settings, then keeps only frames with that `settings_id` |
| Averager | [`averager.py`](../../controller/spectrometer/averager.py) | groups frames by phase + settings (never mixes them), drops `SETTINGS_CHANGING` and settle frames, checks saturation on raw frames, averages N |
| Processing | [`analysis/…/processing.py`](../../analysis/planktosense_analysis/processing.py) | dark subtraction (matched by integration time), counts per ms, pixel → nm, blank subtraction |
| Chlorophyll | [`analysis/…/chlorophyll/`](../../analysis/planktosense_analysis/chlorophyll) | pluggable `ChlorophyllMethod`s + `ChlorophyllCalibration` |
| Storage | [`storage/`](../../controller/spectrometer/storage) | pluggable `SpectrumStore`s, atomic writes, retention |
| Service | [`main.py`](../../controller/spectrometer/main.py), [`config.py`](../../controller/spectrometer/config.py) | MQTT commands, schedule, publishing, config |

**Why the science lives in `src/analysis/`.** The processing and chlorophyll code is pure numpy,
with no MQTT or hardware. It's a separate uv package (`planktosense-analysis`, like
`planktosense-common`), so stored spectra can be re-processed on a laptop or in a notebook
without the service stack. The controller depends on it by path, and the Docker image copies it.

### Frame sources

| `SPECTROMETER_SOURCE` | Class | Default for | Notes |
|---|---|---|---|
| `simulator` | `SimulatedFrameSource` | `HAL=mock` | [`simulator.py`](../../controller/spectrometer/simulator.py): dark offset, fixed-pattern / read / shot noise, 14-bit clipping, S11639 line timing, 450 nm LED leak, water Raman (≈3400 cm⁻¹ shift), chlorophyll fluorescence at 685 nm ∝ concentration, LEDs attenuated by chlorophyll absorption. Scenarios: `normal`, `saturated`, `low_signal`, `drifting_led`, `missing_dark` |
| `redpitaya` | `RedPitayaFrameSource` | `HAL=real` | TCP client: a reader thread with reconnect + backoff, resync, CRC and length checks, counter-gap detection, a bounded queue (overflows are counted, the network is never blocked), heartbeats, dead-peer timeout. Settings are re-applied after a reconnect |
| `replay` | `ReplayFrameSource` | | replays raw chunks (`REPLAY_PATH`). `apply_settings` seeks to the next chunk recorded with those settings, so recorded measurements re-run through the same pipeline |
| `gaudi` | `GaudiLabsFrameSource` | `gaudi` (OpenCV) | Gaudi Labs fiber kit (USB camera behind a grating), the **fallback** spectrometer. See [Gaudi Labs fiber kit](#gaudi-labs-fiber-kit-fallback). With `GAUDI_REPLAY` it replays a `gaudi_tests record` file instead of the camera (no OpenCV needed) |

### Who drives what

- The **Rock** sends each `light_channel` over MQTT and waits for the STEMlab acknowledgement before applying acquisition settings.
- The **STEMlab LP5814** controls only the spectroscopy LEDs. Logical channels 0–4 mean off and OUT0–OUT3 respectively; the schematic maps OUT0→J13, OUT1→J12, OUT2→J11 and OUT3→J10. Each phase turns all outputs off before enabling its one channel.
- The **Rock** drives the camera LEDs (`light` service) and all pumps (`pump` service).
- There's no excitation-monitor photodiode, so the frame field `aux_monitor` stays 0 and intensity normalisation is off.

## Measurements

A measurement is a **sequence of phases** defined in config. Each phase has a `role`
(`dark`, `sample` or `reference`), a `light_channel`, and optionally its own
`integration_time_us` and `n_average`. The defaults:

| Sequence | Phases (light channel) | Used by |
|---|---|---|
| `fluorescence` | `dark` (0), `sample` (1), `sample_620` (2), `sample_645` (3), `sample_660` (4) | `method=fluorescence`; one spectrum saved per LED |
| `absorbance` | `dark` (0), `sample_620` (2), `sample_645` (3), `sample_660` (4) | `method=absorbance` |
| `reference` | `dark`, `blank` (1), `reference_620/645/660` (2/3/4) | `capture-reference` (clean water in the cell) |
| `dark` | `dark` | `capture-dark` |

- `method=both` runs the fluorescence and absorbance phases in one measurement and publishes two results.
- Fluorescence stores all four LED spectra with their phase, channel and timing metadata. The current fluorescence estimator uses the `sample` phase (channel 1); combining channels in the scientific estimate requires a separately validated analysis change.
- **References.** A clean-water reference is captured on demand with `capture-reference`. It's stored under `references/`, reloaded at startup, and used by every following measurement. A reference older than `reference_max_age_h` adds `STALE_REFERENCE`. TODO: automate this with the pumps once the fluidics have a filtered-water path.
- **Darks.** Every default sequence measures its own dark. A `capture-dark` dark is used only as a fallback, for sequences without one.

### Processing

1. Dark subtraction, using the dark of the same integration time. Without one: `NO_DARK`, and the values aren't dark-subtracted.
2. Divide by the integration time, giving **counts/ms**. That's why results don't depend on the integration time.
3. Pixel → nm. The calibration comes from `WAVELENGTH_CALIBRATION` (a file), else from the device INFO, else the simulator default (linear 200–1000 nm, version `sim-linear-200-1000-v1`).
4. Blank subtraction, by methods that need it.

### Chlorophyll methods

| `CHLOROPHYLL_METHOD` | Class | Result |
|---|---|---|
| `fluorescence` (default) | `FluorescenceBandIntegral` | integral over **670–700 nm** above a straight baseline fitted through the shoulders **640–655** and **715–730 nm**. Optional blank subtraction (`blank_phase = "blank"`). SNR from the shoulder residual. Unit **RFU** = baseline-corrected counts·nm per ms |
| `absorbance` | `AbsorbanceMultiWavelength` | `A = −log10((I_s − I_d)/(I_r − I_d))` at 620 / 645 / 660 nm (± 5 nm) against the clean-water reference. Optional turbidity channel (e.g. 750 nm). A linear combination ÷ path length, with error propagation. Unit **AU** |

> **The absorbance coefficients are placeholders.** The defaults have the shape of the Jeffrey &
> Humphrey (1975) trichromatic equation, `Chl a = 11.85 E664 − 1.54 E647 − 0.08 E630`. That
> equation is for 90 % acetone extracts in a narrow-band spectrophotometer, not for in vivo
> absorbance through ~20 nm wide LEDs. Results carry `placeholder_coefficients: true` and the
> `PLACEHOLDER_COEFFICIENTS` flag until real coefficients are configured.

All band edges, windows, coefficients, minimum SNRs and the set of fatal flags are configurable
(`[fluorescence]` / `[absorbance]` in the TOML).

**Quality flags.** `ok` is false when a fatal flag is present. The default fatal flags are
`SATURATED`, `NO_DARK`, `NO_REFERENCE` and `FRAMES_DROPPED`, plus any result with no value.

| Flag | Meaning |
|---|---|
| `SATURATED` | a raw frame reached `saturation_threshold` (checked before averaging) |
| `LOW_SNR` | SNR below `min_snr` |
| `NEGATIVE` | estimate < 0 |
| `NO_DARK` | no dark with a matching integration time |
| `NO_REFERENCE` | a reference / blank phase the method needs is missing |
| `STALE_REFERENCE` | the reference is older than `reference_max_age_h` |
| `UNCALIBRATED` | no chlorophyll calibration: the value is RFU / AU, not µg/L |
| `PEAK_SHIFTED` | a clear fluorescence peak (≥ 5× shoulder noise) outside 675–695 nm |
| `ABOVE_CALIBRATION_RANGE` / `BELOW_CALIBRATION_RANGE` | outside the span of the calibration standards |
| `FRAMES_DROPPED` | frames lost during the measurement (counter gaps, overflows, reconnect) |
| `PLACEHOLDER_COEFFICIENTS` | unvalidated absorbance coefficients |

### Calibration

Without a calibration, results are in relative units (RFU / AU) with `UNCALIBRATED`. A value is
reported in µg/L only when a chlorophyll calibration is loaded.

- **Chlorophyll** (linear least squares from a dilution series). Measure each standard, take `values.relative_value` from `data/spectrometer/chlorophyll`, then:
  ```sh
  # CSV columns: known_ug_per_l,measured
  uv run --project analysis python -m planktosense_analysis.cli.fit_chlorophyll_calibration \
      series.csv --method fluorescence --version fluo-2026-12-01 -o /data/config/chl_fluorescence.json
  ```
  Load it with `CHLOROPHYLL_CALIBRATION=/data/config/chl_fluorescence.json` (comma-separated, one file per method), or at runtime with `{"action": "calibrate", "kind": "chlorophyll", "path": "..."}`. The file records slope, intercept, blank, valid range, r², the points and a version. The version goes into every result.
- **Wavelength** (pixel → nm polynomial from lamp lines). The fit is rejected if it isn't strictly monotonic over the sensor:
  ```sh
  # CSV columns: pixel,nm
  uv run --project analysis python -m planktosense_analysis.cli.fit_wavelength_calibration \
      lines.csv --version s11639-2026-12-01 --degree 3 -o /data/config/wavelength_calibration.json
  ```

## Storage

`SPECTRUM_STORE` selects one or more stores, comma-separated (default `npz`). Every file, sidecar
and MQTT message of a measurement carries the same **measurement ID** (`20261126T120000Z-a1b2c3`).

| Store | Files | Notes |
|---|---|---|
| `npz` | `measurements/YYYY-MM-DD/<id>.npz` | averaged mean/std per phase, processed spectra, wavelength axes, and `metadata_json` (settings, flags, results, calibration). `np.load(path)` reads it, no pickle |
| `hdf5` | `measurements/YYYY-MM-DD/<id>.h5` | same content. Needs `h5py` (`uv sync --group hdf5`, or `UV_GROUPS=hdf5` for the image) |
| `raw` | `raw/YYYY-MM-DD/<id>_<phase>_<n>.bin` + `.json` | raw `uint16` LE `[n][2048]`, the frames used by measurements. The sidecar (`planktosense-raw-v1`) has settings, phase, per-frame counters, Red Pitaya timestamps, flags and the wavelength calibration version. Written by a background thread. **Off by default** |

References and darks always go to `references/<kind>_<id>.npz`.

- **Atomic writes.** Each file is written to a temp file in the same directory, fsynced, then renamed. Readers never see half-written files.
- **Retention** runs every `retention_interval_s`:
  1. delete anything older than `RETENTION_MAX_AGE_DAYS`;
  2. while over `RETENTION_MAX_GB`, or below `RETENTION_MIN_FREE_GB` of free disk, delete the oldest raw chunks, then the oldest measurements.

  The newest reference and dark are never deleted. At 90 % of the limit, `data/spectrometer/stats` sets `storage_warning` and `status/spectrometer` says so. If the limits can't be met, raw writing pauses.

## STEMlab LED control and Red Pitaya Ethernet ingress

The low-rate LED control path uses Mosquitto: the Rock publishes
`{"request_id":"…","light_channel":1}` to
`actuator/stemlab-fpga/<device_id>/light`; the STEMlab app changes the LP5814
and responds on `status/stemlab-fpga/<device_id>/light`. Commands and replies
are QoS 1 and not retained. The Rock waits for a matching successful reply
before acquisition settings are applied; a rejection or timeout fails that
phase. Set `SPECTROMETER_LIGHT_CONTROL=1` on the Rock and configure the same
`STEMLAB_FPGA_DEVICE_ID` on both hosts.

On the STEMlab, enable `led_control` in its ignored `config.yaml`, provide the
verified Linux I2C device for E1 pins 9/10, and set all four safe LED currents
in mA. The LP5814's current limit is not an LED setpoint; currents must come
from the installed LEDs' specifications and be checked against the wiring.
Without that explicit configuration, the driver remains disabled and outputs
stay off. The physical Linux I2C bus number has not been established here.

The high-rate spectra still travel from the Red Pitaya to the Rock over TCP,
not MQTT. The Rock writes raw spectra locally and publishes only metadata and
small previews to Mosquitto. The STEMlab MQTT frame publisher is not the PSF0
frame server used by the Rock spectrometer service; real frame acquisition
still requires that server and the FPGA interface.

The PSF0 protocol for frames is specified in
[spectrometer-protocol.md](spectrometer-protocol.md).

## Gaudi Labs fiber kit (fallback)

`SPECTROMETER_SOURCE=gaudi` runs the service on the Gaudi Labs kit: a USB camera behind a
grating. `main.py` then starts `GaudiSpectrometerService`
([`gaudi_service.py`](../../controller/spectrometer/gaudi_service.py)); the Red Pitaya path is
unchanged.

- **Source** ([`sources/gaudi.py`](../../controller/spectrometer/sources/gaudi.py)): one reader
  thread owns the camera (V4L2 through OpenCV, opened by its `/dev/v4l/by-id/` path, format and
  controls set and read back from `gaudi_camera_settings.json`). Each frame is flipped to
  `orientation`, the `rows` of `channel` are summed to one full-width line (1280 pixels), and
  raw pixels at the saturation level (235 for `Y`, 255 otherwise) inside rows × `extent` set
  the frame's `SATURATED` flag. The camera opens on the first stream request, is released a few
  seconds after the last one, and is reopened after an unplug (`link`: `idle`, `connecting`,
  `connected`, `disconnected`, with `last_error` in the stats).
- **Live view** (never stored): `start-live` streams `data/spectrometer/live` and, with
  `frames`, `data/spectrometer/frame`. Without a keep-alive it stops after `timeout_s`. A capture
  during the live view reads the same stream: the camera is never opened twice.
- **Captures**: only `capture-dark` and `measure` are stored, through the ordinary stores
  (NPZ under `spectra/`). A capture is one phase with `light_channel` 0, averaged over
  `n_average` frames. The record holds the averaged raw counts, counts/ms, the dark used
  (only a dark with the same exposure, rows, channel and orientation), saturation, the camera
  settings (`metadata.gaudi`), the calibration version, `source_kind`, the UTC timestamps and an
  optional `label`. The full-width line is stored; `extent` limits the plot, the CSV and the
  saturation check. No chlorophyll, RFU or µg/L value is computed; the 670–700 nm band is only
  shaded in the page.
- **Wavelength calibration**: `calibrate` with `points`. Two points give a straight line with
  no residual (warning: "2-point linear, no residual, ±10 nm at best"); three or more a
  polynomial up to degree 3, lowered until it is monotonic. Saved as
  `wavelength_gaudi-<n>pt-<UTC>.json` (never overwritten) and loaded again at start (the newest
  in `calibration_dir`, or `WAVELENGTH_CALIBRATION`). Without one the axis is pixels.
- **Settings**: `set-configuration` takes `gaudi_rows`, `gaudi_extent`, `gaudi_channel`,
  `gaudi_orientation`, `integration_time_us`, `n_average`, `live_filter` (EMA 0–0.9, live view
  only). `store-settings` persists them; `reset-settings` goes back to the defaults.
- **LED**: none. The kit's lamp is switched by hand; the service reports
  "manual / embedded control not connected" and `SPECTROMETER_LIGHT_CONTROL` must stay 0.
- **Not linear**: the camera response follows roughly exposure^0.67 (see
  [`tools/gaudi_tests`](../../tools/gaudi_tests/README.md#findings-on-our-kit)). Counts are
  stored as measured, without linearisation; compare captures at the same exposure.

The spectrometer page (`/spectrometer`) has the camera view with a draggable band and Auto set,
the plot (pixel/nm, peaks, colour scale, crop, y max, saturation warning), the calibration panel
(click peaks, presets), captures with CSV export, and Store settings / Reset default.

Run it from `src/`, with the camera plugged in, then open http://localhost:3000/spectrometer.
`just mock` and `just up` pick the camera automatically when its by-id path
(`GAUDI_DEVICE`) exists, and print which spectrometer source they use:

```sh
just mock          # laptop: camera if plugged in, else the simulator
just up            # Rock: camera if plugged in, else the Red Pitaya (camera on the Rock: untested)
just mock-gaudi    # / just up-gaudi: always the camera (fail if it is not plugged in)
GAUDI=0 just up    # ignore a plugged-in camera: simulator / Red Pitaya
```

While working on the service or the page, run them outside Docker instead (hot reload, direct
logs). Stop the `spectrometer` container first: the camera can only be opened once.

```sh
docker compose up -d mosquitto
just --justfile controller/spectrometer/justfile gaudi          # or gaudi-replay: no camera needed
cd frontend && npx vite                                         # http://localhost:3000, reloads on save
```

A black camera image (brightest pixel about 20, the black level) means no light reaches the
camera, not a fault: check the link in the page's status pill and the fiber's light source.

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/spectrometer` | see the actions below |
| out | `actuator/stemlab-fpga/<device_id>/light` | internal LED request: `request_id`, `light_channel` (0–4); QoS 1, non-retained |
| in | `status/stemlab-fpga/<device_id>/light` | internal LED acknowledgement: matching `request_id`, `ok`, `light_channel`, optional `error`; QoS 1, non-retained |
| out | `status/spectrometer` (retained) | `{"status": "idle" \| "running" \| "error" …, "detail"}`. The detail shows progress (`measurement <id>: sample (2/2)`), the last result, link errors and storage warnings |
| out | `data/spectrometer/spectrum` | envelope, one per averaged phase: `measurement_id, kind, phase, role, n_averaged, integration_time_us, light_channel, settings_id, t_start, t_end, saturated_frames, dropped_frames, paths[], wavelength_cal_version` |
| out | `data/spectrometer/chlorophyll` | envelope, one per method: `chlorophyll` (absent if it can't be computed), `relative_value`, `relative_unit`, `ok`, `flags[]`, `method`, `measurement_id`, `calibration_version`, `wavelength_cal_version`, `placeholder_coefficients`, plus diagnostics (`snr`, `peak_nm`, `absorbance_660`, …). `unit.chlorophyll` is `RFU`, `AU` or `ug/L` |
| out | `data/spectrometer/preview` | envelope, at most 256 points: `wavelength_nm[]`, `counts[]`, `phase`. After each measurement (dark-subtracted counts/ms), and in live mode every `PREVIEW_INTERVAL` s (raw counts) |
| out | `data/spectrometer/stats` | envelope every `STATS_INTERVAL` s: `source, link, frame_rate_hz, frames_received, frames_dropped, queue_overflows, crc_errors, resyncs, reconnects, measurements, storage_used_bytes, storage_used_fraction, storage_warning, raw_paused, …` |
| out | `data/spectrometer/live` | Gaudi only, while the live view runs (every `live_interval_s`): `counts[]` (full width, pixel 0 = blue end, EMA-filtered if `live_filter` > 0), `full_scale`, `pixel_saturation_level`, `max_pixel`, `saturated`, `saturated_pixels`, `saturated_pct`, `rows`, `extent`, `integration_time_us`, `filter`, `measuring`, `wavelength_cal_version`. Never stored |
| out | `data/spectrometer/frame` | Gaudi only, when `start-live` asked for `frames` (every `frame_interval_s`): `jpeg` (base64 crop of ±`frame_margin_rows` around the band), `scale`, `width`, `height`, `row0`, `frame_width`, `frame_height`, `rows`, `extent`, `orientation`, `channel`, `max_pixel`, `saturated_pct`. Up to 64 kB |
| out | `data/spectrometer/chunk` | `{"path", "t_start", "t_end", "n_spectra"}` per raw chunk (raw storage only). Unchanged from the placeholder, so the recorder keeps working |
| out | `health/spectrometer` (retained, Last Will) | `online` / `offline` |

Public spectrometer service schemas are in [`contract/schemas/`](../../contract/schemas)
(`*spectrometer*.json`); the internal LED request/acknowledgement is documented above.

### Actions (`sensor/spectrometer`)

| Action | Parameters | Effect / reply `result` |
|---|---|---|
| `start` | | run the measurement sequence immediately, then every `measure_interval` s until `stop` |
| `stop` | | cancel any running measurement, stream off, LEDs off |
| `measure` | `sequence`?, `label`? (Gaudi) | run one measurement now. Returns `measurement_id`, the files and the results |
| `capture-reference` | | run the `reference` sequence with **clean water** in the cell and keep it as the reference |
| `capture-dark` | `label`? (Gaudi) | run the `dark` sequence and keep it as the fallback dark |
| `calibrate` | `kind` (`wavelength` \| `chlorophyll`), `path` | load and activate a calibration file. Returns the versions |
| `calibrate` (Gaudi) | `kind: wavelength`, `points` ([[pixel, nm], …], 2–32), `source`?, `notes`? | fit, save as `wavelength_<version>.json` in `calibration_dir` and activate. Returns the version and `wavelength` (coefficients, residuals, warnings) |
| `get-configuration` | | config, device info, source, calibration versions, reference age, stats |
| `set-configuration` | `integration_time_us`, `n_average`, `settle_frames`, `saturation_threshold`, `saturation_policy`, `method`, `sequence`, `sequences`, `measure_interval`, `idle_mode`, `sample_interval` | change values at runtime (not persisted) |
| `status` | | last published status |
| `start-live` | `frames`? (bool), `timeout_s`? (1–120) | Gaudi: start the live view, or keep it alive. It stops `timeout_s` after the last `start-live` (the page re-sends it every 5 s) |
| `stop-live` | | Gaudi: stop the live view now (the camera is released a few seconds later) |
| `auto-band` | | Gaudi: find the brightest band in a fresh frame and use it. Returns `rows` |
| `store-settings` | | Gaudi: write rows, extent, channel, orientation, exposure, frames averaged and live filter to `settings_file` |
| `reset-settings` | | Gaudi: delete `settings_file` and go back to the defaults (TOML + environment) |
| `list-measurements` | `limit`? (≤ 100, default 20) | Gaudi: newest stored captures (measurements and darks) with label, exposure, frames, saturation, dark and calibration used |
| `export-csv` | `measurement_id`? | Gaudi: CSV of a stored capture, or of the current live spectrum without it. Returns `filename` and `csv` (the page downloads it) |
| `record-start` | `dir` (session folder in `/data`), `interval_s`? (default 0.1), `t0`?, `snapshot`? | every source: stream with the sample phase's integration time (LED: placeholder channel 0) and append one row of averaged raw counts per `interval_s` to `<dir>/spectrometer.csv`, with `spectrometer.json` next to it. `snapshot`: one row of `n_average` frames; the reply comes once it is written. While recording, `measure` is refused and the `start` schedule pauses. Sent by the [session service](./session.md) |
| `record-stop` | | end the recording. Returns rows, frames, gaps, saturated frames |

By default, the Compose stack does not start spectrometer acquisitions automatically. Request one
spectrum by sending `{"action":"measure"}` to `sensor/spectrometer`. For example, from `src/`:

```sh
docker compose exec mosquitto mosquitto_rr -V 5 \
  -t sensor/spectrometer -e reply/spectrometer \
  -m '{"action":"measure"}'
```

An explicit `start` command enables periodic measurements at `measure_interval`; `stop` ends them.

Session recordings (camera + spectrometer at 10 rows/s, one Record button on the Preview page)
are described in [session.md](./session.md).

Only one measurement runs at a time; commands wait for the running one. Link errors (Red Pitaya
unreachable) are reported in `status/spectrometer` and retried. They don't stop the service.

```json
{"action": "set-configuration", "method": "both", "n_average": 200, "measure_interval": 60}
{"action": "set-configuration", "sequences": {"quick": {"phases": [
  {"name": "dark", "role": "dark"}, {"name": "sample", "role": "sample", "light_channel": 1, "n_average": 20}]}},
 "sequence": "quick"}
{"action": "calibrate", "kind": "chlorophyll", "path": "/data/config/chl_fluorescence.json"}
```

## Configuration

Precedence: built-in defaults < TOML file (`SPECTROMETER_CONFIG`) < environment variables <
`set-configuration`, which applies at runtime only. With the Gaudi source the stored settings
(`store-settings`, file `GAUDI_SETTINGS_FILE`) sit between the TOML file and the environment. Every key of the TOML is documented in
[`default-configs/spectrometer.default.toml`](../../default-configs/spectrometer.default.toml).
A test keeps that file identical to the built-in defaults. A config file only needs the keys
you change; unknown keys are errors.

| Variable | Default | Purpose |
|---|---|---|
| `HAL` | `mock` | `mock` → simulator, `real` → Red Pitaya |
| `SPECTROMETER_SOURCE` | from `HAL` | `simulator` \| `replay` \| `redpitaya` \| `gaudi` |
| `REDPITAYA_HOST` / `REDPITAYA_PORT` | `redpitaya.local` / `5555` | Red Pitaya server |
| `SPECTROMETER_CONFIG` | none | TOML config file |
| `SPECTROMETER_LIGHT_CONTROL` | off | send MQTT LED commands to the configured STEMlab |
| `STEMLAB_FPGA_DEVICE_ID` | `demo` | STEMlab device ID used in the LED command/ack topics |
| `STEMLAB_LED_ACK_TIMEOUT_S` | `5` | seconds to wait for each LED acknowledgement |
| `AUTOSTART` | off | `start` after the first MQTT connection |
| `INTEGRATION_TIME_US` | `10000` | default integration time of phases |
| `N_AVERAGE` | `100` | frames averaged per phase |
| `SETTLE_FRAMES` | `2` | frames discarded after each settings change |
| `SATURATION_THRESHOLD` / `SATURATION_POLICY` | `16383` / `flag` | raw-frame saturation; `flag` keeps the frames, `drop` excludes them |
| `CHLOROPHYLL_METHOD` | `fluorescence` | `fluorescence` \| `absorbance` \| `both` |
| `MEASUREMENT_SEQUENCE` | from method | sequence name used by measurements |
| `MEASURE_INTERVAL` | `60` | s between measurement starts while running (0 = back to back) |
| `IDLE_MODE` | `off` | between measurements: `off` (LEDs off) or `live` (live preview) |
| `REFERENCE_MAX_AGE_H` | `24` | older references add `STALE_REFERENCE` |
| `SPECTRA_DIR` | `$PLANKTOSENSE_DATA_PATH/spectra` (`/data/spectra`) | storage root |
| `SPECTRUM_STORE` | `npz` | comma-separated: `npz`, `hdf5`, `raw` |
| `RAW_CHUNK_FRAMES` | `1024` | frames per raw chunk |
| `RETENTION_MAX_GB` / `RETENTION_MAX_AGE_DAYS` / `RETENTION_MIN_FREE_GB` | `50` / `30` / `5` | retention (0 = no limit) |
| `WAVELENGTH_CALIBRATION` | none | wavelength calibration JSON |
| `CHLOROPHYLL_CALIBRATION` | none | chlorophyll calibration JSON(s), comma-separated |
| `PREVIEW_INTERVAL` / `STATS_INTERVAL` | `2` / `5` | s between previews (live mode) / stats |
| `SAMPLE_INTERVAL` | `0.5` | service tick: how often it checks for due measurements |
| `SIM_SCENARIO` / `SIM_CONCENTRATION` / `SIM_SEED` | `normal` / `5` / random | simulator |
| `REPLAY_PATH` / `REPLAY_LOOP` | none / `1` | replay source |
| `GAUDI_DEVICE` | `/dev/v4l/by-id/usb-Suyin_HD_Camera_200910120001-video-index0` | camera path; a by-id path, bare indexes are refused |
| `GAUDI_ROWS` / `GAUDI_EXTENT` | `350:376` / `304:1046` | band rows and spectrum columns, `start:end` (end exclusive) |
| `GAUDI_CHANNELS` | `Y` | `Y` (raw luma, pixels clip at 235) \| `gray` \| `R` \| `G` \| `B` \| `sum` |
| `GAUDI_ORIENTATION` | `blue_left` | `blue_right` flips the line so pixel 0 is always the blue end |
| `GAUDI_INTEGRATION_TIME_US` / `GAUDI_N_AVERAGE` | `50000` / `16` | exposure (100 µs steps) and frames averaged per capture |
| `GAUDI_CAMERA_SETTINGS` | [`default-configs/gaudi_camera_settings.json`](../../default-configs/gaudi_camera_settings.json) | format and locked V4L2 controls (from `gaudi_tests`) |
| `GAUDI_REPLAY` | none | replay a `gaudi_tests record` `.npz` instead of the camera |
| `GAUDI_SETTINGS_FILE` / `GAUDI_CALIBRATION_DIR` | `$PLANKTOSENSE_DATA_PATH/config/spectrometer.gaudi.toml` / `…/config/calibration` | stored settings / wavelength calibrations |

## Running it

```sh
just mock            # whole stack; request spectrometer measurements on demand
just fake-hw         # spectrometer over TCP to a fake Red Pitaya container
FAKE_REDPITAYA_FAULTS="drop=0.01,crc=0.001,disconnect=20000" just fake-hw
just sub 'data/spectrometer/#'

# without Docker (broker on localhost)
just fake-redpitaya --scenario normal --faults drop=0.01
SPECTROMETER_SOURCE=redpitaya just --justfile controller/spectrometer/justfile dev
```

The fake server's faults are dropped frames, garbage bytes, partial frames, CRC errors,
disconnects, stalls, a slow sender, chunked writes, version mismatch, and delayed, failed or
missing replies. See `python -m spectrometer.fake_redpitaya --help`.

**Tests:** `just test`. The spectrometer tests cover:
- the protocol: round trip, CRC, resync, partial reads, gaps;
- the client against the fake server, for every fault;
- the averager and the measurement controller;
- storage and retention;
- the service: commands, contract, payload sizes, the full sequence, also against the fake Red Pitaya;
- accuracy of the whole chain: RFU linear in concentration (r > 0.999), independent of the integration time, an unknown recovered within 3 % after a simulated dilution series, every quality flag triggered by a scenario, and absorbance on simulated data.

## Benchmark

`just bench-spectrometer` (`python -m spectrometer.bench`) measures the Rock-side client and
averager. A fake Red Pitaya runs in a separate process, so its CPU isn't counted.

| Machine | Target 4672 frames/s (19.4 MB/s) | Client CPU at target | Max consumer rate |
|---|---|---|---|
| Laptop: AMD Ryzen 9 5980HS, Python 3.14, numpy 2.3 | **sustained** for 10 s, no gaps, no overflows | 35 % of one core | ~25 000 frames/s |
| Rock 5B (RK3588, Cortex-A76) | **TODO(spectrometer-hw): run it** | | |

Single-thread stage throughput on the laptop: stream decode ~120k, frame decode ~290k, batching
~240k, averaging ~110k frames/s. That's ~12 % of one core at 4672 frames/s; the rest is socket,
queue and thread overhead. The A76 cores are a few times slower per thread, so expect roughly one
core busy at full rate. If the Rock falls short, the options, in order of effort:
1. Use `FRAME_BATCH` (reserved in the protocol) to put many frames in one envelope.
2. Drop the per-pixel variance (`einsum`) when it isn't needed.
3. Move the reader into its own process with a shared-memory ring buffer.
4. Do the parsing in C.

## Limitations

- **Absorbance at natural concentrations is far below the noise.** In vivo chlorophyll-a absorbs ~0.02 m⁻¹ per µg/L at 676 nm, so in a 1 cm cell 1 µg/L gives A ≈ 10⁻⁴. The method works (tested at high concentration and 10 cm path), but real water needs a long path, pre-concentration or very stable LEDs. `LOW_SNR` reports it.
- **No excitation monitor**, so LED drift (simulator scenario `drifting_led`) goes straight into RFU. Mitigations: a periodic reference, a monitor photodiode on the Red Pitaya's second ADC (`aux_monitor`), or a fluorescence standard.
- **A strongly shifted peak (≥ ~700 nm) spoils the shoulder baseline.** Such results carry `LOW_SNR` / `PEAK_SHIFTED`. Those aren't fatal by default; add them to `fatal_flags` to make `ok` false.
- **Timestamps.** UTC comes from the Rock's receive time. The Red Pitaya clock (`timestamp_ns`) is only stored in the raw sidecars.
- **Single client.** The Red Pitaya serves one Rock connection at a time.

## Recorder: proposed schema change (not applied)

Spectrum and chlorophyll messages are envelopes, so today they land in the recorder's generic
`measurement` table (as JSON) with no change. `data/spectrometer/chunk` stays in `spectrum_chunk`.
For efficient queries the recorder could add:

```sql
CREATE TABLE spectrum (            -- data/spectrometer/spectrum
    id INTEGER PRIMARY KEY, measurement_id TEXT NOT NULL, kind TEXT NOT NULL, phase TEXT NOT NULL,
    role TEXT NOT NULL, t_start TEXT NOT NULL, t_end TEXT NOT NULL, n_averaged INTEGER NOT NULL,
    integration_time_us INTEGER NOT NULL, light_channel INTEGER NOT NULL,
    saturated_frames INTEGER, dropped_frames INTEGER, paths_json TEXT NOT NULL,
    wavelength_cal_version TEXT, received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (measurement_id, phase)
);
CREATE TABLE chlorophyll_result (  -- data/spectrometer/chlorophyll
    id INTEGER PRIMARY KEY, measurement_id TEXT NOT NULL, t TEXT NOT NULL, method TEXT NOT NULL,
    value REAL, unit TEXT NOT NULL, relative_value REAL, relative_unit TEXT NOT NULL,
    ok INTEGER NOT NULL, flags_json TEXT NOT NULL, calibration_version TEXT,
    wavelength_cal_version TEXT, received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (measurement_id, method)
);
CREATE INDEX chlorophyll_result_t ON chlorophyll_result (t);
ALTER TABLE spectrum_chunk ADD COLUMN measurement_id TEXT;  -- from the chunk sidecar
```

This needs the recorder team's decision (and a `PRAGMA user_version` migration).

## What's left for real hardware

`TODO(spectrometer-hw)`:
- [ ] Red Pitaya ARM program that implements [the protocol](spectrometer-protocol.md). It can import `protocol.py`; the fake server shows the expected behaviour. Confirm the ADC full scale (14-bit average or a sum?) and integration-time limits.
- [ ] STEMlab deployment: verify the Linux I2C bus for E1 pins 9/10, configure the LP5814 device path and calibrated currents, and confirm the installed LEDs' wavelengths. The schematic's logical mapping is 1–4 → OUT0–OUT3 → J13/J12/J11/J10.
- [ ] Ensure the STEMlab app can reach the Rock's MQTT broker and uses the same device ID as the Rock's `STEMLAB_FPGA_DEVICE_ID`.
- [ ] Network: fixed IP for the Red Pitaya, `REDPITAYA_HOST` in `compose.hardware.yaml`, and chrony on the Red Pitaya.
- [ ] Wavelength calibration of the real sensor (lamp lines → `fit_wavelength_calibration`).
- [ ] Run `just bench-spectrometer` on the Rock 5B and record the numbers above.
- [ ] Tune the simulator levels to real frames (so the tests stay realistic), and record a raw dataset for `replay`.
- [ ] Cell path length; whether the fluidics can deliver clean water for `capture-reference` (pump automation).
- [ ] Gaudi Labs kit on the Rock: `just up-gaudi` (builds the arm64 image with OpenCV), check the camera's by-id path, the frame rate and the CPU load.

`TODO(chlorophyll-cal)`:
- [ ] Dilution series with chlorophyll-a standards → `fit_chlorophyll_calibration` (per method).
- [ ] Real absorbance coefficients (or rely on the calibration fit), then `placeholder = false`.
- [ ] Decide which flags are fatal for the deployment (`fatal_flags`).
