# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``wavelength``: assign known wavelengths to spectrum features and fit a PROVISIONAL
pixel -> nm calibration (the ``planktosense_analysis`` calibration file the frame source
loads).

Points come from ``--points PIXEL:NM,...`` (or a ``wavelength_points.csv``), else
interactively: the features of the spectrum are listed and you type ``#feature line`` (e.g.
``#3 D`` or ``#5 546.07``) or ``pixel nm``. 2 points give a straight line; more give a
polynomial of degree min(--degree, 3, n - 2), lowered until monotonic over the sensor. Pixel =
full-frame column, not flipped. PROVISIONAL: a few hand-assigned lines, with no check against
a certified source.
"""

import argparse
import csv
from pathlib import Path

import numpy as np

from .. import plots, prompts
from ..analysis.peaks import REFERENCE_BY_KEY, Feature
from ..analysis.wavelength import (
    REQUIRED_RANGE_NM,
    Point,
    covers,
    fit_points,
    nm_at,
    nm_per_px,
    parse_nm,
    parse_points,
    pixel_of,
    residuals,
)
from ..run import Run, Status, md_table
from .peaks import FEATURE_HEADER, LIGHT_SOURCES, acquire, feature_rows, features, save_spectrum

TITLE = "Wavelength calibration (PROVISIONAL)"
MAX_RMS_NM = 2.0
MIN_POINTS = 4


def read_points_csv(path: Path) -> list[Point]:
    """``wavelength_points.csv``: columns ``pixel,nm[,label]`` with a header."""
    points = []
    with Path(path).open(newline="") as f:
        for row in csv.DictReader(f):
            points.append(Point(float(row["pixel"]), float(row["nm"]), row.get("label") or ""))
    return points


def parse_entry(text: str, found: list[Feature]) -> Point:
    """``#K NM`` (feature K of the list) or ``PIXEL NM``; NM may be a line key."""
    parts = text.replace(":", " ").split()
    if len(parts) != 2:
        raise ValueError("type `#feature line` or `pixel nm`, e.g. `#3 D` or `512.4 589.3`")
    where, what = parts
    if where.startswith("#"):
        k = int(where[1:])
        if not 1 <= k <= len(found):
            raise ValueError(f"no feature #{k} (1..{len(found)})")
        pixel = found[k - 1].column
        tag = f"#{k} {found[k - 1].kind}"
    else:
        pixel = float(where)
        tag = "pixel"
    nm, label = parse_nm(what)
    return Point(pixel, nm, f"{label or f'{nm:g} nm'} ({tag})")


def ask_points(found: list[Feature]) -> list[Point]:
    print("  Assign wavelengths: `#feature line` or `pixel nm`, one per line; empty line ends.")
    print("  Line keys: " + ", ".join(f"{r.key}={r.nm:g}" for r in REFERENCE_BY_KEY.values()))
    points: list[Point] = []
    while True:
        text = prompts.ask(f"  point {len(points) + 1}")
        if not text:
            return points
        if text.lower() in ("u", "undo"):
            if points:
                print(f"    removed {points.pop()}")
            continue
        try:
            points.append(parse_entry(text, found))
            p = points[-1]
            print(f"    column {p.pixel:.2f} = {p.nm:g} nm  {p.label}")
        except ValueError as e:
            print(f"    {e}")


