# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``controls``: lock the camera to manual, fixed settings and check that they stick.

Sets manual exposure, fixed gain (if the camera has one), auto white balance off with a fixed
temperature, lowest gamma, sharpening/backlight compensation/anti-flicker off, no digital
zoom; reads every control back immediately and again after ``--stick-seconds`` of streaming.
The result (all settable controls, read back) is ``camera_settings.json``; later commands
re-apply it. A control that cannot be set or does not stick is a FAIL.
"""

import argparse
import time
from dataclasses import dataclass

from ..camera import Camera, ControlInfo, lock_plan
from ..run import Run, Status, md_table
from ..session import SETTINGS_FILE, choose_device, working_mode

TITLE = "Camera controls"


@dataclass
class ControlRow:
    name: str
    range: str
    before: int | None
    requested: int | None
    immediate: int | None
    after_stream: int | None
    settable: str
    sticks: str
    status: Status
    note: str = ""

    def cells(self) -> tuple[object, ...]:
        return (
            self.name,
            self.range,
            self.before,
            self.requested,
            self.immediate,
            self.after_stream,
            self.settable,
            self.sticks,
            f"**{self.status}**",
            self.note,
        )


HEADER = [
    "control",
    "range",
    "before",
    "set",
    "read back",
    "after stream",
    "settable",
    "sticks",
    "result",
    "note",
]


def evaluate(
    available: dict[str, ControlInfo],
    targets: dict[str, tuple[int, str]],
    before: dict[str, int],
    immediate: dict[str, tuple[int | None, str]],
    after: dict[str, int],
    missing: dict[str, str],
) -> list[ControlRow]:
    """One row per control: locked ones (PASS/FAIL), absent ones (WARN/FAIL), others (INFO).

    ``targets``: name -> (requested, reason); ``immediate``: name -> (read back, error).
    """
    rows: list[ControlRow] = []
    for name, (requested, reason) in targets.items():
        info = available[name]
        readback, error = immediate.get(name, (None, "not set"))
        settable_ok = not error and readback == requested
        sticks_ok = after.get(name) == requested
        status = Status.PASS if settable_ok and sticks_ok else Status.FAIL
        note = reason if status is Status.PASS else (error or "changed while streaming")
        rows.append(
            ControlRow(
                name,
                info.range_text(),
                before.get(name),
                requested,
                readback,
                after.get(name),
                "yes" if settable_ok else "NO",
                "yes" if sticks_ok else "NO",
                status,
                note,
            )
        )
    for name, severity in missing.items():
        status = Status.FAIL if severity == "fail" else Status.WARN
        rows.append(
            ControlRow(
                name,
                "",
                None,
                None,
                None,
                None,
                "absent",
                "",
                status,
                "camera does not expose this control",
            )
        )
    for name, info in available.items():
        if name not in targets:
            rows.append(
                ControlRow(
                    name,
                    info.range_text(),
                    before.get(name),
                    None,
                    None,
                    after.get(name),
                    "",
                    "",
                    Status.INFO,
                    "not managed" if info.settable else f"{info.type} control",
                )
            )
    return rows


def run(args: argparse.Namespace, run: Run) -> Status:
    dev = choose_device(args, run)
    cam = Camera(dev.path)
    available = cam.ctl.controls()
    plan = lock_plan(
        available,
        exposure=args.exposure,
        wb_temperature=args.wb_temperature,
        overrides=dict(args.set or []),
    )
    mode = working_mode(run, dev)
    settable = [n for n, c in available.items() if c.settable]

    with cam:
        cam.open(*mode)
        before = cam.read_controls(settable)
        results = cam.set_controls(plan.targets, check=False)
        print(f"Streaming {args.stick_seconds:g} s ({mode[0]} {mode[1]}x{mode[2]}) ...")
        t0, n = time.monotonic(), 0
        while time.monotonic() - t0 < args.stick_seconds:
            cam.read_one()
            n += 1
        elapsed = time.monotonic() - t0
        after = cam.read_controls(settable)
        settings = cam.settings(controls=after)

    targets = {t.name: (t.value, t.reason) for t in plan.targets}
    immediate = {r.name: (r.readback, r.error) for r in results}
    rows = evaluate(available, targets, before, immediate, after, plan.missing)
    status = Status.worst(r.status for r in rows)

    run.write_csv("controls.csv", HEADER, [r.cells()[:8] + (str(r.status), r.note) for r in rows])
    fps = n / elapsed if elapsed > 0 else 0.0
    failed = [r.name for r in rows if r.status is Status.FAIL]
    warned = [r.name for r in rows if r.status is Status.WARN]
    body = [
        f"Format while streaming: {mode[0]} {mode[1]}x{mode[2]} at {mode[3]:g} fps nominal, "
        f"{fps:.2f} fps measured over {elapsed:.1f} s ({n} frames).",
        f"Exposure {args.exposure} x 100 us = {args.exposure / 10:g} ms.",
        "",
    ]
    if failed:
        body.append(
            f"**FAIL**: {', '.join(failed)} could not be set or did not stick. "
            f"No `{SETTINGS_FILE}` was written; later tests cannot run."
        )
    if warned:
        body.append(
            f"**WARN**: not exposed by the camera: {', '.join(warned)}. Any automatic "
            "behaviour behind it must show up in the linearity and drift tests."
        )
    body += [""] + md_table(HEADER, [r.cells() for r in rows])

    if status is Status.FAIL:
        run.write_json("camera_settings_rejected.json", settings)
    else:
        settings.save(run.path(SETTINGS_FILE))
        body += [
            "",
            f"Saved as `{SETTINGS_FILE}` (all settable controls, read back after "
            "streaming); later commands re-apply and verify it.",
        ]
        run.recommend(
            "camera_settings",
            SETTINGS_FILE,
            "controls",
            "locked controls, re-applied by every test",
        )

    for r in rows:
        if r.status is not Status.INFO:
            print(
                f"  {r.status:4}  {r.name:28} set={r.requested} read={r.immediate} "
                f"after={r.after_stream}  {r.note}"
            )
    run.section(
        "controls",
        TITLE,
        status,
        body,
        {
            "mode": list(mode),
            "fps_measured": fps,
            "exposure": args.exposure,
            "failed": failed,
            "absent": warned,
            "controls": {
                r.name: {
                    "set": r.requested,
                    "read": r.immediate,
                    "after": r.after_stream,
                    "status": r.status,
                }
                for r in rows
                if r.status is not Status.INFO
            },
        },
    )
    return status
