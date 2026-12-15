# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Shared steps of the camera tests: choose and confirm the camera (once per run), open it in
the working format with the locked controls."""

import argparse
from collections.abc import Callable
from typing import Any

from . import prompts
from .analysis.band import parse_rows
from .analysis.saturation import channel_max, saturated_fraction
from .camera import (
    Camera,
    CameraError,
    CameraSettings,
    FormatMode,
    Frames,
    ordered_targets,
    resolve_device,
)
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
        if dev is not None and dev.builtin:
            raise CameraError(f"{args.device} is a built-in camera; only USB cameras are used")
        if dev is None or not dev.identity.is_capture:
            raise CameraError(f"{args.device} ({node}) is not a video capture device")
    else:
        earlier = run.lookup("GAUDI_DEVICE")
        if earlier is not None:
            try:
                dev = find_node(found, resolve_device(earlier[0])[1])
            except CameraError:
                dev = None
            if dev is not None and dev.builtin:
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
    if not dev.by_id:
        print("  WARNING: no /dev/v4l/by-id link; the /dev/videoN number can change.")
    if not prompts.confirm(f"Run the tests on '{dev.name}'?"):
        raise prompts.Aborted("camera not confirmed")
    run.state["device"] = dev
    run.recommend("GAUDI_DEVICE", str(dev.path), "confirmed", f"{dev.name}, USB {dev.usb_id}")
    return dev


# ------------------------------------------------------------------ format and settings

SETTINGS_FILE = "camera_settings.json"

Mode = tuple[str, int, int, float]  # fourcc, width, height, fps


def default_mode(formats: list[FormatMode]) -> Mode:
    """Before ``format`` has run: the largest YUYV mode at its highest fps."""
    yuyv = [f for f in formats if f.fourcc == "YUYV"] or list(formats)
    if not yuyv:
        raise CameraError("the camera lists no formats")
    best = max(yuyv, key=lambda f: (f.width * f.height, f.max_fps))
    return best.fourcc, best.width, best.height, best.max_fps


def mode_from_dict(d: dict[str, Any]) -> Mode:
    return str(d["fourcc"]), int(d["width"]), int(d["height"]), float(d["fps"])


def working_mode(run: Run, dev: VideoDevice, settings: CameraSettings | None = None) -> Mode:
    """Recommended format (from ``format``), else the one in the settings, else the default."""
    rec = run.lookup("format")
    if rec is not None:
        return mode_from_dict(rec[0])
    if settings is not None:
        return settings.fourcc, settings.width, settings.height, settings.fps
    return default_mode(dev.formats)


def load_settings(run: Run) -> CameraSettings:
    path = run.lookup_file(SETTINGS_FILE)
    if path is None:
        raise CameraError(f"no {SETTINGS_FILE} in this or an earlier run: run `controls` first")
    return CameraSettings.load(path)


def open_camera(
    args: argparse.Namespace,
    run: Run,
    mode: Mode | None = None,
    overrides: dict[str, int] | None = None,
) -> Camera:
    """Confirmed camera, opened in the working (or given) mode with the locked controls.

    Controls come from ``camera_settings.json``, then recommended values of earlier tests
    (brightness, exposure), then ``--exposure``, then ``overrides``. Every control is read
    back: ``ControlError`` if one does not stick.
    """
    dev = choose_device(args, run)
    settings = load_settings(run)
    if mode is None:
        mode = working_mode(run, dev, settings)
    values = dict(settings.controls)
    for key, control in (("brightness", "brightness"), ("exposure", "exposure_time_absolute")):
        rec = run.lookup(key)
        if rec is not None and control in values:
            values[control] = int(rec[0])
    if getattr(args, "exposure", None) is not None:
        values["exposure_time_absolute"] = int(args.exposure)
    values.update(overrides or {})
    cam = Camera(dev.path)
    try:
        cam.open(*mode)
        cam.set_controls(ordered_targets(values))
    except CameraError:
        cam.close()
        raise
    run.state["controls"] = values
    run.state["mode"] = mode
    return cam


# ------------------------------------------------------------------ earlier results


class MissingPrerequisite(Exception):
    """An earlier test's result is needed (e.g. the band rows from ``locate``)."""


#: Frames dropped after a control change until ``settle`` has measured the real number.
DEFAULT_FLUSH = 4


