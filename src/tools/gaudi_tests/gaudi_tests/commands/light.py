# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``light``: live light-level check while you position the light (not part of ``all``).

Prints the brightest raw value per channel in the band and the saturated fraction once per
second at a fixed exposure (default 10 ms), with a hint: too dim, OK or saturated. Use it to
set up the light before ``locate``, ``noise``, ``linearity``, ``channels`` or ``drift``.
"""

import argparse
import time

from ..analysis.saturation import channel_max, saturated_fraction
from ..run import Run, Status
from ..session import band_rows, open_camera

TITLE = "Light level check"
#: Good range for the brightest band pixel at the check exposure (raw uint8 DN).
#: Target peak at exposure 100: dim enough that the linearity sweep (from 5 ms, the
#: shortest exposure, doubling) has >= 4 unsaturated steps; the other tests search the
#: exposure themselves, so this level suits every test.
GOOD = (30, 60)
BRIGHT = 200


def verdict(peak: int, saturated: float) -> str:
    if saturated > 0:
        return f"SATURATED: move the light away / tilt the paper (aim {GOOD[0]}-{GOOD[1]})"
    if peak < GOOD[0]:
        return f"too dim: move the light closer (aim {GOOD[0]}-{GOOD[1]})"
    if peak > BRIGHT:
        return f"too bright: move the light away (aim {GOOD[0]}-{GOOD[1]})"
    if peak > GOOD[1]:
        return f"bright: OK except for linearity (aim {GOOD[0]}-{GOOD[1]})"
    return "OK for every test"


def bar(peak: int, width: int = 32) -> str:
    n = round(peak / 255 * width)
    return "[" + "#" * n + "." * (width - n) + "]"


def run(args: argparse.Namespace, run: Run) -> Status:
    found = band_rows(args, run, required=False)
    rows = found[0] if found else None
    exposure = args.exposure if args.exposure is not None else 100
    rows_text = f"{rows[0]}:{rows[1]}" if rows else "whole frame"
    readings = []
    with open_camera(args, run, overrides={"exposure_time_absolute": exposure}) as cam:
        print(
            f"Exposure {exposure} ({exposure / 10:g} ms), rows "
            f"{rows_text}; good brightest pixel: "
            f"{GOOD[0]}-{GOOD[1]}. Ctrl-C stops early."
        )
        t_end = time.monotonic() + args.seconds
        try:
            while time.monotonic() < t_end:
                f = cam.grab(max(1, round(cam.fps)), rows=rows)
                mx = channel_max(f.bgr)
                peak = max(mx.values())
                sat = saturated_fraction(f.bgr)
                readings.append((peak, sat))
                print(
                    f"  {bar(peak)} max {peak:3d}  B {mx['B']:3d} G {mx['G']:3d} "
                    f"R {mx['R']:3d}  saturated {sat * 100:5.2f} %  {verdict(peak, sat)}",
                    flush=True,
                )
        except KeyboardInterrupt:
            pass
    if not readings:
        run.section("light", TITLE, Status.INFO, "no readings")
        return Status.INFO
    peak, sat = readings[-1]
    run.section(
        "light",
        TITLE,
        Status.INFO,
        [
            f"Last reading at exposure {exposure} ({exposure / 10:g} ms): brightest pixel {peak}, "
            f"saturated {sat * 100:.2f} % ({verdict(peak, sat)})."
        ],
        {"exposure": exposure, "readings": readings},
    )
    return Status.INFO
