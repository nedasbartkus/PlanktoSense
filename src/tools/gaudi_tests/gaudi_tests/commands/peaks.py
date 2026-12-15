# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``peaks``: peaks (emission lines) and dips (absorption lines) of a band spectrum.

Live (a ``--frames`` mean at a searched, unsaturated exposure) or from a saved spectrum
(``--input``: ``spectrum.csv`` of an earlier ``peaks``/``wavelength`` run, or a ``record``
.npz). Columns are full-frame columns, the pixel index of the wavelength calibration. Lists
the reference lines each light source shows, to pick calibration points for ``wavelength``.
"""

import argparse
from dataclasses import dataclass

import numpy as np

from .. import plots, prompts
from ..analysis.band import band_spectrum
from ..analysis.peaks import REFERENCE_LINES, Feature, find_features, load_spectrum, smooth
from ..analysis.saturation import saturated_any
from ..run import Run, Status, md_table
from ..session import band_rows, channel_mode, find_exposure, open_camera, spectrum_cols

TITLE = "Peaks and dips"
#: Labelled in the plot (strongest first); every feature is in the table and CSV.
MAX_LABELLED = 8

LIGHT_SOURCES = (
    "Light for calibration lines (best first): a compact fluorescent lamp or tube (sharp Hg "
    "lines 436 / 546 nm, Eu 612 nm), daylight from the sky through a window, never the sun "
    "itself (dark Fraunhofer lines: F 486, b 517, D 589, C 656, B 687 nm), or the phone torch "
    "(only the broad blue LED peak near 450 nm: rough)"
)


@dataclass
class Spectrum:
    columns: np.ndarray  # full-frame column of each value
    values: np.ndarray
    source: str
    cols: tuple[int, int] | None  # main spectrum columns (from locate), if known
    saturated: np.ndarray | None = None  # per column, live only
    mode: str = ""
    rows: tuple[int, int] | None = None
    exposure: int | None = None
    width: int | None = None  # frame width (live only)


def acquire(args: argparse.Namespace, run: Run, instruction: str) -> Spectrum:
    """The spectrum to analyse: ``--input`` file, else a live mean of ``--frames`` frames."""
    cols = spectrum_cols(run)
    if args.input is not None:
        columns, values = load_spectrum(args.input)
        if cols is not None and not (columns[0] <= cols[0] and cols[1] - 1 <= columns[-1]):
            cols = None
        return Spectrum(columns, values, str(args.input), cols)
    band, band_src = band_rows(args, run)
    mode, _ = channel_mode(args, run)
    with open_camera(args, run) as cam:
        prompts.wait_enter(instruction)
        start = args.exposure or int(run.state["controls"]["exposure_time_absolute"])
        _, exposure, _log = find_exposure(cam, run, start, 4, rows=band, target=0.5)
        print(f"  recording {args.frames} frames at exposure {exposure} ...")
        frames = cam.grab(args.frames, rows=band)
        width = cam.width
    prompts.release("done")
    n = band[1] - band[0]
    values = band_spectrum(frames.bgr, (0, n), mode, frames.y).mean(axis=0)
    sat = saturated_any(frames.bgr).any(axis=0)
    columns = np.arange(values.size, dtype=np.float64)
    return Spectrum(
        columns,
        values,
        f"live, {args.frames} frames, exposure {exposure}, rows {band[0]}:{band[1]} "
        f"({band_src}), mode `{mode}`",
        cols,
        sat,
        mode,
        band,
        exposure,
        width,
    )


def features(
    spec: Spectrum, prominence: float, smooth_width: int, all_columns: bool = False
) -> list[Feature]:
    """Peaks and dips within the main spectrum (or every column), in column order, positions
    in frame columns."""
    if spec.cols is not None and not all_columns:
        offset = spec.columns[0]
        local = (int(spec.cols[0] - offset), int(spec.cols[1] - offset))
    else:
        local = None
    found = []
    for kind in ("peak", "dip"):
        for f in find_features(spec.values, kind, prominence, smooth_width, local):
            column = float(np.interp(f.column, np.arange(spec.columns.size), spec.columns))
            found.append(Feature(f.kind, column, f.value, f.prominence, f.fwhm))
    return sorted(found, key=lambda f: f.column)


def feature_rows(found: list[Feature]) -> list[tuple[object, ...]]:
    return [(i + 1, f.kind, f.column, f.value, f.prominence, f.fwhm) for i, f in enumerate(found)]


FEATURE_HEADER = ["#", "kind", "column", "value", "prominence", "FWHM (px)"]


def save_spectrum(run: Run, spec: Spectrum, smooth_width: int, name: str = "spectrum") -> None:
    run.write_csv(
        f"{name}.csv",
        ["column", "value", "smoothed"],
        zip(spec.columns, spec.values, smooth(spec.values, smooth_width), strict=True),
    )


def plot_features(run: Run, spec: Spectrum, found: list[Feature], name: str, title: str) -> None:
    strongest = sorted(found, key=lambda f: -f.prominence)[:MAX_LABELLED]
    numbered = {f: i + 1 for i, f in enumerate(found)}
    plots.lines(
        run.path(name),
        spec.columns,
        {"band spectrum": spec.values},
        title,
        "column (px)",
        "signal (DN)",
        vlines={f"#{numbered[f]} {f.kind} {f.column:.1f}": f.column for f in strongest},
    )


def run(args: argparse.Namespace, run: Run) -> Status:
    spec = acquire(args, run, LIGHT_SOURCES)
    found = features(spec, args.prominence, args.smooth, args.all_columns)
    save_spectrum(run, spec, args.smooth)
    run.write_csv(
        "peaks.csv",
        ["kind", "column", "value", "prominence", "fwhm_px"],
        [(f.kind, f.column, f.value, f.prominence, f.fwhm) for f in found],
    )
    plot_features(
        run,
        spec,
        found,
        "peaks.png",
        f"Band spectrum: peaks and dips (strongest {MAX_LABELLED} labelled)",
    )

    warnings = []
    if spec.saturated is not None and spec.saturated.any():
        warnings.append(
            f"{int(spec.saturated.sum())} saturated columns: peak tops there are flat and "
            "their positions uncertain"
        )
    if not found:
        warnings.append(
            f"no peaks or dips above {args.prominence * 100:g} % of the maximum: lower "
            "--prominence, average more frames, or use a light with lines"
        )
    status = Status.WARN if warnings else Status.INFO

    refs = [
        (r.key, r.nm, r.name, r.source, r.kind, "yes" if r.precise else "rough")
        for r in REFERENCE_LINES
    ]
    body = [
        f"Spectrum: {spec.source}; "
        + (
            f"features searched in columns {spec.cols[0]}:{spec.cols[1]} (main spectrum; "
            "`--all-columns` searches the whole width, e.g. for the second order)."
            if spec.cols and not args.all_columns
            else "whole width searched."
        ),
        f"Prominence >= {args.prominence * 100:g} % of the maximum, smoothing {args.smooth} px.",
        "",
        *md_table(FEATURE_HEADER, feature_rows(found)),
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        "![peaks](peaks.png)",
        "",
        "### Reference lines",
        "",
        "Assign some of these to the features above with `wavelength` (it asks for "
        "`#feature line`, e.g. `#3 D` or `#5 546.07`).",
        "",
        *md_table(["key", "nm", "line", "seen in", "kind", "precise"], refs),
    ]
    print(f"  {len(found)} features:")
    for row in feature_rows(found):
        print(
            "    #{} {:4s} column {:7.1f}  value {:8.1f}  prominence {:7.1f}  FWHM {:5.1f}".format(
                *row
            )
        )
    run.section(
        "peaks",
        TITLE,
        status,
        body,
        {
            "source": spec.source,
            "cols": spec.cols,
            "features": [f.to_dict() for f in found],
            "warnings": warnings,
        },
    )
    return status
