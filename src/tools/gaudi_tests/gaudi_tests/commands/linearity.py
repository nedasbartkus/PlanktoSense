# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``linearity``: exposure sweep with a steady light.

Sweeps ``exposure_time_absolute`` over its range in >= 8 roughly doubling steps. Three pixel
windows (at the B, G and R peaks of the band) give a mean per channel and exposure. A straight
line is fitted through the unsaturated points (saturated = any channel 255 anywhere in the
window): R^2, max deviation in % and the response exponent p (gamma = 1/p). If the camera has
a gamma control the sweep is repeated at ``--alt-gamma``. Reports the first exposure at which
a band pixel saturates and recommends a working exposure with the brightest band pixel at
60 % of full scale (50-70 % range shown).
"""

import argparse
from dataclasses import dataclass, field

import numpy as np

from .. import plots, prompts
from ..analysis.linearity import (
    LinearFit,
    clip_level,
    exposure_steps,
    fit_linearity,
    place_windows,
    plateau_start,
    working_exposure,
)
from ..analysis.saturation import first_saturation, saturated_mask
from ..camera import EXPOSURE_UNIT_US, Camera
from ..run import Run, Status, md_table
from ..session import (
    STEADY_LIGHT,
    band_rows,
    exposure_limits,
    find_exposure,
    open_camera,
    set_exposure,
    spectrum_cols,
)

TITLE = "Linearity and working exposure"
#: A channel/window needs this much signal (DN) at its brightest unsaturated point to be fitted.
MIN_FIT_SIGNAL = 20.0
R2_LIMIT = 0.999
DEVIATION_LIMIT_PCT = 3.0
EXPONENT_TOLERANCE = 0.05
#: Fewer unsaturated exposure steps than this: the light is too bright for a useful sweep.
MIN_UNSATURATED_STEPS = 4


@dataclass
class Sweep:
    label: str
    exposures: list[int] = field(default_factory=list)
    fps: list[float] = field(default_factory=list)
    means: dict[str, dict[str, list[float]]] = field(default_factory=dict)  # window -> ch -> y
    window_sat: dict[str, list[bool]] = field(default_factory=dict)
    band_sat_pixels: list[int] = field(default_factory=list)
    band_peak: list[float] = field(default_factory=list)  # brightest temporal-mean pixel
    max_raw: list[int] = field(default_factory=list)


def record_sweep(
    cam: Camera,
    run: Run,
    label: str,
    steps: list[int],
    band: tuple[int, int],
    windows: dict[str, tuple[int, int]],
    frames: int,
    cols: tuple[int, int] | None,
) -> Sweep:
    sw = Sweep(
        label,
        means={w: {c: [] for c in "BGR"} for w in windows},
        window_sat={w: [] for w in windows},
    )
    c0, c1 = cols if cols is not None else (0, cam.width)
    for e in steps:
        set_exposure(cam, run, e)
        f = cam.grab(frames, rows=band)
        mean = f.bgr.astype(np.float64).mean(axis=0)  # (rows, W, 3)
        sat = np.zeros(f.bgr.shape[1:3], bool)
        for frame in f.bgr:
            sat |= saturated_mask(frame)
        for w, (a, b) in windows.items():
            for i, c in enumerate("BGR"):
                sw.means[w][c].append(float(mean[:, a:b, i].mean()))
            sw.window_sat[w].append(bool(sat[:, a:b].any()))
        sw.exposures.append(e)
        sw.fps.append(f.fps)
        sw.band_sat_pixels.append(int(sat[:, c0:c1].sum()))
        sw.band_peak.append(float(mean[:, c0:c1].max()))
        sw.max_raw.append(int(f.bgr[:, :, c0:c1].max()))
        print(
            f"    {label}: exposure {e:5d} ({e / 10:6.1f} ms) fps {f.fps:5.2f} "
            f"peak {sw.band_peak[-1]:6.1f} saturated px {sw.band_sat_pixels[-1]}"
        )
    return sw


def fit_all(
    sw: Sweep,
) -> tuple[dict[tuple[str, str], LinearFit | None], dict[tuple[str, str], float]]:
    """Fits per (window, channel), and the level where a channel stopped rising below 255
    (those points and the ones after are left out of the fit, like saturated ones)."""
    fits: dict[tuple[str, str], LinearFit | None] = {}
    plateaus: dict[tuple[str, str], float] = {}
    for w, chans in sw.means.items():
        for c, y in chans.items():
            sat = list(sw.window_sat[w])
            k = plateau_start(sw.exposures, y)
            if k is not None and not sat[k]:
                plateaus[(w, c)] = float(y[k - 1])
                sat = sat[:k] + [True] * (len(sat) - k)
            usable = [v for v, s in zip(y, sat, strict=True) if not s]
            if not usable or max(usable) < MIN_FIT_SIGNAL:
                fits[(w, c)] = None  # too dim in this window (or saturated from the start)
                continue
            fits[(w, c)] = fit_linearity(sw.exposures, y, sat)
    return fits, plateaus


def plateau_threshold(level: float) -> int:
    """Saturation threshold for a channel that stops rising at ``level``: 2 % below it."""
    return int(np.floor(level * 0.98))


def is_linear(f: LinearFit) -> bool:
    return (
        f.r2 >= R2_LIMIT
        and f.max_deviation_pct <= DEVIATION_LIMIT_PCT
        and abs(f.exponent - 1) <= EXPONENT_TOLERANCE
    )


def run(args: argparse.Namespace, run: Run) -> Status:
    band, band_src = band_rows(args, run)
    cols = spectrum_cols(run)
    sweeps: list[Sweep] = []
    with open_camera(args, run) as cam:
        lo, hi = exposure_limits(cam)
        steps = exposure_steps(lo, hi, max(args.steps, 8))
        gamma_info = cam.ctl.controls().get("gamma")
        base_gamma = run.state["controls"].get("gamma")
        repeat = (
            not args.no_gamma_repeat
            and gamma_info is not None
            and base_gamma is not None
            and args.alt_gamma != base_gamma
        )
        seconds = sum(steps) / 10_000 * (args.frames + 4) * (2 if repeat else 1) + 10
        prompts.wait_enter(f"{STEADY_LIGHT}. The sweep takes about {seconds:.0f} s")
        start = args.exposure or int(run.state["controls"]["exposure_time_absolute"])
        preview, _, _ = find_exposure(cam, run, start, 4, rows=band, target=0.4)
        profile = preview.bgr[:, band[0] : band[1]].astype(np.float64).mean(axis=(0, 1))
        windows = place_windows(profile, args.window, cols)
        print(f"  windows: {windows}; exposures {steps}")
        sweeps.append(
            record_sweep(cam, run, f"gamma {base_gamma}", steps, band, windows, args.frames, cols)
        )
        if repeat:
            cam.set_controls({"gamma": args.alt_gamma})
            try:
                sweeps.append(
                    record_sweep(
                        cam, run, f"gamma {args.alt_gamma}", steps, band, windows, args.frames, cols
                    )
                )
            finally:
                cam.set_controls({"gamma": int(base_gamma)})
    prompts.release("done: you can switch the light off")

    main = sweeps[0]
    fitted = {sw.label: fit_all(sw) for sw in sweeps}
    fits = {k: v[0] for k, v in fitted.items()}
    plateaus = fitted[main.label][1]
    main_fits = {k: v for k, v in fits[main.label].items() if v is not None}
    first_sat = first_saturation(main.exposures, main.band_sat_pixels)
    band_saturated = [n > 0 for n in main.band_sat_pixels]
    work = working_exposure(main.exposures, main.band_peak, band_saturated, 0.6, 255.0, lo, hi)
    work_lo = working_exposure(main.exposures, main.band_peak, band_saturated, 0.5, 255.0, lo, hi)
    work_hi = working_exposure(main.exposures, main.band_peak, band_saturated, 0.7, 255.0, lo, hi)
    clip = clip_level(main.exposures, main.max_raw)

    warnings: list[str] = []
    if not main_fits:
        warnings.append(
            "no window had >= 3 unsaturated points with signal: the light is too "
            "bright for the shortest exposure or too dim for the longest"
        )
    nonlinear = [f"{w} {c}" for (w, c), f in main_fits.items() if not is_linear(f)]
    if nonlinear:
        warnings.append(
            f"not linear within R^2 >= {R2_LIMIT}, deviation <= "
            f"{DEVIATION_LIMIT_PCT:g} %, exponent 1 +- {EXPONENT_TOLERANCE:g}: "
            + ", ".join(nonlinear)
        )
    if clip is not None and clip < 255:
        warnings.append(
            f"pixels clip at {clip:.0f}, below 255: use {clip:.0f} as the saturation threshold"
        )
    if plateaus:
        low = min(plateaus.values())
        warnings.append(
            "channels stop rising below 255 (camera colour processing clips them): "
            + ", ".join(f"{w} {c} at {v:.0f}" for (w, c), v in plateaus.items())
            + f"; a 255 saturation test misses this, use {plateau_threshold(low)} (or lower "
            "the `saturation` control: `controls --set saturation=0`)"
        )
    if main.band_sat_pixels[0] > 0:
        warnings.append("the band saturates already at the shortest exposure: dim the light")
    unsaturated = sum(n == 0 for n in main.band_sat_pixels)
    if 0 < unsaturated < MIN_UNSATURATED_STEPS:
        warnings.append(
            f"only {unsaturated} exposure steps before saturation: the light is too bright for "
            "a full sweep. Move the torch away until `light` shows a peak of about 30-60 at "
            "exposure 100, then repeat"
        )
    slow = [e for e, f in zip(main.exposures, main.fps, strict=True) if f and f < 0.9 * main.fps[0]]
    if not main_fits or work is None:
        status = Status.FAIL
    else:
        status = Status.WARN if warnings else Status.PASS

    rows = []
    for sw in sweeps:
        for (w, c), f in fits[sw.label].items():
            rows.append(
                (sw.label, w, c)
                + (
                    (
                        f.points,
                        f.r2,
                        f.max_deviation_pct,
                        f.exponent,
                        f.gamma,
                        "yes" if is_linear(f) else "**no**",
                    )
                    if f
                    else ("-", "-", "-", "-", "-", "too dim")
                )
            )
    csv_rows = []
    for sw in sweeps:
        for k, e in enumerate(sw.exposures):
            for w in sw.means:
                csv_rows.append(
                    (
                        sw.label,
                        e,
                        e * EXPOSURE_UNIT_US,
                        sw.fps[k],
                        w,
                        *(sw.means[w][c][k] for c in "BGR"),
                        int(sw.window_sat[w][k]),
                        sw.band_peak[k],
                        sw.max_raw[k],
                        sw.band_sat_pixels[k],
                    )
                )
    run.write_csv(
        "linearity.csv",
        [
            "sweep",
            "exposure",
            "integration_us",
            "fps",
            "window",
            "mean_B",
            "mean_G",
            "mean_R",
            "window_saturated",
            "band_peak",
            "band_max_raw",
            "band_saturated_px",
        ],
        csv_rows,
    )
    for sw in sweeps:
        panels = {
            w + (" (saturated points excluded from fit)" if any(sw.window_sat[w]) else ""): {
                c: [
                    np.nan if s else v
                    for v, s in zip(sw.means[w][c], sw.window_sat[w], strict=True)
                ]
                for c in "BGR"
            }
            for w in sw.means
        }
        name = sw.label.replace(" ", "_")
        plots.small_multiples(
            run.path(f"linearity_{name}.png"),
            sw.exposures,
            panels,
            f"Window mean vs exposure ({sw.label}); unsaturated points",
            "exposure (100 us units)",
            "mean (DN)",
            cols=1,
            logx=True,
            logy=True,
            markers=True,
        )
    if len(sweeps) > 1 and main_fits:
        (w, c), _ = max(main_fits.items(), key=lambda kv: kv[1].slope)
        plots.lines(
            run.path("linearity_gamma.png"),
            main.exposures,
            {
                sw.label: [
                    np.nan if s else v
                    for v, s in zip(sw.means[w][c], sw.window_sat[w], strict=True)
                ]
                for sw in sweeps
            },
            f"Gamma setting changes the response ({w}, {c})",
            "exposure (100 us units)",
            "mean (DN)",
            markers=True,
            logx=True,
            logy=True,
        )
    plots.lines(
        run.path("linearity_peak.png"),
        main.exposures,
        {
            "band peak": [
                np.nan if s else v for v, s in zip(main.band_peak, band_saturated, strict=True)
            ]
        },
        "Brightest band pixel vs exposure (unsaturated)",
        "exposure (100 us units)",
        "mean (DN)",
        markers=True,
        logx=True,
        logy=True,
        hlines={"60 % of 255": 153.0},
        vlines={"working": work} if work else None,
    )

    if status is not Status.FAIL:  # never recommend from a failed sweep
        if work is not None:
            run.recommend(
                "exposure",
                work,
                "linearity",
                f"peak at 60 % of full scale (50-70 %: {work_lo}..{work_hi})",
            )
            run.recommend(
                "integration_time_us",
                work * EXPOSURE_UNIT_US,
                "linearity",
                "exposure_time_absolute x 100 us",
            )
        threshold = int(clip) if clip is not None else 255
        note = "measured clip level" if clip is not None else "nothing saturated; nominal 255"
        if plateaus and plateau_threshold(min(plateaus.values())) < threshold:
            threshold = plateau_threshold(min(plateaus.values()))
            note = "a channel stops rising below 255 (colour processing); 2 % margin"
        run.recommend(
            "saturation_threshold", threshold, "linearity", "raw uint8, any channel; " + note
        )
    body = [
        (
            f"Recommended working exposure: **{work}** ({work / 10:g} ms, brightest band pixel at "
            f"60 % of full scale; 50-70 %: {work_lo}..{work_hi})."
            if work is not None and status is not Status.FAIL
            else "**No working exposure could be derived.**"
        ),
        "",
        f"- Exposure steps: {main.exposures} (100 us units), {args.frames} frames each, band "
        f"rows {band[0]}:{band[1]} ({band_src}).",
        "- First band saturation (any channel = 255): "
        + (f"exposure {first_sat:g} ({first_sat / 10:g} ms)" if first_sat else "none"),
        "- Clip level of the brightest raw pixel: "
        + (f"{clip:.0f}" if clip is not None else "not reached"),
        f"- Windows ({args.window} columns, all band rows): "
        + ", ".join(f"{w}: {a}:{b}" for w, (a, b) in windows.items()),
    ]
    if slow:
        body.append(
            f"- The frame rate drops for exposures >= {min(slow)} (exposure longer than "
            "the frame time): fine, but it lengthens averaging."
        )
    body += [
        "",
        *md_table(
            [
                "sweep",
                "window",
                "channel",
                "points",
                "R^2",
                "max dev %",
                "exponent p",
                "gamma 1/p",
                "linear",
            ],
            rows,
        ),
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        *[f"![{sw.label}](linearity_{sw.label.replace(' ', '_')}.png)" for sw in sweeps],
        *(["![gamma](linearity_gamma.png)"] if len(sweeps) > 1 and main_fits else []),
        "![peak](linearity_peak.png)",
        "",
        "Exponent p = 1 means a linear response; sRGB-like encoding gives p ~ 0.45 (gamma 2.2).",
    ]
    print(f"  working exposure {work}, first saturation {first_sat}, clip {clip}")
    run.section(
        "linearity",
        TITLE,
        status,
        body,
        {
            "exposures": main.exposures,
            "windows": windows,
            "fits": {
                sw.label: {
                    f"{w}|{c}": (f.to_dict() if f else None) for (w, c), f in fits[sw.label].items()
                }
                for sw in sweeps
            },
            "first_saturation": first_sat,
            "clip_level": clip,
            "plateaus": {f"{w} {c}": v for (w, c), v in plateaus.items()},
            "working_exposure": work,
            "working_range": [work_lo, work_hi],
            "warnings": warnings,
        },
    )
    return status
