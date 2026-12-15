# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``channels``: compare channel modes R, G, B, gray, B+G+R sum and Y (YUYV luma).

Signal, noise and SNR per column along the spectrum from a steady recording, and a
recommendation for the red end (where R dominates: chlorophyll fluorescence lives at
670-730 nm). Summing B and G there mostly adds noise; the luma Y mixes channels with fixed
weights.
"""

import argparse

import numpy as np

from .. import plots, prompts
from ..analysis.band import CHANNEL_MODES, band_spectrum, full_scale
from ..analysis.saturation import saturated_any
from ..analysis.snr import (
    baseline_offset,
    best_red_mode,
    column_snr,
    mode_stats,
    red_end_columns,
    signal_columns,
)
from ..run import Run, Status, md_table
from ..session import STEADY_LIGHT, band_rows, find_exposure, open_camera, spectrum_cols

TITLE = "Channel modes"


def run(args: argparse.Namespace, run: Run) -> Status:
    band, band_src = band_rows(args, run)
    cols = spectrum_cols(run)
    n_rows = band[1] - band[0]
    with open_camera(args, run) as cam:
        prompts.wait_enter(STEADY_LIGHT)
        start = args.exposure or int(run.state["controls"]["exposure_time_absolute"])
        _, exposure, log = find_exposure(cam, run, start, 4, rows=band, target=0.4)
        print(f"  recording {args.frames} frames ...")
        frames = cam.grab(args.frames, rows=band)
    prompts.release("done: you can switch the light off")
    if args.save_raw:
        run.save_npz(
            "channels_frames.npz", bgr=frames.bgr, t=frames.t, rows=band, exposure=exposure
        )

    local = (0, n_rows)
    sat = saturated_any(frames.bgr).any(axis=0)
    profile = frames.bgr.astype(np.float64).mean(axis=(0, 1))  # (W, 3)
    modes = [m for m in CHANNEL_MODES if m != "Y" or frames.y is not None]
    spectra = {m: band_spectrum(frames.bgr, local, m, frames.y) for m in modes}
    sum_noise = float(np.median(spectra["sum"].std(axis=0, ddof=1)))
    mask = signal_columns(spectra["sum"].mean(axis=0), sat, 0.2, cols, noise=sum_noise)
    red = red_end_columns(profile, sat, cols)
    if not mask.any():
        run.section(
            "channels",
            TITLE,
            Status.FAIL,
            "No usable signal columns: is the light on and not saturating?",
            {"exposure": exposure, "exposure_search": log},
        )
        return Status.FAIL
    stats = [
        mode_stats(m, spectra[m], mask, red, full_scale(m, n_rows) if m != "Y" else 255.0 * n_rows)
        for m in modes
    ]
    best = best_red_mode(stats)

    warnings = []
    if not red.any():
        warnings.append(
            "no columns where R dominates: the red end is too dim with this "
            "light (a white phone screen has little red; try daylight or the torch "
            "on white paper)"
        )
    if frames.y is None:
        warnings.append("not a YUYV capture: mode Y not compared")
    if sat[mask.nonzero()[0].min() : mask.nonzero()[0].max() + 1].any():
        warnings.append(f"{int(sat.sum())} saturated columns excluded")
    status = Status.WARN if warnings else Status.PASS

    width = profile.shape[0]
    snr_cols = {}
    mean_cols = {}
    for m in modes:
        off = baseline_offset(spectra[m].mean(axis=0), mask)
        mean, _, snr = column_snr(spectra[m], off)
        snr_cols[m] = np.where(mask, snr, np.nan)
        mean_cols[m] = mean
    header = ["column", "red_end"] + [f"{k}_{m}" for m in modes for k in ("mean", "snr")]
    run.write_csv(
        "channels_columns.csv",
        header,
        [
            (j, int(red[j]), *(v for m in modes for v in (mean_cols[m][j], snr_cols[m][j])))
            for j in range(width)
        ],
    )
    red_idx = np.flatnonzero(red)
    span = (float(red_idx.min()), float(red_idx.max())) if red_idx.size else None
    xs = np.arange(width)
    plots.small_multiples(
        run.path("channels_signal.png"),
        xs,
        {m: mean_cols[m] for m in modes},
        f"Band spectrum per channel mode ({n_rows} rows; shaded: red end)",
        "column (px)",
        "signal (DN)",
        span=span,
    )
    plots.small_multiples(
        run.path("channels_snr.png"),
        xs,
        snr_cols,
        "SNR per column (single frames; shaded: red end)",
        "column (px)",
        "SNR",
        span=span,
        sharey=True,
    )

    if best is not None:
        run.recommend(
            "GAUDI_CHANNELS",
            best.mode,
            "channels",
            f"best median SNR at the red end ({best.snr_red:.1f})",
        )
    rows = [
        (
            s.mode,
            s.peak,
            f"{s.peak / s.full_scale * 100:.0f} %",
            s.noise,
            s.snr,
            s.snr_red,
            "**best (red end)**" if best is not None and s is best else "",
        )
        for s in stats
    ]
    body = [
        (
            f"Recommended channel mode for the red end: **`GAUDI_CHANNELS={best.mode}`** "
            f"(median red-end SNR {best.snr_red:.1f})."
            if best is not None
            else "**No recommendation**: no red-end columns."
        ),
        "",
        f"{len(frames)} frames at exposure {exposure} ({exposure / 10:g} ms), band rows "
        f"{band[0]}:{band[1]} ({band_src}); {int(mask.sum())} signal columns, "
        f"{int(red.sum())} red-end columns (R > G and R > B, R >= 20 % of its peak).",
        "",
        *md_table(
            ["mode", "peak (DN)", "of full scale", "noise (DN)", "SNR (all)", "SNR (red end)", ""],
            rows,
        ),
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        "![signal](channels_signal.png)",
        "![snr](channels_snr.png)",
        "",
        "`sum` is B+G+R, `gray` their mean (same SNR as sum), `Y` the YUYV luma "
        "(0.299 R + 0.587 G + 0.114 B, limited range). Where only R carries signal, adding "
        "G and B adds their noise but little signal.",
    ]
    print("  " + ", ".join(f"{s.mode}: SNR {s.snr:.1f} / red {s.snr_red:.1f}" for s in stats))
    run.section(
        "channels",
        TITLE,
        status,
        body,
        {
            "exposure": exposure,
            "modes": [s.to_dict() for s in stats],
            "recommended": best.mode if best else None,
            "red_columns": int(red.sum()),
            "warnings": warnings,
        },
    )
    return status
