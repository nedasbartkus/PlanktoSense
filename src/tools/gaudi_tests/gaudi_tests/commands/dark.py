# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``dark``: dark level, noise, black-level clipping and hot pixels (fiber covered).

If the camera has a ``brightness`` control (the black level on UVC cameras), sweep it and
recommend the setting that lifts the dark level off 0 with the smallest offset: a dark level
clipped at 0 hides noise and biases dark subtraction.
"""

import argparse

import numpy as np

from .. import plots, prompts
from ..analysis.noise import (
    DarkStats,
    choose_black_level,
    dark_stats,
    refine_between,
    sweep_values,
    temporal_mean_std,
)
from ..run import Run, Status, md_table
from ..session import band_rows, flush_count, open_camera

TITLE = "Dark level"
#: Black-level clipping limit: fraction of raw channel values that are exactly 0.
MAX_ZERO_FRACTION = 0.001
#: Above this gray dark mean (DN) the fiber is probably not fully covered.
LIGHT_LEAK_DN = 20.0
MAX_HOT_FRACTION = 0.001
SWEEP_FRAMES = 16
#: Below this temporal std (DN) the dark frames are effectively constant (ISP clamping).
FLAT_DARK_STD = 0.05


def stats_rows(s: DarkStats) -> list[tuple[object, ...]]:
    return [(c, s.mean[c], s.std[c], f"{s.zero_fraction_channel[c] * 100:.2f} %") for c in "BGR"]


def assess(
    stats: DarkStats, chosen: int | None, swept: bool, rows_known: bool
) -> tuple[Status, list[str]]:
    warnings = []
    if not rows_known:
        warnings.append("band rows unknown (run `locate`): statistics are over the whole frame")
    if stats.gray_mean > LIGHT_LEAK_DN:
        warnings.append(
            f"dark mean {stats.gray_mean:.1f} DN is high: is the fiber input fully covered?"
        )
    if stats.zero_fraction > MAX_ZERO_FRACTION and chosen is None:
        warnings.append(
            f"{stats.zero_fraction * 100:.1f} % of raw values are exactly 0 (black level "
            "clipped) and "
            + ("no brightness setting lifts it" if swept else "no brightness sweep was done")
        )
    if stats.hot_fraction > MAX_HOT_FRACTION:
        warnings.append(f"{stats.hot_pixels} hot pixels ({stats.hot_fraction * 100:.2f} %)")
    return (Status.WARN if warnings else Status.PASS), warnings


def run(args: argparse.Namespace, run: Run) -> Status:
    found = band_rows(args, run, required=False)
    rows = found[0] if found else None
    sweep: list[tuple[int, float, float, DarkStats]] = []
    with open_camera(args, run) as cam:
        prompts.wait_enter(
            "Cover the fiber input completely (cap, or finger plus a dark "
            "cloth) and keep it covered until the test ends"
        )
        controls = run.state["controls"]
        exposure = int(controls["exposure_time_absolute"])
        frames = cam.grab(args.frames)
        stats = dark_stats(frames.bgr, rows, args.hot_sigma, frames.y)
        brightness_info = cam.ctl.controls().get("brightness")
        swept = not args.no_sweep and brightness_info is not None
        if swept:
            base = int(controls.get("brightness", brightness_info.default or 0))
            values = sweep_values(
                int(brightness_info.min),
                int(brightness_info.max),
                int(brightness_info.default or 0),
                step=int(brightness_info.step or 1),
            )
            print(f"  brightness sweep: {values}")

            def measure(v: int) -> None:
                cam.set_controls({"brightness": v})
                cam.flush(flush_count(run))
                g = cam.grab(SWEEP_FRAMES)
                s = dark_stats(g.bgr, rows, args.hot_sigma, g.y)
                sweep.append((v, s.zero_fraction, s.gray_mean, s))
                print(
                    f"    brightness {v:4d}: mean {s.gray_mean:6.2f} DN, "
                    f"zeros {s.zero_fraction * 100:6.2f} %"
                )

            for v in values:
                measure(v)
            # Fine sweep between the last clipped and the first unclipped coarse setting.
            gap = refine_between(
                [(v, z) for v, z, _, _ in sweep], MAX_ZERO_FRACTION, int(brightness_info.step or 1)
            )
            if gap:
                print(f"  fine sweep: {gap}")
                for v in gap:
                    measure(v)
                sweep.sort(key=lambda x: x[0])
            cam.set_controls({"brightness": base})  # back to the locked value
    prompts.release("done: you can uncover the fiber")

    chosen = choose_black_level([(v, z, m) for v, z, m, _ in sweep], MAX_ZERO_FRACTION)
    status, warnings = assess(stats, chosen, swept, rows is not None)

    if args.save_raw:
        run.save_npz("dark_frames.npz", bgr=frames.bgr, t=frames.t, exposure=exposure)
    a, b = rows if rows is not None else (0, frames.bgr.shape[1])
    col_mean, col_std = temporal_mean_std(frames.bgr[:, a:b].astype(np.float32))
    col_mean, col_std = col_mean.mean(axis=0), col_std.mean(axis=0)  # (W, 3)
    w = col_mean.shape[0]
    run.write_csv(
        "dark_columns.csv",
        ["column", "mean_B", "mean_G", "mean_R", "std_B", "std_G", "std_R"],
        [(j, *col_mean[j], *col_std[j]) for j in range(w)],
    )
    plots.lines(
        run.path("dark_columns.png"),
        np.arange(w),
        {"B": col_mean[:, 0], "G": col_mean[:, 1], "R": col_mean[:, 2]},
        f"Dark level per column (rows {a}:{b}, {len(frames)} frames)",
        "column (px)",
        "mean dark level (DN)",
    )
    body = [
        f"{len(frames)} frames, fiber covered, exposure {exposure} ({exposure / 10:g} ms), rows "
        f"{a}:{b} ({found[1] if found else 'whole frame'}), brightness "
        f"{run.state['controls'].get('brightness', '-')}.",
        "",
        *md_table(
            ["channel", "dark mean (DN)", "temporal std (DN)", "exact zeros"], stats_rows(stats)
        ),
        "",
        f"- Exact zeros (black-level clipping), all channels: {stats.zero_fraction * 100:.2f} %",
        f"- Hot pixels (> median + {args.hot_sigma:g} robust sigma): {stats.hot_pixels} "
        f"({stats.hot_fraction * 100:.3f} %)"
        + (f", first at (row, col) {stats.hot_positions[:5]}" if stats.hot_positions else ""),
    ]
    if stats.y_mean is not None:
        body.append(
            f"- Luma Y: mean {stats.y_mean:.2f}, min {stats.y_min} (limited-range "
            "black is 16; BGR is 0 at Y <= 16)"
        )
    if max(stats.std.values()) < FLAT_DARK_STD:
        body.append(
            "- **Note**: the dark frames are constant (temporal std < "
            f"{FLAT_DARK_STD:g} DN). The camera clamps or denoises below its black level, so "
            "the sensor's own dark noise is not visible; noise only shows with light. Keep a "
            "few DN of margin above the lowest clean brightness setting."
        )
    body += ["", *[f"**WARN**: {x}" for x in warnings], "", "![columns](dark_columns.png)"]

    if sweep:
        run.write_csv(
            "dark_sweep.csv",
            ["brightness", "zero_fraction", "dark_mean", "dark_std", "y_mean"],
            [(v, z, m, float(np.mean(list(s.std.values()))), s.y_mean) for v, z, m, s in sweep],
        )
        xs = [v for v, *_ in sweep]
        plots.lines(
            run.path("dark_sweep_zeros.png"),
            xs,
            {"zeros": [z * 100 for _, z, _, _ in sweep]},
            "Black-level clipping vs brightness",
            "brightness setting",
            "exact zeros (% of raw values)",
            markers=True,
            hlines={f"limit {MAX_ZERO_FRACTION * 100:g} %": MAX_ZERO_FRACTION * 100},
        )
        plots.lines(
            run.path("dark_sweep_mean.png"),
            xs,
            {"mean": [m for _, _, m, _ in sweep]},
            "Dark level vs brightness",
            "brightness setting",
            "dark mean (DN, gray)",
            markers=True,
        )
        body += [
            "",
            "### Brightness (black level) sweep",
            "",
            *md_table(
                ["brightness", "dark mean (DN)", "exact zeros"],
                [(v, m, f"{z * 100:.2f} %") for v, z, m, _ in sweep],
            ),
            "",
            "![zeros](dark_sweep_zeros.png)",
            "![mean](dark_sweep_mean.png)",
        ]
    if chosen is not None:
        offset = next((m for v, _, m, _ in sweep if v == chosen), stats.gray_mean)
        run.recommend(
            "brightness",
            chosen,
            "dark",
            f"lowest dark offset ({offset:.1f} DN) with <= {MAX_ZERO_FRACTION * 100:g} % zeros",
        )
        body.insert(
            0, f"Recommended black level: **brightness = {chosen}** (dark mean {offset:.1f} DN).\n"
        )
    elif swept:
        body.insert(0, "**No brightness setting lifts the dark level off 0.**\n")
    print(
        f"  dark mean {stats.gray_mean:.2f} DN, zeros {stats.zero_fraction * 100:.2f} %, "
        f"hot {stats.hot_pixels}, recommended brightness {chosen}"
    )
    run.section(
        "dark",
        TITLE,
        status,
        body,
        {
            "rows": [a, b],
            "exposure": exposure,
            "stats": stats.to_dict(),
            "sweep": [{"brightness": v, "zero_fraction": z, "mean": m} for v, z, m, _ in sweep],
            "brightness": chosen,
            "warnings": warnings,
        },
    )
    return status
