# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``locate``: where the spectrum is on the sensor (phone flashlight into the fiber).

Saves the full frame and its row/column profiles, finds the band rows (``GAUDI_ROWS``), the
orientation (blue end left or right, from the B and R channel centroids) and the horizontal
extent of the spectrum.
"""

import argparse

import cv2
import numpy as np

from .. import plots, prompts
from ..analysis.band import (
    col_profile,
    detect_band,
    extent,
    orientation,
    regions,
    row_profile,
)
from ..analysis.saturation import saturated_fraction
from ..run import Run, Status
from ..session import find_exposure, open_camera

TITLE = "Locate the spectrum"


def assess(
    band: tuple[int, int],
    height: int,
    width: int,
    span: tuple[int, int],
    blue_end: str,
    saturated: float,
) -> tuple[Status, list[str]]:
    """Plausibility checks on a detected band; returns the status and the warnings."""
    warnings: list[str] = []
    if band[0] == 0 or band[1] == height:
        warnings.append(
            "the band touches the top or bottom edge of the frame: it may be cut "
            "off (check the fiber/camera alignment)"
        )
    band_h, span_w = band[1] - band[0], span[1] - span[0]
    if band_h > height / 3:
        warnings.append(
            f"the band is {band_h} rows tall (more than a third of the frame): "
            "is the light really dispersed into a stripe?"
        )
    if band_h > span_w:
        warnings.append(
            "the band is taller than it is wide: the spectrum may run vertically "
            "(rotate the camera so it runs along the rows)"
        )
    if span[0] == 0 or span[1] == width:
        warnings.append(
            "the spectrum reaches the left or right edge: part of it may fall off the sensor"
        )
    if blue_end == "unknown":
        warnings.append(
            "orientation unclear: the B and R centroids are too close (a grey image, e.g. "
            "`saturation` = 0, carries no colour; an earlier orientation is kept, else "
            "`peaks` / `wavelength` settle it)"
        )
    if saturated > 0:
        warnings.append(
            f"{saturated * 100:.2f} % of the band pixels are saturated even at "
            "the shortest exposure: centroids are biased (dim the light)"
        )
    return (Status.WARN if warnings else Status.PASS), warnings


def run(args: argparse.Namespace, run: Run) -> Status:
    with open_camera(args, run) as cam:
        prompts.wait_enter(
            "Point the phone torch at white paper a few cm from the fiber (propped up, as for "
            "`light`); the exposure is searched automatically"
        )
        start = args.exposure or int(run.state["controls"]["exposure_time_absolute"])
        frames, exposure, log = find_exposure(cam, run, start, args.frames)
    prompts.release("done: you can switch the light off")
    for line in log:
        print("  " + line)
    mean = frames.bgr.astype(np.float64).mean(axis=0)
    h, w = mean.shape[:2]
    cv2.imwrite(str(run.path("locate_frame.png")), np.rint(mean).astype(np.uint8))
    if args.save_raw:
        run.save_npz("locate_frames.npz", bgr=frames.bgr, t=frames.t, exposure=exposure)

    rows_p = row_profile(mean)
    per_row = mean.mean(axis=1)  # (H, 3)
    run.write_csv(
        "locate_rows.csv",
        ["row", "B", "G", "R", "sum"],
        [(i, *per_row[i], rows_p[i]) for i in range(h)],
    )
    plots.lines(
        run.path("locate_rows.png"),
        np.arange(h),
        {"B+G+R": rows_p},
        "Row profile (mean over all columns)",
        "row",
        "mean intensity (DN, B+G+R)",
    )
    common = {"exposure": exposure, "exposure_search": log}
    try:
        band = detect_band(rows_p, args.threshold)
    except ValueError as e:
        plots.image(
            run.path("locate_frame_annotated.png"),
            np.rint(mean).astype(np.uint8),
            "Mean frame (no band found)",
        )
        run.section(
            "locate",
            TITLE,
            Status.FAIL,
            [
                f"**No spectrum band found** ({e}). Is the flashlight aimed into the fiber and the "
                "fiber seated in the spectrometer?",
                "",
                "![frame](locate_frame_annotated.png)",
            ],
            common,
        )
        return Status.FAIL

    cols = col_profile(mean, band)
    per_col = mean[band[0] : band[1]].mean(axis=0)  # (W, 3)
    span = extent(cols)
    others = [r for r in regions(cols) if r != span]
    orient = orientation(mean, band, cols=span)
    sat = saturated_fraction(frames.bgr, band)
    status, warnings = assess(band, h, w, span, orient.blue_end, sat)

    run.write_csv(
        "locate_cols.csv",
        ["column", "B", "G", "R", "sum"],
        [(j, *per_col[j], cols[j]) for j in range(w)],
    )
    plots.lines(
        run.path("locate_cols.png"),
        np.arange(w),
        {"B": per_col[:, 0], "G": per_col[:, 1], "R": per_col[:, 2]},
        f"Column profile within rows {band[0]}:{band[1]}",
        "column (px)",
        "mean intensity (DN)",
        vlines={"B centroid": orient.centroid_b, "R centroid": orient.centroid_r},
    )
    plots.image(
        run.path("locate_frame_annotated.png"),
        np.rint(mean).astype(np.uint8),
        f"Mean of {len(frames)} frames, exposure {exposure / 10:g} ms",
        hspans={f"band {band[0]}:{band[1]}": band},
    )

    rows_text = f"{band[0]}:{band[1]}"
    run.recommend(
        "GAUDI_ROWS",
        rows_text,
        "locate",
        f"{band[1] - band[0]} rows above {args.threshold:g} of the peak",
    )
    if orient.blue_end != "unknown":
        run.recommend(
            "orientation",
            f"blue {orient.blue_end}",
            "locate",
            f"R-B centroid separation {orient.separation:+.0f} px",
        )
    run.recommend(
        "spectrum_extent",
        f"{span[0]}:{span[1]}",
        "locate",
        f"{span[1] - span[0]} px above 10 % of the peak",
    )

    body = [
        f"Frame {w}x{h}, mean of {len(frames)} frames at exposure {exposure} "
        f"({exposure / 10:g} ms; found by the tool's own step search, logged below).",
        "",
        f"- Band rows: **`GAUDI_ROWS={rows_text}`** ({band[1] - band[0]} rows; rows above "
        f"{args.threshold:g} of the way from background to the peak row).",
        f"- Orientation: **blue end {orient.blue_end}** (B centroid {orient.centroid_b:.0f} px, "
        f"R centroid {orient.centroid_r:.0f} px).",
        f"- Horizontal extent: columns {span[0]}:{span[1]} ({span[1] - span[0]} px above 10 % "
        "of the peak).",
        f"- Saturated pixels in the band (any channel = 255): {sat * 100:.3f} %.",
        *(
            [
                f"- Other bright regions (not part of the main spectrum; a second diffraction "
                f"order shows up like this): columns "
                f"{', '.join(f'{a}:{b}' for a, b in others)}."
            ]
            if others
            else []
        ),
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        "Exposure search:",
        "",
        *[f"- {x}" for x in log],
        "",
        "![frame](locate_frame_annotated.png)",
        "![rows](locate_rows.png)",
        "![columns](locate_cols.png)",
        "",
        "The unannotated mean frame is `locate_frame.png`; profiles are in `locate_rows.csv` "
        "and `locate_cols.csv`.",
    ]
    print(f"  band rows {rows_text}, blue end {orient.blue_end}, columns {span[0]}:{span[1]}")
    run.section(
        "locate",
        TITLE,
        status,
        body,
        {
            **common,
            "rows": band,
            "orientation": orient.to_dict(),
            "extent": span,
            "saturated_fraction": sat,
            "other_regions": others,
            "warnings": warnings,
            "frame_size": [w, h],
        },
    )
    return status
