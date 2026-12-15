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
    clipped_at_zero,
    column_snr,
    mode_stats,
    red_end_columns,
    signal_columns,
)
from ..run import Run, Status, md_table
from ..session import STEADY_LIGHT, band_rows, find_exposure, open_camera, spectrum_cols

TITLE = "Channel modes"
#: Below this fraction of full scale the light is too dim to recommend anything.
MIN_SIGNAL_FRACTION = 0.02
#: A channel mode is only recommended if the red end reaches this median SNR.
MIN_RED_SNR = 10.0
#: Warn when a channel sits at 0 in this fraction of the lit columns.
CLIPPED_WARN = 0.1
#: R, G and B within this many DN in every lit column: a grey image (saturation 0).
GREY_TOLERANCE = 1.5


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
    by_mode = {s.mode: s for s in stats}
    if by_mode["sum"].peak < MIN_SIGNAL_FRACTION * by_mode["sum"].full_scale:
        run.section(
            "channels",
            TITLE,
            Status.FAIL,
            [
                f"**The light is too dim**: the B+G+R band spectrum peaks {by_mode['sum'].peak:.1f} "
                f"DN above the background (< {MIN_SIGNAL_FRACTION * 100:g} % of full scale) at "
                f"exposure {exposure} ({exposure / 10:g} ms). No recommendation is made from this. "
                "Use the torch on white paper (check it with `light`).",
                "",
                "Exposure search:",
                "",
                *[f"- {x}" for x in log],
            ],
            {"exposure": exposure, "exposure_search": log},
        )
        return Status.FAIL

    warnings = []
    lit = profile.max(axis=1) >= 20
    grey = bool(lit.any()) and float(np.ptp(profile[lit], axis=1).max()) <= GREY_TOLERANCE
    if grey:
        # R = G = B (saturation 0): no colour to choose from; Y is the camera's own luma,
        # without the YUV -> BGR round trip
        best = by_mode.get("Y", by_mode["gray"])
    elif best is not None and best.snr_red < MIN_RED_SNR:
        warnings.append(
            f"the red end is too weak to choose a mode (best SNR {best.snr_red:.1f} "
            f"< {MIN_RED_SNR:g}): no recommendation; use a light with more red"
        )
        best = None
    clipped = clipped_at_zero(profile, cols)
    worst = max(clipped.values())
    if worst >= CLIPPED_WARN:
        sat_ctl = run.state.get("controls", {}).get("saturation")
        warnings.append(
            "the camera clips the weaker channels at 0 in the lit columns ("
            + ", ".join(f"{c} {v * 100:.0f} %" for c, v in clipped.items())
            + "): its colour processing"
            + (f" (`saturation` = {sat_ctl})" if sat_ctl is not None else "")
            + " pushes them below black, so they are not linear there and their dark level "
            "cannot be subtracted. Re-run `controls` (it sets saturation 0: R = G = B = "
            "luma) and repeat, or use mode Y"
        )
    if not red.any() and not grey:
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
            f"grey image: camera luma, SNR {best.snr:.1f}"
            if grey
            else f"best median SNR at the red end ({best.snr_red:.1f})",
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
            (
                f"Grey image (R = G = B, e.g. `saturation` = 0): **`GAUDI_CHANNELS="
                f"{best.mode}`** (median SNR {best.snr:.1f}; no colour to choose from)."
                if grey
                else f"Recommended channel mode for the red end: **`GAUDI_CHANNELS="
                f"{best.mode}`** (median red-end SNR {best.snr_red:.1f})."
            )
            if best is not None
            else "**No recommendation**: "
            + (
                "no red-end columns."
                if not red.any()
                else "the red end is too weak (see the warnings)."
            )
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
            "clipped_at_zero": clipped,
            "grey": grey,
            "warnings": warnings,
        },
    )
    return status
