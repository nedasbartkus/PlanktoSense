# controller.spectrometer

The planned hardware is a **Red Pitaya STEMlab 125-14 Gen 2**. Its FPGA acquires the sensor data and sends it over Ethernet to the Rock 5B, where the `spectrometer` service receives and processes it. The Ethernet transport and packet format still need to be chosen and implemented.

The skeleton has a mock HAL that writes fake spectra. The real HAL is a stub.

## The bulk-data rule

The spectrometer produces about **19 MB/s. Raw spectra never go over MQTT.**

1. The HAL writes chunk files to `/data/spectra/` (`SPECTRA_DIR`). On the Rock, that's the NVMe SSD.
2. The service publishes only the chunk metadata on `data/spectrometer/chunk`.
3. At low rate it also publishes a downsampled preview (at most 256 points) on `data/spectrometer/preview`.
4. The recorder indexes the chunks in SQLite (`spectrum_chunk` table).
5. Consumers read the files from disk.

The broker also enforces a 256 KiB `max_packet_size`.

## Red Pitaya Ethernet ingress

The Red Pitaya is a data source, not an MQTT client. The Rock 5B's `spectrometer`
service receives its Ethernet stream, writes raw spectra to local files, and
publishes only chunk metadata and small previews to Mosquitto. This keeps the
high-rate FPGA stream out of MQTT and uses the existing `sensor/spectrometer`,
`status/spectrometer`, `health/spectrometer`, and `data/spectrometer/...` topics.

The receiver transport is not implemented yet. Before enabling it, define the
wire protocol, including framing, timestamps, sequence numbers, byte order,
reconnect behavior, and how the receiver reports dropped or invalid frames.

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/spectrometer` | `start`, `stop`, `calibrate`, `get-configuration`, `set-configuration` (`sample_interval`), `status` |
| out | `status/spectrometer` (retained) | `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}` |
| out | `data/spectrometer/chunk` | `{"path", "t_start", "t_end", "n_spectra"}` |
| out | `data/spectrometer/preview` (every `PREVIEW_INTERVAL` s, default 2) | data envelope, `values: {"wavelength_nm": [...], "counts": [...]}` |
| out | `health/spectrometer` (retained, Last Will) | `online` / `offline` |

## HAL

[`hal.py`](../../controller/spectrometer/hal.py) `SpectrometerHAL`:
- `wavelengths() -> list[nm]`
- `read_chunk(directory) -> Chunk(path, t_start, t_end, n_spectra, last_spectrum)`
- `calibrate`, `get_configuration`, `set_configuration`

`read()` isn't used: the service overrides `acquire_once()`.

- `MockSpectrometer`:
  - Writes 64 × 2048 uint16 little-endian per chunk (256 KiB), one chunk per `SAMPLE_INTERVAL`.
  - Keeps only the newest 20 files.
  - Mock file format: raw `uint16` LE, row-major `[n_spectra][2048]`, no header.
- `RealSpectrometer`: stub.

## TODO(spectrometer)

- [ ] Implement the Rock 5B Ethernet receiver and `RealSpectrometer` for the Red Pitaya stream.
- [ ] Specify and test the Red Pitaya wire protocol, framing, timestamps, sequence numbers, byte order, and reconnect behavior.
- [ ] Choose the chunk file format: raw + JSON sidecar, HDF5 or npy? Include integration time, dark frame and wavelength calibration. Document it here.
- [ ] Choose the chunk size and rotation, and the retention / disk-full policy on the NVMe.
- [ ] Integration time and trigger via `set-configuration`; dark/reference via `calibrate`.
