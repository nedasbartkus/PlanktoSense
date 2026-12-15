# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``drift``: band spectrum every ``--interval`` s for ``--duration`` min, light and camera
untouched; dark frames before and after.

Reports the drift of the band integral (dark-subtracted, main spectrum columns), of the dark
level (before vs after, and an off-band row stripe watched during the run), and of the
spectrum centroid (a sideways shift would move the wavelength calibration). The light source
(phone torch) may drift too: this measures light + camera together.
"""

import argparse
import time

import numpy as np

from .. import plots, prompts
from ..analysis.band import band_spectrum, full_scale, off_band_rows
from ..analysis.drift import centroid, drift_stats, schedule
from ..camera import Camera
from ..run import Run, Status, md_table
from ..session import STEADY_LIGHT, band_rows, channel_mode, open_camera, spectrum_cols

TITLE = "Drift"
#: Sleep between points (a module attribute so tests can skip the waiting).
sleep_fn = time.sleep
INTEGRAL_LIMIT_PCT = 2.0
DARK_LIMIT_DN = 1.0
CENTROID_LIMIT_PX = 1.0
#: Below this fraction of full scale (dark-subtracted peak) the light is too dim to judge.
MIN_SIGNAL_FRACTION = 0.02


def capture(
    cam: Camera, band: tuple[int, int], off: tuple[int, int], mode: str, frames: int
) -> tuple[np.ndarray, float, float]:
    """Mean band spectrum, mean off-band level (DN per pixel), capture time."""
    f = cam.grab(frames)
    spec = band_spectrum(f.bgr, band, mode, f.y).mean(axis=0)
    return spec, float(f.bgr[:, off[0] : off[1]].mean()), float(f.t.mean())


def run(args: argparse.Namespace, run: Run) -> Status:
    band, band_src = band_rows(args, run)
    mode, _ = channel_mode(args, run)
    cols = spectrum_cols(run)
    times = schedule(args.duration, args.interval)
    spectra, offband, t_pts = [], [], []
    with open_camera(args, run) as cam:
        off = off_band_rows(band, cam.height)
        c0, c1 = cols if cols is not None else (0, cam.width)
        prompts.wait_enter("Cover the fiber input completely (dark frames BEFORE the run)")
        dark_before, off_dark_before, _ = capture(cam, band, off, mode, args.frames)
        prompts.release("done: uncover the fiber")
        prompts.wait_enter(
            f"{STEADY_LIGHT}. Then leave everything untouched for "
            f"{args.duration:g} min ({len(times)} points); Ctrl-C ends early"
        )
        t0 = time.monotonic()
        try:
            for k, target in enumerate(times):
                wait = t0 + target - time.monotonic()
                if wait > 0:
                    sleep_fn(wait)
                spec, level, t = capture(cam, band, off, mode, args.frames)
                spectra.append(spec)
                offband.append(level)
                t_pts.append(t)
                integral = float((spec - dark_before)[c0:c1].sum())
                print(
                    f"  {k + 1:3d}/{len(times)}  t={target / 60:5.1f} min  "
                    f"integral {integral:12.0f}  off-band {level:6.2f} DN",
                    flush=True,
                )
        except KeyboardInterrupt:
            print("  stopped early")
        prompts.release("light phase done")
        prompts.wait_enter("Cover the fiber input again (dark frames AFTER the run)")
        dark_after, off_dark_after, _ = capture(cam, band, off, mode, args.frames)
        prompts.release("done")

    if len(spectra) < 2:
        run.section("drift", TITLE, Status.FAIL, "fewer than 2 points recorded")
        return Status.FAIL
    t_s = np.asarray(t_pts) - t_pts[0]
    sp = np.asarray(spectra)
    peak = float((sp.mean(axis=0) - dark_before)[c0:c1].max())
    scale = full_scale(mode, band[1] - band[0])
    if peak < MIN_SIGNAL_FRACTION * scale:
        run.section(
            "drift",
            TITLE,
            Status.FAIL,
            f"**The light is too dim**: the band spectrum peaks {peak:.1f} above the dark "
            f"frames (< {MIN_SIGNAL_FRACTION * 100:g} % of full scale, mode `{mode}`). Drift "
            "percentages of no signal mean nothing. Use the torch on white paper (check it "
            "with `light`).",
            {"peak": peak, "full_scale": scale, "points": len(t_s)},
        )
        return Status.FAIL
    integral = (sp - dark_before)[:, c0:c1].sum(axis=1)
    cents = [centroid(s, (c0, c1), 0.0) for s in sp - dark_before]
    d_int = drift_stats(t_s, integral)
    d_off = drift_stats(t_s, offband)
    n_px = (c1 - c0) * (band[1] - band[0]) * (3 if mode == "sum" else 1)
    dark_change = float((dark_after - dark_before)[c0:c1].sum())
    dark_change_dn = dark_change / n_px  # per pixel and channel
    dark_change_pct = dark_change / float(integral.mean()) * 100 if integral.mean() else 0.0
    cent_range = float(np.nanmax(cents) - np.nanmin(cents))
    norm = sp[:, c0:c1] - dark_before[c0:c1]
    norm = norm / norm.sum(axis=1, keepdims=True)
    shape_pct = float(np.max(np.abs(norm - norm[0])) / norm[0].max() * 100)

    warnings = []
    if d_int.range_pct > INTEGRAL_LIMIT_PCT:
        warnings.append(
            f"band integral varies by {d_int.range_pct:.1f} % (> "
            f"{INTEGRAL_LIMIT_PCT:g} %): light and/or camera drift"
        )
    if abs(dark_change_dn) > DARK_LIMIT_DN:
        warnings.append(f"dark level changed by {dark_change_dn:+.2f} DN per pixel")
    if cent_range > CENTROID_LIMIT_PX:
        warnings.append(
            f"spectrum centroid moved by {cent_range:.2f} px: check the mechanics "
            "(fiber, grating, camera) before trusting a wavelength calibration"
        )
    status = Status.WARN if warnings else Status.PASS

    minutes = t_s / 60
    run.write_csv(
        "drift.csv",
        ["t_min", "integral", "integral_pct_of_first", "off_band_dn", "centroid_px"],
        [
            (minutes[i], integral[i], integral[i] / integral[0] * 100, offband[i], cents[i])
            for i in range(len(t_s))
        ],
    )
    run.save_npz(
        "drift_spectra.npz",
        spectra=sp,
        t_s=t_s,
        dark_before=dark_before,
        dark_after=dark_after,
        rows=band,
        cols=[c0, c1],
        mode=mode,
    )
    plots.lines(
        run.path("drift_integral.png"),
        minutes,
        {"integral": integral / integral[0] * 100},
        "Band integral (dark-subtracted) vs time",
        "minutes",
        "% of the first point",
        markers=True,
    )
    plots.lines(
        run.path("drift_dark.png"),
        minutes,
        {"off-band rows": offband},
        f"Off-band level (rows {off[0]}:{off[1]}) vs time; dark before "
        f"{off_dark_before:.2f}, after {off_dark_after:.2f} DN",
        "minutes",
        "mean (DN)",
        markers=True,
    )
    plots.lines(
        run.path("drift_centroid.png"),
        minutes,
        {"centroid": cents},
        "Spectrum centroid vs time",
        "minutes",
        "column (px)",
        markers=True,
    )

    body = [
        f"{len(t_s)} points over {d_int.minutes:.1f} min, {args.frames} frames each, mode "
        f"`{mode}`, band rows {band[0]}:{band[1]} ({band_src}), columns {c0}:{c1}.",
        "",
        "**The phone light may drift too** (LED temperature, battery, screen dimming): this "
        "measures light + camera together. A drift-free reference needs a stabilised source.",
        "",
        *md_table(
            ["quantity", "range", "first -> last", "trend per 10 min"],
            [
                (
                    "band integral",
                    f"{d_int.range_pct:.2f} %",
                    f"{d_int.change_pct:+.2f} %",
                    f"{d_int.trend_pct_per_10min:+.2f} %",
                ),
                (
                    "off-band level (dark proxy)",
                    f"{np.ptp(offband):.2f} DN",
                    f"{offband[-1] - offband[0]:+.2f} DN",
                    f"{d_off.trend_pct_per_10min * d_off.mean / 100:+.2f} DN",
                ),
                (
                    "spectrum centroid",
                    f"{cent_range:.2f} px",
                    f"{cents[-1] - cents[0]:+.2f} px",
                    "-",
                ),
            ],
        ),
        "",
        f"- Dark before vs after: {dark_change_dn:+.3f} DN per pixel "
        f"({dark_change_pct:+.3f} % of the band integral).",
        f"- Spectral shape change (normalised spectra, max difference): {shape_pct:.2f} % of "
        "the peak.",
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        "![integral](drift_integral.png)",
        "![dark](drift_dark.png)",
        "![centroid](drift_centroid.png)",
    ]
    run.section(
        "drift",
        TITLE,
        status,
        body,
        {
            "integral": d_int.to_dict(),
            "off_band": d_off.to_dict(),
            "dark_change_dn": dark_change_dn,
            "dark_change_pct": dark_change_pct,
            "centroid_range_px": cent_range,
            "shape_change_pct": shape_pct,
            "warnings": warnings,
        },
    )
    return status
