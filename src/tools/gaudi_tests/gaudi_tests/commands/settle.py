# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``settle``: frames until the signal is stable after a light step and an exposure change.

Records the band mean of every frame while you cover and uncover the fiber when prompted
(timed prompts with a beep, no Enter), then, with the light untouched, halves and restores the
exposure at known frames. For each change: frames until the change shows (stale driver
buffers: the flush count) and until the frame-to-frame changes are back at the noise level
(settle frames; robust to a slowly drifting light). The recommendation comes from the exposure changes; covering by hand also
measures how fast your hand is.
"""

import argparse

import numpy as np

from .. import plots, prompts
from ..analysis.steps import Settle, detect_steps, settle_by_diff
from ..run import Run, Status, md_table
from ..session import STEADY_LIGHT, band_rows, exposure_limits, open_camera, spectrum_cols

TITLE = "Settling after changes"
FAST_MODE = ("YUYV", 640, 480, 30.0)
#: An exposure step smaller than this (DN, or x frame noise) is not measurable.
MIN_STEP_DN = 1.0
MIN_STEP_NOISE = 5.0


def run(args: argparse.Namespace, run: Run) -> Status:
    rows = None
    cols = None if args.fast else spectrum_cols(run)
    if args.fast:
        mode = FAST_MODE  # band rows of the working resolution do not apply: whole frame
    else:
        mode = None
        found = band_rows(args, run, required=False)
        rows = found[0] if found else None
    signal: list[float] = []
    times: list[float] = []
    marks: list[tuple[int, str]] = []
    exposure_events: list[tuple[int, int]] = []

    with open_camera(args, run, mode=mode) as cam:
        fps = cam.fps
        phase = max(5, round(args.phase_seconds * fps))
        exposure = int(run.state["controls"]["exposure_time_absolute"])
        lo, hi = exposure_limits(cam)
        a, b = rows if rows is not None else (0, cam.height)
        c0, c1 = cols if cols is not None else (0, cam.width)

        def record(n: int) -> None:
            for _ in range(n):
                bgr, _y, t = cam.read_one()
                signal.append(float(bgr[a:b, c0:c1].mean()))
                times.append(t)

        prompts.wait_enter(
            f"{STEADY_LIGHT}. Then follow the timed COVER / UNCOVER prompts ({args.cycles} "
            f"times, every {args.phase_seconds:g} s): cover the fiber input with a finger or "
            "a card, quickly and completely"
        )
        record(phase)
        for _ in range(args.cycles):
            for what in ("COVER", "UNCOVER"):
                prompts.instruct(f"{what} the fiber input now")
                marks.append((len(signal), what))
                record(phase)
        light_end = len(signal)
        prompts.instruct("leave the light UNCOVERED and untouched: exposure change test")
        record(phase)
        other = exposure // 2 if exposure // 2 >= lo else min(hi, exposure * 2)
        for new in (other, exposure):
            cam.set_controls({"exposure_time_absolute": new})
            exposure_events.append((len(signal), new))
            record(phase)
    prompts.release("done")

    s = np.asarray(signal)
    steps = detect_steps(s[:light_end])
    light: list[tuple[str, Settle | None]] = []
    for k, (i, direction) in enumerate(steps):
        nxt = steps[k + 1][0] if k + 1 < len(steps) else light_end
        prev = steps[k - 1][0] if k > 0 else 0
        light.append(
            (
                direction,
                settle_by_diff(s, i, nxt, before=prev, search_back=min(i - prev - 3, phase // 2)),
            )
        )
    exp: list[tuple[int, Settle | None]] = []
    bounds = [light_end] + [i for i, _ in exposure_events] + [len(s)]
    # a step must stand clear of the frame noise (measured with the light untouched)
    pre = np.diff(s[light_end : bounds[1]])
    # robust (MAD) so that a stray cover / touch in this phase does not inflate it
    noise = (
        float(1.4826 * np.median(np.abs(pre - np.median(pre))) / np.sqrt(2))
        if pre.size > 1
        else 0.0
    )
    min_step = max(MIN_STEP_DN, MIN_STEP_NOISE * noise)
    for k, (i, new) in enumerate(exposure_events):
        exp.append(
            (
                new,
                settle_by_diff(
                    s,
                    i,
                    bounds[k + 2],
                    before=bounds[k],
                    tolerance=args.tolerance,
                    min_step=min_step,
                ),
            )
        )

    measured = [x for _, x in exp if x is not None]
    warnings = []
    if len(steps) != 2 * args.cycles:
        warnings.append(
            f"found {len(steps)} light steps, expected {2 * args.cycles}: were all "
            "COVER / UNCOVER prompts followed (and is the light bright enough)?"
        )
    if not measured:
        status = Status.FAIL
    else:
        status = Status.WARN if warnings else Status.PASS
        flush = max(x.latency for x in measured)
        settle = max(x.total for x in measured)
        run.recommend(
            "settle_frames",
            settle,
            "settle",
            f"frames to discard after an exposure change, at {fps:.1f} fps",
        )
        run.recommend(
            "flush_frames",
            flush,
            "settle",
            "stale frames still in the driver queue after a control change",
        )

    run.write_csv(
        "settle_signal.csv",
        ["frame", "t_s", "band_mean"],
        [(i, times[i] - times[0], v) for i, v in enumerate(signal)],
    )
    vlines = {f"{what} {k // 2 + 1}": i for k, (i, what) in enumerate(marks)}
    vlines |= {f"exposure {new}": i for i, new in exposure_events}
    plots.lines(
        run.path("settle_signal.png"),
        np.arange(len(s)),
        {"band mean": s},
        f"Band mean per frame ({fps:.1f} fps); prompts and exposure changes",
        "frame",
        "mean (DN)",
        vlines=vlines,
    )

    def cells(x: Settle | None) -> tuple[object, ...]:
        if x is None:
            return ("-", "-", "-", "-", "-")
        return (x.old_level, x.new_level, x.latency, x.frames, x.total)

    body = []
    if measured:
        body += [
            f"Recommended: **settle_frames = {settle}**, **flush count = {flush}** "
            f"(at {fps:.1f} fps; from the exposure changes).",
            "",
        ]
    else:
        body += [
            "**No exposure change could be measured**: the step is lost in the frame noise "
            "(no light, or far too dim; check with `light`).",
            "",
        ]
    body += [
        f"{len(s)} frames at {fps:.1f} fps, rows "
        f"{f'{a}:{b}' if rows is not None else 'whole frame'}, columns {c0}:{c1}"
        f"{' (fast mode ' + 'x'.join(map(str, FAST_MODE[1:3])) + ')' if args.fast else ''}, "
        "settled = frame-to-frame changes back below max(5 x noise, "
        f"{args.tolerance * 100:g} % of the step).",
        "",
        "### Exposure changes (light untouched)",
        "",
        *md_table(
            [
                "change",
                "old level",
                "new level",
                "stale frames (latency)",
                "frames to settle",
                "total to discard",
            ],
            [(f"exposure -> {new}", *cells(x)) for new, x in exp],
        ),
        "",
        "### Light steps (cover / uncover by hand)",
        "",
        *md_table(
            ["step", "old level", "new level", "lead", "frames (incl. your hand)", "total"],
            [(d, *cells(x)) for d, x in light],
        ),
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        "![signal](settle_signal.png)",
        "",
        "Latency = frames between the control change and the first changed frame (old frames "
        "still queued in the driver): flush at least this many. The light steps include the "
        "time your hand takes, so they overestimate the camera; their lead (negative) is how "
        "early the hand started before the signal crossed half way.",
    ]
    print(f"  exposure changes: {[(n, x.to_dict() if x else None) for n, x in exp]}")
    run.section(
        "settle",
        TITLE,
        status,
        body,
        {
            "fps": fps,
            "rows": rows,
            "fast": bool(args.fast),
            "tolerance": args.tolerance,
            "exposure_changes": [{"exposure": n, **(x.to_dict() if x else {})} for n, x in exp],
            "light_steps": [{"direction": d, **(x.to_dict() if x else {})} for d, x in light],
            "warnings": warnings,
        },
    )
    return status