def band_rows(
    args: argparse.Namespace, run: Run, required: bool = True
) -> tuple[tuple[int, int], str] | None:
    """``(rows, where from)``: ``--rows``, else ``GAUDI_ROWS`` from ``locate``."""
    if getattr(args, "rows", None):
        return tuple(args.rows), "--rows"  # type: ignore[return-value]
    rec = run.lookup("GAUDI_ROWS")
    if rec is not None:
        return parse_rows(rec[0]), rec[1]
    if required:
        raise MissingPrerequisite("no band rows: run `locate` first or pass --rows START:END")
    return None


def channel_mode(args: argparse.Namespace, run: Run) -> tuple[str, str]:
    if getattr(args, "channels", None):
        return args.channels, "--channels"
    rec = run.lookup("GAUDI_CHANNELS")
    if rec is not None:
        return str(rec[0]), rec[1]
    return "sum", "default"


def flush_count(run: Run) -> int:
    """Frames dropped after a control change: the measured flush count (``settle``), never
    fewer than ``DEFAULT_FLUSH`` (a margin for queued long-exposure frames)."""
    rec = run.lookup("flush_frames")
    return max(DEFAULT_FLUSH, int(rec[0])) if rec is not None else DEFAULT_FLUSH


def set_exposure(cam: Camera, run: Run, exposure: int) -> None:
    """Set and verify the exposure, then drop stale frames."""
    cam.set_controls({"exposure_time_absolute": int(exposure)})
    cam.flush(flush_count(run))


def exposure_limits(cam: Camera) -> tuple[int, int]:
    info = cam.ctl.controls()["exposure_time_absolute"]
    return int(info.min or 1), int(info.max or 10000)


def find_exposure(
    cam: Camera,
    run: Run,
    start: int,
    frames: int,
    rows: tuple[int, int] | None = None,
    max_exposure: int = 2000,
    target: float = 0.25,
) -> tuple[Frames, int, list[str]]:
    """Grab ``frames`` at a fixed exposure that neither saturates nor is too dim.

    This is a manual search done by the tool, not camera auto exposure: every step is set,
    read back and logged. Halves the exposure while any pixel (any channel) in ``rows`` is
    255, doubles it (up to ``max_exposure``) while the brightest channel stays below
    ``target`` x 255, and bisects once it has seen both (so it cannot oscillate).
    """
    lo, hi = exposure_limits(cam)
    cap = min(hi, max_exposure)
    exposure = min(max(int(start), lo), hi)
    dim: int | None = None  # longest exposure known to be unsaturated but too dim
    bright: int | None = None  # shortest exposure known to saturate
    log: list[str] = []
    for _ in range(12):
        set_exposure(cam, run, exposure)
        grabbed = cam.grab(frames)
        sat = saturated_fraction(grabbed.bgr, rows)
        peak = max(channel_max(grabbed.bgr, rows).values())
        log.append(
            f"exposure {exposure} ({exposure / 10:g} ms): max {peak}, saturated {sat * 100:.3f} %"
        )
        if sat > 0:
            bright = exposure
            nxt = int((dim * bright) ** 0.5) if dim else max(lo, exposure // 2)
        elif peak < target * 255 and exposure < cap:
            dim = exposure
            nxt = int((dim * bright) ** 0.5) if bright else min(cap, exposure * 2)
        else:
            return grabbed, exposure, log
        if nxt == exposure or (sat > 0 and exposure == lo):
            break
        exposure = nxt
    return grabbed, exposure, log


#: Instruction for every test that needs a steady (not hand-held) light.
STEADY_LIGHT = (
    "Set up a STEADY light that you do not touch during the test: prop the phone up and "
    "point the torch at a white sheet of paper a few cm from the fiber (a white phone "
    "screen is far too dim; the torch straight into the fiber saturates even at the "
    "shortest exposure). Check the level with `light` first"
)


def spectrum_cols(run: Run) -> tuple[int, int] | None:
    """Columns of the main (first-order) spectrum from ``locate``, if known."""
    rec = run.lookup("spectrum_extent")
    return parse_rows(rec[0]) if rec is not None else None


def rows_window(band: tuple[int, int], counts: list[int], height: int) -> tuple[int, int]:
    """Smallest row range that contains every centred row set of ``counts``."""
    from .analysis.band import centered_rows

    spans = [centered_rows(band, n, height) for n in counts]
    return min(a for a, _ in spans), max(b for _, b in spans)
