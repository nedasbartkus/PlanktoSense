# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Fit a chlorophyll calibration (relative value -> µg/L) from a dilution series.

Input CSV (header required, ``#`` comments allowed)::

    known_ug_per_l,measured
    0,4.2
    1,16.1
    5,65.3
    ...

``measured`` is the relative value the instrument reported for each standard (RFU for
fluorescence, AU for absorbance), e.g. ``values.relative_value`` from
``data/spectrometer/chlorophyll``.

Example::

    python -m planktosense_analysis.cli.fit_chlorophyll_calibration series.csv \\
        --method fluorescence --version fluo-2026-12-01 -o /data/config/chl_fluorescence.json
"""

import argparse
import sys

from ..chlorophyll import METHODS
from ..chlorophyll.calibration import ChlorophyllCalibration
from . import read_csv_columns


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("csv", help="CSV with columns known_ug_per_l,measured")
    parser.add_argument("--method", required=True, choices=sorted(METHODS))
    parser.add_argument("--version", required=True, help="calibration version label")
    parser.add_argument("-o", "--output", required=True, help="output JSON file")
    parser.add_argument("--source", default="", help="free text: standards, lot, operator")
    parser.add_argument("--notes", default="")
    args = parser.parse_args(argv)

    known, measured = read_csv_columns(args.csv, ("known_ug_per_l", "measured"))
    unit = METHODS[args.method].relative_unit
    try:
        cal = ChlorophyllCalibration.fit(
            known, measured, args.method, unit, args.version, args.source, args.notes
        )
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    cal.save(args.output)
    print(
        f"{args.output}: ug/L = {cal.slope:.6g} * {unit} + {cal.intercept:.6g}  "
        f"(r2={cal.r2:.5f}, n={cal.n_points}, valid {unit} range "
        f"{cal.valid_range[0]:.4g}..{cal.valid_range[1]:.4g})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