def run(args: argparse.Namespace, run: Run) -> Status:
    spec = acquire(args, run, LIGHT_SOURCES)
    found = features(spec, args.prominence, args.smooth, args.all_columns)
    save_spectrum(run, spec, args.smooth)
    if args.points:
        given = Path(args.points)
        points = read_points_csv(given) if given.is_file() else parse_points(args.points)
        source_note = f"--points {args.points}"
    else:
        print(f"  {len(found)} features:")
        for row in feature_rows(found):
            print(
                "    #{} {:4s} column {:7.1f}  value {:8.1f}  prominence {:7.1f}".format(*row[:5])
            )
        points = ask_points(found)
        source_note = "assigned interactively"
    n_pixels = spec.width or int(np.max(spec.columns)) + 1
    version = args.cal_version or f"gaudi-provisional-{run.dir.name}"
    used = [p.label or f"{p.nm:g} nm" for p in points]

    try:
        cal, degree = fit_points(
            points,
            n_pixels,
            version,
            args.degree,
            source=f"Gaudi tests: {', '.join(used)}",
            notes=f"PROVISIONAL: {len(points)} hand-assigned lines ({source_note}); "
            f"spectrum {spec.source}",
        )
    except ValueError as e:
        run.write_csv(
            "wavelength_points.csv",
            ["pixel", "nm", "label"],
            [(p.pixel, p.nm, p.label) for p in points],
        )
        run.section(
            "wavelength",
            TITLE,
            Status.FAIL,
            [
                f"**No calibration**: {e}.",
                "",
                f"{len(points)} points given. Two or more are needed (four or more for a "
                "cubic with a residual).",
                "",
                *md_table(FEATURE_HEADER, feature_rows(found)),
            ],
            {"points": [vars(p) for p in points], "error": str(e)},
        )
        return Status.FAIL

    res = residuals(cal, points)
    run.write_csv(
        "wavelength_points.csv",
        ["pixel", "nm", "label", "residual_nm"],
        [(p.pixel, p.nm, p.label, r) for p, r in zip(points, res, strict=True)],
    )
    cal_path = run.path("wavelength_calibration.json")
    cal.save(cal_path)

    cols = spec.cols or (0, n_pixels)
    mid = (cols[0] + cols[1] - 1) / 2
    lo_nm, hi_nm = nm_at(cal, cols[0]), nm_at(cal, cols[1] - 1)
    sensor = (nm_at(cal, 0), nm_at(cal, n_pixels - 1))
    dispersion = nm_per_px(cal, mid)
    req_px = [pixel_of(cal, nm) for nm in REQUIRED_RANGE_NM]
    pmin, pmax = min(p.pixel for p in points), max(p.pixel for p in points)

    warnings = []
    if len(points) < MIN_POINTS:
        warnings.append(
            f"only {len(points)} points: "
            + ("a straight line, no residual" if len(points) == 2 else f"degree {degree}")
            + f"; use >= {MIN_POINTS} lines spread over the spectrum"
        )
    rough = [p.label for p in points if _is_rough(p)]
    if rough:
        warnings.append(
            "broad features used (" + ", ".join(rough) + "): accurate to ~10 nm at best"
        )
    if cal.rms_residual_nm is not None and cal.rms_residual_nm > MAX_RMS_NM:
        warnings.append(
            f"RMS residual {cal.rms_residual_nm:.2f} nm > {MAX_RMS_NM:g} nm: a wrong "
            "assignment? Check the points with the largest residuals"
        )
    if not covers(cal, cols, REQUIRED_RANGE_NM):
        warnings.append(
            f"the {'main spectrum' if spec.cols else 'sensor'} ({min(lo_nm, hi_nm):.0f}-"
            f"{max(lo_nm, hi_nm):.0f} nm) does not cover {REQUIRED_RANGE_NM[0]:g}-"
            f"{REQUIRED_RANGE_NM[1]:g} nm (chlorophyll fluorescence)"
        )
    outside = [
        nm
        for nm, px in zip(REQUIRED_RANGE_NM, req_px, strict=True)
        if px is not None and not pmin <= px <= pmax
    ]
    if outside:
        warnings.append(
            "extrapolated beyond the outermost point at "
            + ", ".join(f"{nm:g} nm" for nm in outside)
            + ": add a red line (C 656, B 687, Eu 612) to pin the red end"
        )
    orient = run.lookup("orientation")
    if orient is not None and orient[0] in ("blue left", "blue right"):
        expect_up = orient[0] == "blue left"
        if cal.ascending != expect_up:
            warnings.append(
                f"wavelength {'rises' if cal.ascending else 'falls'} with the column but "
                f"`locate` found {orient[0]} ({orient[1]}): an assignment is probably reversed"
            )
    status = Status.WARN if warnings else Status.PASS

    x = np.arange(n_pixels, dtype=np.float64)
    plots.calibration(
        run.path("wavelength_fit.png"),
        x,
        cal.wavelengths(),
        [(p.pixel, p.nm, f"{p.nm:g}") for p in points],
        f"Pixel -> wavelength (degree {degree}, PROVISIONAL)",
        "column (px)",
        "wavelength (nm)",
        span=(cols[0], cols[1] - 1) if spec.cols else None,
    )
    wl = np.asarray([nm_at(cal, c) for c in spec.columns])
    keep = (spec.columns >= cols[0]) & (spec.columns < cols[1])
    plots.lines(
        run.path("wavelength_spectrum.png"),
        wl[keep],
        {"band spectrum": spec.values[keep]},
        "Band spectrum on the provisional wavelength scale",
        "wavelength (nm)",
        "signal (DN)",
        vlines={f"{p.nm:g}": p.nm for p in points},
    )
    run.recommend(
        "wavelength_calibration",
        f"{run.dir.name}/wavelength_calibration.json",
        "wavelength",
        f"PROVISIONAL, {len(points)} lines, degree {degree}"
        + (f", RMS {cal.rms_residual_nm:.2f} nm" if cal.rms_residual_nm is not None else ""),
    )

    body = [
        f"**PROVISIONAL** calibration `{version}` -> `wavelength_calibration.json`: "
        f"{len(points)} points, degree {degree}, RMS residual "
        + (f"{cal.rms_residual_nm:.2f} nm" if cal.rms_residual_nm is not None else "n/a (2 points)")
        + ".",
        "",
        f"- Spectrum: {spec.source}.",
        f"- Dispersion at column {mid:.0f}: {abs(dispersion):.3f} nm/px "
        f"({'rising' if dispersion > 0 else 'falling'} with the column).",
        f"- Main spectrum columns {cols[0]}:{cols[1]}: {lo_nm:.1f} -> {hi_nm:.1f} nm; whole "
        f"sensor (0..{n_pixels - 1}): {sensor[0]:.1f} -> {sensor[1]:.1f} nm.",
        f"- {REQUIRED_RANGE_NM[0]:g}-{REQUIRED_RANGE_NM[1]:g} nm at columns "
        + " - ".join(f"{p:.0f}" if p is not None else "off sensor" for p in req_px)
        + (" (inside the main spectrum)." if covers(cal, cols, REQUIRED_RANGE_NM) else "."),
        f"- Coefficients (nm = c0 + c1 p + ...): {', '.join(f'{c:.6g}' for c in cal.coefficients)}",
        "",
        *md_table(
            ["column", "nm", "line", "residual (nm)"],
            [(p.pixel, p.nm, p.label, r) for p, r in zip(points, res, strict=True)],
        ),
        "",
        *[f"**WARN**: {w}" for w in warnings],
        "",
        "![fit](wavelength_fit.png)",
        "![spectrum](wavelength_spectrum.png)",
        "",
        "Provisional: hand-assigned lines from a hobby light source. Replace it with a fit to a "
        "calibration lamp (Hg-Ar) before quantitative use.",
    ]
    print(
        f"  degree {degree}, RMS "
        + (f"{cal.rms_residual_nm:.2f} nm" if cal.rms_residual_nm is not None else "n/a")
        + f", {abs(dispersion):.3f} nm/px, columns {cols[0]}:{cols[1]} = {lo_nm:.0f}-{hi_nm:.0f} nm"
    )
    run.section(
        "wavelength",
        TITLE,
        status,
        body,
        {
            "version": version,
            "degree": degree,
            "rms_residual_nm": cal.rms_residual_nm,
            "coefficients": list(cal.coefficients),
            "n_pixels": n_pixels,
            "points": [{**vars(p), "residual_nm": r} for p, r in zip(points, res, strict=True)],
            "dispersion_nm_per_px": dispersion,
            "main_spectrum_nm": [lo_nm, hi_nm],
            "sensor_nm": list(sensor),
            "required_range_columns": req_px,
            "warnings": warnings,
        },
    )
    return status


def _is_rough(p: Point) -> bool:
    return any(not r.precise and abs(r.nm - p.nm) < 1e-6 for r in REFERENCE_BY_KEY.values())
