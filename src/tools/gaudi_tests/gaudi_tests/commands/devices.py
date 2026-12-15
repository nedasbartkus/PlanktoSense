# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``devices``: list video devices, formats and controls; flag the probable Gaudi camera."""

import argparse
import shutil
from collections.abc import Callable

from ..camera import CameraError, FormatMode, resolve_device
from ..devices import VideoDevice, find_node, pick_gaudi, scan
from ..run import Run, Status, md_table

TITLE = "Video devices"


def format_summary(formats: list[FormatMode]) -> list[str]:
    """One line per fourcc: ``YUYV: 1280x800 @ 10, 640x480 @ 30, ...`` (max fps per size)."""
    by_fourcc: dict[str, list[str]] = {}
    for f in formats:
        by_fourcc.setdefault(f.fourcc, []).append(f"{f.size} @ {f.max_fps:g}")
    return [f"{k}: {', '.join(v)}" for k, v in by_fourcc.items()]


def _kind(d: VideoDevice) -> str:
    if d.builtin:
        return "built-in (not opened)"
    return "capture" if d.identity.is_capture else "metadata"


def run(
    args: argparse.Namespace, run: Run, scan_fn: Callable[[], list[VideoDevice]] = scan
) -> Status:
    if shutil.which("v4l2-ctl") is None:
        run.section(
            "devices",
            TITLE,
            Status.FAIL,
            "`v4l2-ctl` not found: install v4l-utils (Arch: `pacman -S v4l-utils`).",
        )
        return Status.FAIL
    found = scan_fn()
    capture = [d for d in found if d.identity.is_capture]

    flagged: VideoDevice | None
    if args.device:
        try:
            flagged = find_node(found, resolve_device(args.device)[1])
        except CameraError as e:
            run.section("devices", TITLE, Status.FAIL, str(e))
            return Status.FAIL
    else:
        flagged = pick_gaudi(found)

    raw_dir = run.path("devices")
    raw_dir.mkdir(exist_ok=True)
    for d in found:
        for kind, text in d.raw.items():
            (raw_dir / f"{d.node.name}_{kind}.txt").write_text(text)
    run.write_json("devices.json", [d.to_dict() for d in found])

    body = md_table(
        ["node", "path", "name", "kind", "USB", "score", "Gaudi?"],
        [
            (
                d.node,
                d.path,
                d.name,
                _kind(d),
                f"{d.usb_id} {d.removable}",
                d.score,
                "**probably**" if d is flagged else "",
            )
            for d in found
        ],
    )
    body.append("")
    if flagged is not None:
        body.append(
            f"Probably the Gaudi camera: **{flagged.name}** at `{flagged.path}` "
            f"({'; '.join(flagged.reasons)})."
        )
    elif capture:
        body.append("Could not tell which camera is the spectrometer: pass `--device`.")
    body.append("")
    for d in capture:
        body += [f"### {d.name} ({d.node})", "", "Formats (max fps per size):", ""]
        body += [f"- {line}" for line in format_summary(d.formats)]
        body += ["", "Controls:", ""]
        body += md_table(
            ["control", "type", "range", "default", "value", "flags"],
            [
                (c.name, c.type, c.range_text(), c.default, c.value, ", ".join(c.flags))
                for c in d.controls.values()
            ],
        )
        body.append("")
    body.append("Raw `v4l2-ctl` output is in `devices/`.")

    for d in found:
        mark = "  <-- probably the Gaudi camera" if d is flagged else ""
        print(f"{d.node}  {d.name:30}  {d.path}{mark}")
        if d.identity.is_capture:
            for line in format_summary(d.formats):
                print(f"      {line}")

    if not capture:
        status = Status.FAIL
    elif flagged is None:
        status = Status.WARN
    else:
        status = Status.PASS
        run.recommend(
            "GAUDI_DEVICE",
            str(flagged.path),
            "devices",
            f"auto-detected: {flagged.name}; tests ask to confirm",
        )
    run.section(
        "devices",
        TITLE,
        status,
        body,
        {
            "devices": [
                {
                    "node": d.node,
                    "path": d.path,
                    "name": d.name,
                    "capture": d.identity.is_capture,
                    "score": d.score,
                }
                for d in found
            ],
            "gaudi": str(flagged.path) if flagged else None,
            "details": "devices.json",
        },
    )
    return status
