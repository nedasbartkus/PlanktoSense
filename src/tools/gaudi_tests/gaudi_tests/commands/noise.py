# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``noise``: SNR of the band spectrum against band height and frames averaged (steady light).

Records ``--frames`` frames (rows around the band only) at a fixed, unsaturated exposure.
SNR against rows: 1, 5, 10, 20, 40 rows centred on the band, single frames. SNR against
averaging: n-frame means of the recommended row count over non-overlapping blocks.
Noise is frame-to-frame (successive differences / sqrt 2), so a slowly drifting light does
not count as camera noise; the drift is reported separately. Recommends the most rows within
5 % of the best SNR (robust to a small vertical shift), and the n_average with the best measured
SNR (fewest frames within 5 %; beyond it slow wander or fixed-pattern noise dominates).
"""

import argparse

import numpy as np

from .. import plots, prompts
from ..analysis.band import band_spectrum, centered_rows, full_scale
from ..analysis.saturation import saturated_any
from ..analysis.snr import (
    baseline_offset,
    block_average,
    column_snr,
    drift_fraction,
    median_snr,
    recommend_average,
    recommend_rows,
    signal_columns,
    snr_vs_average,
)
from ..run import Run, Status, md_table
from ..session import (
    STEADY_LIGHT,
    band_rows,
    channel_mode,
    find_exposure,
    open_camera,
    rows_window,
    spectrum_cols,
)

TITLE = "Noise: SNR vs rows and averaging"
MIN_BLOCKS = 8
MIN_SIGNAL_COLUMNS = 20
#: Below this fraction of full scale the light is too dim to recommend anything.
MIN_SIGNAL_FRACTION = 0.02
#: Slow light change (std / signal) above which the report warns.
DRIFT_WARN = 0.01


def run(args: argparse.Namespace, run: Run) -> Status:
    band, band_src = band_rows(args, run)
    mode, mode_src = channel_mode(args, run)
    cols = spectrum_cols(run)
    counts = sorted(set(args.row_counts))
    with open_camera(args, run) as cam:
        height = cam.height
        window = rows_window(band, counts, height)
        prompts.wait_enter(STEADY_LIGHT)
        start = args.exposure or int(run.state["controls"]["exposure_time_absolute"])
        _, exposure, log = find_exposure(cam, run, start, 4, rows=window, target=0.4)
        print(f"  recording {args.frames} frames (~{args.frames / max(cam.fps, 1):.0f} s) ...")
        frames = cam.grab(args.frames, rows=window)
    prompts.release("done: you can switch the light off")
    if args.save_raw:
        run.save_npz(
            "noise_frames.npz",
            bgr=frames.bgr,
            y=frames.y if frames.y is not None else np.zeros(0),
            t=frames.t,
            rows=window,
            exposure=exposure,
        )

    sat_cols = saturated_any(frames.bgr).any(axis=0)
    local = {n: tuple(np.subtract(centered_rows(band, n, height), window[0])) for n in counts}
    spectra = {n: band_spectrum(frames.bgr, local[n], mode, frames.y) for n in counts}
    widest = spectra[counts[-1]].mean(axis=0)
    widest_noise = float(np.median(spectra[counts[-1]].std(axis=0, ddof=1)))
    mask = signal_columns(widest, sat_cols, 0.2, cols, noise=widest_noise)
    if mask.sum() < MIN_SIGNAL_COLUMNS:
        run.section(
            "noise",
            TITLE,
            Status.FAIL,
            [
                f"Only {int(mask.sum())} usable signal columns (bright, unsaturated"
                f"{', inside the spectrum' if cols else ''}). Is the light on and steady?",
                "",
                *[f"- {x}" for x in log],
            ],
            {"exposure": exposure, "exposure_search": log},
        )
        return Status.FAIL

    offsets = {n: baseline_offset(spectra[n].mean(axis=0), mask) for n in counts}
    snr_rows = {n: median_snr(spectra[n], mask, offsets[n]) for n in counts}
    n_rows = recommend_rows(snr_rows)
    best = spectra[n_rows]
    points = snr_vs_average(best, sorted(set(args.averages)), mask, offsets[n_rows])
    n_avg = recommend_average(points)
    drift = drift_fraction(best, mask, offsets[n_rows])
    rows_rec = centered_rows(band, n_rows, height)
    fps = frames.fps

    warnings = []
    if sat_cols[cols[0] : cols[1]].any() if cols else sat_cols.any():
        warnings.append(
            f"{int(sat_cols.sum())} columns saturated somewhere in the window "
            "(excluded); dim the light a little"
        )
    if points and points[-1].blocks < MIN_BLOCKS:
        warnings.append(
            f"only {points[-1].blocks} blocks for n = {points[-1].n}: record more "
            f"frames (--frames {MIN_BLOCKS * points[-1].n}) for a firm answer"
        )
    peak = float((best.mean(axis=0)[mask] - offsets[n_rows]).max())
    if peak < MIN_SIGNAL_FRACTION * full_scale(mode, n_rows):
        run.section(
            "noise",
            TITLE,
            Status.FAIL,
            [
                f"**The light is too dim**: the brightest column is {peak:.1f} DN above the "
                f"background, below {MIN_SIGNAL_FRACTION * 100:g} % of full scale "
                f"({full_scale(mode, n_rows):g} for {n_rows} rows, `{mode}`) even at exposure "
                f"{exposure} ({exposure / 10:g} ms). No recommendation is made from this. Use a "
                "brighter steady light (torch on white paper; check it with `light`).",
                "",
                "Exposure search:",
                "",
                *[f"- {x}" for x in log],
            ],
            {"exposure": exposure, "exposure_search": log, "peak": peak},
        )
        return Status.FAIL
    if drift > DRIFT_WARN:
        warnings.append(
            f"the light changed by {drift * 100:.1f} % (std) during the recording: steady the "
            "light (propped up, not held); the drift is not counted as noise"
        )
    if peak < 0.1 * full_scale(mode, n_rows):
        warnings.append("the signal is below 10 % of full scale: SNR is pessimistic")
    status = Status.WARN if warnings else Status.PASS

    run.write_csv(
        "noise_rows.csv",
        ["n_rows", "rows", "snr"],
        [(n, f"{a}:{b}", snr_rows[n]) for n in counts for a, b in [centered_rows(band, n, height)]],
    )
    run.write_csv(
        "noise_average.csv",
        ["n_average", "blocks", "snr", "ideal_sqrt_n"],
        [(p.n, p.blocks, p.snr, p.ideal) for p in points],
    )
    m1, s1, snr1 = column_snr(best, offsets[n_rows])
    col_series = {"1 frame": np.where(mask, snr1, np.nan)}
    if best.shape[0] // n_avg >= 2 and n_avg > 1:
        _, _, snr_n = column_snr(block_average(best, n_avg), offsets[n_rows])
        col_series[f"mean of {n_avg}"] = np.where(mask, snr_n, np.nan)
    width = best.shape[1]
    run.write_csv(
        "noise_columns.csv",
        ["column", "mean", "std", "snr_1_frame", "signal_column"],
        [(j, m1[j], s1[j], snr1[j], int(mask[j])) for j in range(width)],
    )
    plots.lines(
        run.path("noise_rows.png"),
        counts,
        {"SNR": [snr_rows[n] for n in counts]},
        f"Single-frame SNR vs rows summed ({mode})",
        "rows (centred on the band)",
        "median SNR over signal columns",
        markers=True,
        vlines={"chosen": n_rows},
    )
    if points:
        plots.lines(
            run.path("noise_average.png"),
            [p.n for p in points],
            {"measured": [p.snr for p in points], "ideal sqrt(n)": [p.ideal for p in points]},
            f"SNR vs frames averaged ({n_rows} rows, {mode})",
            "frames averaged",
            "median SNR",
            markers=True,
            logx=True,
            logy=True,
        )
    plots.lines(
        run.path("noise_columns.png"),
        np.arange(width),
        col_series,
        f"SNR per column ({n_rows} rows, {mode})",
        "column (px)",
        "SNR",
    )

    run.recommend("n_rows", n_rows, "noise", f"rows {rows_rec[0]}:{rows_rec[1]}")
    run.recommend(
        "GAUDI_ROWS",
        f"{rows_rec[0]}:{rows_rec[1]}",
        "noise",
        f"{n_rows} rows centred on the band {band[0]}:{band[1]}",
    )
    run.recommend(
        "n_average",
        n_avg,
        "noise",
        f"{n_avg / fps:.1f} s per averaged spectrum at {fps:.1f} fps" if fps else "",
    )
    body = [
        f"Recommended: **{n_rows} rows** (`GAUDI_ROWS={rows_rec[0]}:{rows_rec[1]}`) and "
        f"**n_average = {n_avg}** ({n_avg / fps:.1f} s per spectrum at {fps:.1f} fps).",
        "",
        f"{len(frames)} frames at exposure {exposure} ({exposure / 10:g} ms), channel mode "
        f"`{mode}` ({mode_src}), band {band[0]}:{band[1]} ({band_src}). SNR = (mean - offset) / "
        "frame-to-frame noise per column (std of successive differences / sqrt 2: slow light "
        f"drift cancels), median over {int(mask.sum())} signal columns (>= 20 % of "
        "the peak, never saturated"
        + (f", inside columns {cols[0]}:{cols[1]}" if cols else "")
        + ").",
        "",
        f"Slow change of the light during the recording: {drift * 100:.2f} % (std, not "
        "counted as noise).",
        "",
        "### SNR vs rows (single frames)",
        "",
        *md_table(
            ["rows", "row range", "SNR"],
            [(n, "{}:{}".format(*centered_rows(band, n, height)), snr_rows[n]) for n in counts],
        ),
        "",
        "### SNR vs frames averaged",
        "",
        *md_table(
            ["n_average", "blocks", "SNR", "ideal SNR(1) x sqrt(n)", "efficiency"],
            [(p.n, p.blocks, p.snr, p.ideal, f"{p.snr / p.ideal * 100:.0f} %") for p in points],
        ),
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        "![rows](noise_rows.png)",
        "![average](noise_average.png)",
        "![columns](noise_columns.png)",
        "",
        "n_average = the fewest frames within 5 % of the best measured SNR. Where the "
        "efficiency drops, slow changes (light or camera wander) or fixed-pattern noise "
        "dominate; a phone light wanders, so with a stable lamp longer averages may pay off.",
    ]
    print(
        f"  SNR vs rows { ({n: round(v, 1) for n, v in snr_rows.items()}) }; "
        f"n_rows {n_rows}, n_average {n_avg}"
    )
    run.section(
        "noise",
        TITLE,
        status,
        body,
        {
            "exposure": exposure,
            "exposure_search": log,
            "mode": mode,
            "window": window,
            "snr_vs_rows": snr_rows,
            "snr_vs_average": [vars(p) for p in points],
            "n_rows": n_rows,
            "n_average": n_avg,
            "signal_columns": int(mask.sum()),
            "drift_fraction": drift,
            "fps": fps,
            "warnings": warnings,
        },
    )
    return status
