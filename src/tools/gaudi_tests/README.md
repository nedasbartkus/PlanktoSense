# Gaudi Labs spectrometer: manual test tool

A standalone CLI that characterizes the Gaudi Labs fiber spectrometer kit (a USB camera behind a
grating) on a Linux laptop. It finds the values the future `GaudiLabsFrameSource`
(`src/controller/spectrometer/sources/gaudi.py`) needs: device path, format, locked controls,
spectrum rows, orientation, working exposure, linearity, noise, settle frames and a
provisional wavelength calibration.

It doesn't import or change the spectrometer service. It only uses the analysis package
(`src/analysis`) for the wavelength fit.

## Requirements

- Linux with V4L2 and `v4l2-ctl` (Arch: `pacman -S v4l-utils`).
- [uv](https://docs.astral.sh/uv/), Python ≥ 3.13.
- Your user can read `/dev/video*` (group `video`).

```sh
cd src/tools/gaudi_tests
uv sync
uv run python -m gaudi_tests --help
uv run python -m gaudi_tests <command> --help
```

The tool opens cameras only by path (`/dev/v4l/by-id/...` preferred) and asks you to confirm
the camera before the first capture of a run. Built-in laptop webcams are recognised (sysfs
"fixed" or a webcam-like name) and are never opened, not even to query them.

## Light setups

Most tests need one of these. Prop the phone up: a light held in the hand drifts and moves.

| Setup | How |
|---|---|
| **Dark** | Fiber input covered completely: cap, or a finger plus a dark cloth. |
| **Steady light** | Phone torch pointed at white paper a few cm from the fiber. Adjust the distance with `light` until it shows a peak of **30-60** at exposure 100 (the default). The torch straight into the fiber saturates even at 5 ms; a white phone screen is far too dim. |
| **Lines** | For `peaks` / `wavelength`. Best: a compact fluorescent lamp or tube (sharp Hg lines at 436 and 546 nm, Eu at 612 nm). Also good: daylight from the sky through a window, never the sun itself (dark Fraunhofer lines F 486, b 517, D 589, C 656, B 687 nm). Torch only: the blue LED peak (≈ 450 nm, ±10 nm) and its second diffraction order far to the right (`LED2` = 900 nm, find it with `--all-columns`) give a rough two-point line. |

Each capture starts with a prompt: press Enter, then you have `--countdown` seconds (default 5)
to get your hands back on the setup. A beep marks the start and the end of the capture.

## Test procedure

Run the commands in this order; each writes its own results folder, and later commands pick
up what earlier ones found (see [Results](#results)). `all` runs steps 1-10 in one go.

| # | Command | Setup | Time | Finds |
|---|---|---|---|---|
| 1 | `devices` | none | 5 s | video devices, formats, controls; the probable Gaudi camera (`GAUDI_DEVICE`) |
| 2 | `controls` | none | 15 s | locks manual exposure, WB, gamma, colour, ...; checks every control sticks; writes `camera_settings.json` |
| 3 | `format` | none | 2 min | real fps and frame noise of each format and resolution; the working format |
| - | `light` | steady light | as needed | live level check while you position the light (not part of `all`) |
| 4 | `locate` | torch on paper | 20 s | band rows (`GAUDI_ROWS`), orientation (blue end), extent of the spectrum |
| 5 | `dark` | dark | 1 min | dark level, black-level clipping, hot pixels; the `brightness` that lifts the dark off 0 |
| 6 | `noise` | steady light | 1 min | SNR against rows summed and frames averaged; `n_rows`, `GAUDI_ROWS`, `n_average` |
| 7 | `linearity` | steady light (30-60) | 1 min | exposure sweep 5-640 ms: linearity, gamma, saturation, working exposure |
| 8 | `channels` | steady light | 20 s | R, G, B, gray, sum, Y compared; `GAUDI_CHANNELS` |
| 9 | `settle` | steady light; cover / uncover when told | 1 min | stale frames after a change (flush) and frames to settle |
| 10 | `drift` | steady light, untouched | 15 min (`--duration`) | band integral, dark level and spectrum position over time |
| 11 | `peaks` | lines | 20 s | peaks and dips (sub-pixel), with the reference lines to assign |
| 12 | `wavelength` | lines | 1 min + typing | assigned lines → PROVISIONAL pixel → nm calibration file |
| 13 | `record` | anything | 10 s | raw frames + band spectra + settings in one `.npz` |

Steps 1-9 take about 9 minutes, plus 15 for `drift`.

```sh
uv run python -m gaudi_tests devices
uv run python -m gaudi_tests controls          # --set NAME=VALUE to override a locked value
uv run python -m gaudi_tests format
uv run python -m gaudi_tests light             # position the light: aim 30-60
uv run python -m gaudi_tests locate
uv run python -m gaudi_tests dark
uv run python -m gaudi_tests noise
uv run python -m gaudi_tests linearity
uv run python -m gaudi_tests channels
uv run python -m gaudi_tests settle
uv run python -m gaudi_tests drift --duration 15
uv run python -m gaudi_tests peaks             # under a fluorescent lamp / daylight
uv run python -m gaudi_tests wavelength        # type `#3 D`, `#5 546.07`, `512.4 589.3`, `u` = undo
uv run python -m gaudi_tests record --frames 30 --label "blank cuvette"

uv run python -m gaudi_tests all --skip drift  # steps 1-9 in one results folder
```

Common options: `--device /dev/v4l/by-id/...` (default: auto-detect, then confirm),
`--results-dir`, `--from results/<run>`, `--countdown N`, `--save-raw` (raw frames as `.npz`).
Capture overrides for the measuring commands: `--rows START:END`, `--exposure N` (100 µs
units), `--channels R|G|B|gray|sum|Y`.

### What each step checks

Saturation is any raw uint8 channel at 255 (but see the B / R limit under
[Findings](#findings-on-our-kit)). No test uses the camera's auto exposure, auto gain or auto
white balance; where a test needs a different exposure it searches one itself, step by step,
and logs each step.

| Command | PASS | WARN | FAIL |
|---|---|---|---|
| `devices` | the Gaudi camera found (removable USB, by-id path, manual exposure, YUYV) | no clear candidate | `v4l2-ctl` missing, or no capture device |
| `controls` | every locked control sets, reads back and still holds after 10 s of streaming | a control the camera doesn't have (e.g. `gain`) | a present control that can't be set or doesn't stick (settings saved as `camera_settings_rejected.json`) |
| `format` | a YUYV mode measures ≥ `--min-fps` (10; 5 % tolerance): the widest such mode is chosen | only slower YUYV modes; the scene was too dark to judge noise | no YUYV mode opens |
| `locate` | one band, spectrum inside the frame, orientation clear | band at the frame edge, too tall, vertical, saturated, or orientation unclear (always so with a grey image) | no band found |
| `dark` | dark level off 0 (≤ 0.1 % zeros), no hot pixels (≤ 0.1 %) | clipped at 0, hot pixels, mean > 20 DN (light leak?), band rows unknown | - |
| `noise` | ≥ 20 signal columns, signal ≥ 10 % of full scale, light steady (< 1 % drift) | dim signal, drift, saturated columns, too few blocks for the longest average | < 2 % of full scale or < 20 signal columns: no recommendation |
| `linearity` | ≥ 3 unsaturated points per window, R² ≥ 0.999, deviation ≤ 3 %, exponent 1 ± 0.05 | non-linear, clipping below 255, < 4 steps before saturation, saturated at 5 ms | no window fittable: no recommendation |
| `channels` | a mode reaches median SNR ≥ 10 at the red end (or a grey image: Y) | red end too weak, channels clipped at 0 by colour processing, no YUYV | < 2 % of full scale: no recommendation |
| `settle` | both exposure changes measured, all 6 cover / uncover steps found | steps missing (prompts not followed / hand moved the light) | no exposure change measurable |
| `drift` | integral range ≤ 2 %, dark change ≤ 1 DN, centroid ≤ 1 px | any limit exceeded | too dim, < 2 points |
| `peaks` | (INFO) features listed | saturated columns, no features | - |
| `wavelength` | ≥ 4 precise lines, RMS ≤ 2 nm, 670-730 nm inside the main spectrum and the outermost points | fewer lines, broad (LED) lines, RMS > 2 nm, 670-730 nm not covered or extrapolated, direction contradicts `locate` | < 2 points, or no monotonic fit |
| `record` | (INFO) saved | band rows unknown, saturated pixels | - |

Exit code: 0 for PASS / WARN / INFO, 1 for FAIL, 130 when aborted.

### Notes per step

- **`controls`** locks: manual exposure, exposure-driven frame rate off, auto WB off at a fixed
  temperature, lowest gamma, sharpening / backlight compensation / anti-flicker off, no digital
  zoom / pan / tilt, **colour saturation 0** (see Findings), contrast and hue at their defaults.
  `--set saturation=64` (repeatable `--set`) overrides any of them. The camera forgets its
  settings when unplugged: every command re-applies `camera_settings.json` when it opens it.
- **`dark`** sweeps `brightness` (the black level on UVC cameras) and recommends the smallest
  value that lifts the dark off 0, so that dark subtraction and noise are not biased by clipping.
- **`noise`** measures frame-to-frame noise (successive differences), so slow light drift does
  not count as camera noise; the drift is reported separately. Rows: the most rows within 5 % of
  the best SNR. `n_average`: the fewest frames within 5 % of the best measured SNR.
- **`linearity`** places 5-column windows on the B, G and R peaks, sweeps 50 → 6400 (×2 per
  step) and repeats at gamma 400 for comparison (`--no-gamma-repeat` skips it). It detects
  channels that stop rising below 255 and recommends a lower saturation threshold then. The
  working exposure puts the brightest band pixel at 60 % of full scale.
- **`settle`** times COVER / UNCOVER prompts (beep, no Enter) and then halves and restores the
  exposure at known frames. Only the exposure changes count for the recommendation; your hand
  makes the light steps slower than the camera.
- **`drift`**: Ctrl-C ends it early and still writes the report. The phone light drifts too
  (LED temperature, battery): this measures light and camera together.
- **`wavelength`**: pixel = full-frame column, not flipped. 2 points give a straight line; more
  give a polynomial of degree min(`--degree`, 3, n - 2), lowered until it is monotonic over the
  whole sensor. Non-interactive: `--points 357.2:450,446.0:546.07` or a `wavelength_points.csv`.
  Torch only: `wavelength --all-columns`, then `#k LED` and `#m LED2` (the second-order image
  of the blue peak, near column 1018 on our kit).
  The result is a `planktosense_analysis` calibration file marked PROVISIONAL: replace it with a
  calibration-lamp fit before quantitative use.
- **`record`** saves `recording.npz` (`frames`, `y`, `t`, `spectra`, `spectrum`, `columns`,
  `rows`, `mode`, `settings`, `recommended`, `label`) and `spectrum.csv`; `peaks --input` and
  `wavelength --input` read either.

## Results

Every command writes to `results/<UTC timestamp>/`:

| File | Content |
|---|---|
| `report.md` | PASS / WARN / FAIL per test, the recommended values, plots |
| `summary.json` | the same, machine-readable |
| `*.png`, `*.csv` | plots and data |
| `*.npz` | raw frames (`--save-raw`, `record`) |
| `camera_settings.json` | locked controls and format (`controls`) |
| `wavelength_calibration.json` | PROVISIONAL calibration (`wavelength`) |

Later commands take earlier values (camera settings, band rows, exposure, ...) from this run,
then `--from results/<run>`, then the newest earlier run that has them. Command-line options
override them. Re-running a test replaces its values for every later command.

## Mapping to `GaudiLabsFrameSource`

The spectrometer service now runs on the kit (`SPECTROMETER_SOURCE=gaudi`, see
[Gaudi Labs fiber kit](../../docs/services/spectrometer.md#gaudi-labs-fiber-kit-fallback)).
It reads the same `camera_settings.json` format, and `GAUDI_REPLAY=results/<run>/recording.npz`
replays a `record` run through the service.

Where each value goes (service variables from `src/docs/services/spectrometer.md`):

| Value | From | Goes to |
|---|---|---|
| Camera path | `devices` / confirmed | `GAUDI_DEVICE` (use the `/dev/v4l/by-id/...` path, not `/dev/videoN`) |
| Format | `format` | open the camera in this fourcc / size / fps (YUYV 1280x800 at 10 fps on our kit) |
| Locked controls | `controls` (`camera_settings.json`) | set and read back on open, in this order (auto switches first); a control that doesn't stick is an error |
| Black level | `dark` (`brightness`) | part of the locked controls |
| Band rows | `noise` (else `locate`) | `GAUDI_ROWS=start:end` (end exclusive) |
| Orientation | `locate` | blue end left: pixel index = column, no flip |
| Channel mode | `channels` | `GAUDI_CHANNELS` (`Y` = raw YUYV luma, no YUV → BGR conversion) |
| Exposure | `linearity` | `INTEGRATION_TIME_US` = exposure_time_absolute × 100 µs |
| Frames averaged | `noise` | `N_AVERAGE` |
| Settle frames | `settle` | `SETTLE_FRAMES` (frames to discard after a settings change) |
| Flush | `settle` | drop this many queued frames after any control change, before counting settle frames |
| Saturation threshold | `linearity` | per raw uint8 pixel, checked in the source **before** the rows are summed. `SATURATION_THRESHOLD` of the service applies to the summed line, where one saturated pixel among many rows is invisible: the source must flag those frames itself |
| Wavelength calibration | `wavelength` | `WAVELENGTH_CALIBRATION` (JSON file; PROVISIONAL) |

## Findings on our kit

Measured 2026-12-15 on the Suyin "HD Camera" (USB 1e45:8022). They explain the defaults above.

| Value | Result |
|---|---|
| `GAUDI_DEVICE` | `/dev/v4l/by-id/usb-Suyin_HD_Camera_200910120001-video-index0` (`video1` is its metadata node) |
| Format | YUYV 1280x800 at 10 fps; the frame rate drops above 100 ms exposure (160 ms: 6.2 fps, 640 ms: 1.6 fps) |
| Controls | all lock and stick; no `gain` control |
| Brightness | 19 (dark level about 5 DN; 0 clips the dark at 0) |
| Band | rows 357:374 (`GAUDI_ROWS` 360:370, 10 rows), spectrum columns 326:692, blue end left; a weaker second-order image to the right (columns about 994-1046) |
| Exposure | 568 (56.8 ms) with the torch on paper at a level of about 45 |
| Channel mode | Y (grey image at saturation 0) |
| Flush / settle | 2 stale frames after a change, then the new value in 1 frame: flush 2, `SETTLE_FRAMES` 3 |
| Noise | single-frame SNR about 170-260 at 10 rows |
| Wavelength (PROVISIONAL) | torch LED peak, 1st order at column 356.6 and 2nd order at 1018.5: 0.680 nm/px, main spectrum 429-677 nm, 670-730 nm at columns 680-768 |
| Red sensitivity | with the torch, 685 nm is at 14 % of the peak signal and 730 nm at 2 %: the camera (IR-cut filter) and the torch both fade in the deep red |

Camera quirks:

- **YUYV is limited range** (Y 16-235); OpenCV converts it to 0-255 BGR.
- **Colour saturation (default 64) clips channels.** It pushes the weaker channels below black
  (R = 0 under the blue peak, B = G = 0 at the red end), and B stops at about 230 because the
  chroma range runs out. Hence `saturation` 0 by default: R = G = B = luma, nothing clips early.
- **The response isn't linear, even at gamma 100**: doubling the exposure gives ×3.1 near
  black and ×1.7 near the top (fitted exponent about 0.67; gamma 400: about 0.34). Whether the
  `contrast` control changes this is untested (`controls --set contrast=0`, then `linearity`).
  Otherwise the frame source needs a linearisation from the measured curve.
- **A loose USB connection** shows as "cannot open ... with V4L2" and `USB disconnect` in
  `journalctl -k`.

## Development

```sh
uv run pytest                                    # synthetic frames, no camera needed
uv run ruff check . && uv run ruff format --check .
```

| Path | Content |
|---|---|
| `gaudi_tests/camera.py` | all camera access: `v4l2-ctl` parsing and control locking, OpenCV V4L2 capture (movable into `GaudiLabsFrameSource`) |
| `gaudi_tests/devices.py` | device scan; built-in webcam detection |
| `gaudi_tests/session.py` | device choice, opening with the saved settings, earlier results, exposure search |
| `gaudi_tests/analysis/` | pure numpy helpers (band, noise, SNR, linearity, steps, drift, peaks, wavelength), each unit-tested |
| `gaudi_tests/commands/` | one module per command |
| `gaudi_tests/run.py`, `plots.py`, `prompts.py` | results folder and report, plots, prompts |
| `tests/` | unit tests; a fake V4L2 camera and a synthetic spectrum (`conftest.py`); real `v4l2-ctl` outputs in `fixtures/` |
