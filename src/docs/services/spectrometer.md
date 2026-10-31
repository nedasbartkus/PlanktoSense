# controller.spectrometer

**PLACEHOLDER: the hardware isn't decided yet.** The candidates are:

- a Hamamatsu **S11639** linear image sensor (2048 px, 340–1020 nm), read out by an FPGA and streamed over **FT232H** USB;
- a **Gaudi Labs** spectrometer kit.

The skeleton has a mock HAL that writes fake spectra. The real HAL is a stub.

## The bulk-data rule

The spectrometer produces about **19 MB/s. Raw spectra never go over MQTT.**

1. The HAL writes chunk files to `/data/spectra/` (`SPECTRA_DIR`). On the Rock, that's the NVMe SSD.
2. The service publishes only the chunk metadata on `data/spectrometer/chunk`.
3. At low rate it also publishes a downsampled preview (at most 256 points) on `data/spectrometer/preview`.
4. The recorder indexes the chunks in SQLite (`spectrum_chunk` table).
5. Consumers read the files from disk.

The broker also enforces a 256 KiB `max_packet_size`.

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

- [ ] Choose the hardware and write `RealSpectrometer` (pyftdi/ftd2xx or the vendor SDK, imported lazily).
- [ ] Choose the chunk file format: raw + JSON sidecar, HDF5 or npy? Include integration time, dark frame and wavelength calibration. Document it here.
- [ ] Choose the chunk size and rotation, and the retention / disk-full policy on the NVMe.
- [ ] Integration time and trigger via `set-configuration`; dark/reference via `calibrate`.
- [ ] Add a compose `devices:` entry for the FT232H (see `compose.hardware.yaml`).
