# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``all``: devices, controls, format, locate, dark, noise, linearity, channels, settle and
drift in order, in one results folder (each with its default options; the common options and
``--set`` / ``--drift-*`` are passed on).

A FAIL does not stop the run: later commands still run (a missing prerequisite then fails
them too, with the reason). Ctrl-C or a refused prompt stops it; what ran is in the report.
"""

import argparse

from .. import prompts
from ..camera import CameraError
from ..run import Run, Status, md_table
from ..session import MissingPrerequisite

TITLE = "All tests"

#: What each step needs from you, and roughly how long it takes (for the plan printed first).
PLAN = {
    "devices": ("nothing", "5 s"),
    "controls": ("nothing", "15 s"),
    "format": ("nothing (fiber covered is fine)", "2 min"),
    "locate": ("torch on white paper", "20 s"),
    "dark": ("fiber covered", "1 min"),
    "noise": ("steady light (torch on paper, `light` ~30-60)", "1 min"),
    "linearity": ("steady light, same level", "1 min"),
    "channels": ("steady light", "20 s"),
    "settle": ("steady light; cover / uncover when told", "1 min"),
    "drift": ("steady light, untouched", "--drift-duration min"),
}


def run(args: argparse.Namespace, run: Run) -> Status:
    from ..cli import ALL_SEQUENCE, command_defaults, load_command

    parser = args.parser
    unknown = [s for s in args.skip if s not in ALL_SEQUENCE]
    if unknown:
        raise SystemExit(f"--skip: unknown command(s) {', '.join(unknown)}")
    todo = [c for c in ALL_SEQUENCE if c not in args.skip]
    print("Plan:")
    for name in todo:
        need, time = PLAN[name]
        if name == "drift":
            time = f"{args.drift_duration:g} min"
        print(f"  {name:10s} {time:>8s}  needs: {need}")
    print("Check the light level with `light` first (aim 30-60). Ctrl-C stops the run.\n")

    results: list[tuple[str, Status, str]] = []
    try:
        for name in todo:
            sub = command_defaults(parser, name, args)
            sub.parser = parser
            if name == "controls" and args.set:
                sub.set = args.set
            if name == "drift":
                sub.duration, sub.interval = args.drift_duration, args.drift_interval
            print(f"\n===== {name} =====")
            try:
                status = load_command(name)(sub, run)
                note = ""
            except (CameraError, MissingPrerequisite) as e:
                status, note = Status.FAIL, f"{type(e).__name__}: {e}"
                print(f"  FAIL: {e}")
                run.section(name, name, Status.FAIL, note)
            results.append((name, status, note))
            print(f"  {name}: {status}")
    except (prompts.Aborted, KeyboardInterrupt):
        stopped = len(results) < len(todo)
        if stopped:
            results.append((todo[len(results)], Status.FAIL, "stopped (Ctrl-C / aborted)"))
        print("\nstopped; finished commands are in the report")

    done = {n for n, _, _ in results}
    rows = [(n, f"**{s}**", note) for n, s, note in results]
    rows += [
        (n, "-", "skipped" if n in args.skip else "not run") for n in ALL_SEQUENCE if n not in done
    ]
    overall = Status.worst([s for _, s, _ in results]) if results else Status.FAIL
    run.section(
        "all",
        TITLE,
        overall,
        md_table(["command", "status", "note"], rows),
        {
            "results": [{"command": n, "status": s, "note": note} for n, s, note in results],
            "skipped": list(args.skip),
        },
    )
    print("\n" + "\n".join(f"  {n:10s} {s}" for n, s, _ in results))
    return overall
