# planktosense-analysis

The science half of the spectrometer: spectrum processing, wavelength calibration, chlorophyll
estimation and calibration fitting. Pure numpy, no MQTT or hardware dependencies, so it works the
same in the `spectrometer` service and on a laptop when you re-process stored spectra.

The service is documented in [`docs/services/spectrometer.md`](../docs/services/spectrometer.md).

```sh
uv run --project analysis pytest analysis/tests
uv run --project analysis python -m planktosense_analysis.cli.fit_chlorophyll_calibration --help
uv run --project analysis python -m planktosense_analysis.cli.fit_wavelength_calibration --help
```

License: GPL-3.0-or-later.
