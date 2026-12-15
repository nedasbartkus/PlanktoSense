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
uv run pytest && uv run ruff check . && uv run ruff format --check .
```

## Results

Every command writes to `results/<UTC timestamp>/`:

| File | Content |
|---|---|
| `report.md` | summary with PASS / WARN / FAIL per test and the recommended values |
| `summary.json` | the same, machine-readable |
| `*.png`, `*.csv` | plots and data |
| `*.npz` | raw frames (with `--save-raw`, and from `record`) |

Later commands take earlier results (camera settings, band rows, exposure, ...) from the newest
run that has them, or from `--from results/<run>`. Command-line options override them.

## Test procedure

_Filled in as the commands are implemented._
