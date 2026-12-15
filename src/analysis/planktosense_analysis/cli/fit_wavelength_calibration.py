# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Fit a pixel -> wavelength polynomial from reference lines.

Input CSV (header required, ``#`` comments allowed): the pixel position of each identified
emission line of a reference lamp (e.g. Hg-Ar) and its known wavelength::

    pixel,nm
    312.4,253.65
    590.1,365.02
    ...

Example::

    python -m planktosense_analysis.cli.fit_wavelength_calibration lines.csv \\
        --version s11639-2026-12-01 --degree 3 -o /data/config/wavelength_calibration.json

The fit is rejected if the polynomial is not strictly monotonic over the whole sensor.
"""

import argparse
import sys

import numpy as np
from numpy.polynomial import Polynomial

from ..wavelength import WavelengthCalibration
from . import read_csv_columns


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("csv", help="CSV with columns pixel,nm")
    parser.add_argument("--version", required=True, help="calibration version label")
    parser.add_argument("-o", "--output", required=True, help="output JSON file")
    parser.add_argument("--degree", type=int, default=3)
    parser.add_argument("--n-pixels", type=int, default=2048)
    parser.add_argument("--source", default="", help="lamp / setup description")
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    pixels, nm = read_csv_columns(args.csv, ("pixel", "nm"))
    try:
        cal = WavelengthCalibration.fit(
            list(zip(pixels, nm, strict=True)),
            args.n_pixels,
            args.version,
            degree=args.degree,
            source=args.source,
            notes=args.notes,
        )
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    cal.save(args.output)
    wl = cal.wavelengths()
    residuals = np.asarray(nm) - Polynomial(cal.coefficients)(np.asarray(pixels))
    print(
        f"{args.output}: {wl[0]:.2f}..{wl[-1]:.2f} nm over {args.n_pixels} px, "
        f"rms residual {cal.rms_residual_nm:.4f} nm, max |residual| "
        f"{float(np.max(np.abs(residuals))):.4f} nm"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
