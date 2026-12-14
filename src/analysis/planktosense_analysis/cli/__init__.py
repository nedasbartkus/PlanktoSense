# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Command-line tools (``python -m planktosense_analysis.cli.<tool> --help``)."""

import csv
from pathlib import Path


def read_csv_columns(path: str | Path, columns: tuple[str, str]) -> tuple[list[float], list[float]]:
    """Read two numeric columns (by header name) from a CSV file; ``#`` lines are comments."""
    with open(path, newline="") as f:
        rows = [line for line in f if line.strip() and not line.lstrip().startswith("#")]
    reader = csv.DictReader(rows)
    if reader.fieldnames is None or not set(columns) <= {n.strip() for n in reader.fieldnames}:
        raise SystemExit(f"{path}: expected a header with columns {', '.join(columns)}")
    a: list[float] = []
    b: list[float] = []
    for i, row in enumerate(reader, start=2):
        clean = {k.strip(): v for k, v in row.items() if k is not None}
        try:
            a.append(float(clean[columns[0]]))
            b.append(float(clean[columns[1]]))
        except (TypeError, ValueError):
            raise SystemExit(f"{path}: row {i}: not a number: {row}") from None
    return a, b
