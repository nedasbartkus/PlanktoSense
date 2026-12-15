# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Shared steps of the camera tests: choose and confirm the camera once per run."""

import argparse
from collections.abc import Callable

from . import prompts
from .camera import CameraError, resolve_device
from .devices import VideoDevice, find_node, pick_gaudi, scan
from .run import Run


def describe(dev: VideoDevice) -> str:
    lines = [
        f"  name      : {dev.name}",
        f"  path      : {dev.path}",
        f"  node      : {dev.node}",
        f"  USB       : {dev.usb_id or '?'} ({dev.removable})",
        f"  why       : {'; '.join(dev.reasons)}",
    ]
    return "\n".join(lines)


def choose_device(
    args: argparse.Namespace,
    run: Run,
    scan_fn: Callable[[], list[VideoDevice]] = scan,
) -> VideoDevice:
    """The camera to test: ``--device``, else the one confirmed earlier, else auto-detected.

    Always prints its name and asks for confirmation (once per run). Raises ``CameraError`` if
    the camera is missing or ambiguous and ``prompts.Aborted`` if the user says no.
    """
    if "device" in run.state:
        return run.state["device"]  # type: ignore[no-any-return]
    found = scan_fn()
    dev: VideoDevice | None = None
    if args.device:
        _, node = resolve_device(args.device)
        dev = find_node(found, node)
        if dev is None or not dev.identity.is_capture:
            raise CameraError(f"{args.device} ({node}) is not a video capture device")
    else:
        earlier = run.lookup("GAUDI_DEVICE")
        if earlier is not None:
            try:
                dev = find_node(found, resolve_device(earlier[0])[1])
            except CameraError:
                dev = None
        if dev is None:
            dev = pick_gaudi(found)
        if dev is None:
            raise CameraError(
                "cannot tell which camera is the Gaudi spectrometer: run `devices`, then pass "
                "--device /dev/v4l/by-id/..."
            )

    print("\nCamera to test:")
    print(describe(dev))
    if dev.score < 0:
        print("  WARNING: this looks like the laptop's built-in webcam, not the spectrometer.")
    if not dev.by_id:
        print("  WARNING: no /dev/v4l/by-id link; the /dev/videoN number can change.")
    if not prompts.confirm(f"Run the tests on '{dev.name}'?"):
        raise prompts.Aborted("camera not confirmed")
    run.state["device"] = dev
    run.recommend("GAUDI_DEVICE", str(dev.path), "confirmed", f"{dev.name}, USB {dev.usb_id}")
    return dev
