# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``record``: raw frames + band spectra + settings in one ``recording.npz``, at the working
settings (what ``GaudiLabsFrameSource`` would use), for later offline analysis.

Arrays: ``frames`` (N, H, W, 3) BGR uint8, ``y`` (N, H, W) raw YUYV luma (YUYV only), ``t``
(N,) monotonic capture times (s), ``spectra`` (N, W) band spectrum per frame (mode
``GAUDI_CHANNELS``), ``spectrum`` (W,) their mean, ``columns`` (W,) full-frame columns,
``rows`` band (start, end), ``settings`` / ``recommended`` (JSON strings), ``label``. A
``spectrum.csv`` of the mean is written too: ``peaks --input`` and ``wavelength --input`` read
either file.
"""

import argparse
import json

import numpy as np

from .. import plots, prompts
from ..analysis.band import band_spectrum
from ..analysis.saturation import saturated_any
from ..run import Run, Status, to_jsonable
from ..session import band_rows, channel_mode, flush_count, open_camera

TITLE = "Recording"


def run(args: argparse.Namespace, run: Run) -> Status:
    found = band_rows(args, run, required=False)
    band = found[0] if found else None
    mode, mode_src = channel_mode(args, run)
    with open_camera(args, run) as cam:
        prompts.wait_enter(
            "Set up what to record (sample, light), then keep everything still"
            + (f" ({args.label})" if args.label else "")
        )
        cam.flush(flush_count(run))
        frames = cam.grab(args.frames)
        settings = cam.settings(run.state["controls"])
    prompts.release("done")

    rows = band or (0, frames.bgr.shape[1])
    spectra = band_spectrum(
        frames.bgr[:, rows[0] : rows[1]],
        (0, rows[1] - rows[0]),
        mode,
        None if frames.y is None else frames.y[:, rows[0] : rows[1]],
    )
    spectrum = spectra.mean(axis=0)
    columns = np.arange(spectrum.size, dtype=np.float64)
    sat = saturated_any(frames.bgr, rows)
    recommended = {k: v["value"] for k, v in run.summary["recommended"].items()}
    for key in ("GAUDI_ROWS", "GAUDI_CHANNELS", "exposure", "wavelength_calibration"):
        rec = run.lookup(key)
        if rec is not None:
            recommended.setdefault(key, rec[0])
    run.save_npz(
        "recording.npz",
        frames=frames.bgr,
        y=frames.y if frames.y is not None else np.zeros(0, np.uint8),
        t=frames.t,
        spectra=spectra,
        spectrum=spectrum,
        columns=columns,
        rows=np.asarray(rows),
        mode=mode,
        settings=json.dumps(to_jsonable(settings.to_dict())),
        recommended=json.dumps(to_jsonable(recommended)),
        label=args.label,
    )
    run.write_csv("spectrum.csv", ["column", "value"], zip(columns, spectrum, strict=True))
    plots.lines(
        run.path("recording.png"),
        columns,
        {"mean band spectrum": spectrum},
        f"Recorded band spectrum ({len(frames)} frames, rows {rows[0]}:{rows[1]}, `{mode}`)",
        "column (px)",
        "signal (DN)",
    )

    warnings = []
    if band is None:
        warnings.append("no band rows (run `locate`): spectra use the whole frame height")
    if sat.any():
        warnings.append(f"{int(sat.sum())} saturated pixels in the band rows")
    status = Status.WARN if warnings else Status.INFO
    size_mb = run.path("recording.npz").stat().st_size / 1e6
    body = [
        f"`recording.npz` ({size_mb:.1f} MB): {len(frames)} frames "
        f"{settings.fourcc} {settings.width}x{settings.height} at {frames.fps:.1f} fps, exposure "
        f"{settings.exposure} ({(settings.integration_time_us or 0) / 1000:g} ms), band rows "
        f"{rows[0]}:{rows[1]}, mode `{mode}` ({mode_src})"
        + (f", label: {args.label}" if args.label else "")
        + ".",
        "",
        *[f"**WARN**: {x}" for x in warnings],
        "",
        "![recording](recording.png)",
    ]
    run.section(
        "record",
        TITLE,
        status,
        body,
        {
            "frames": len(frames),
            "fps": frames.fps,
            "rows": rows,
            "mode": mode,
            "label": args.label,
            "saturated_pixels": int(sat.sum()),
            "settings": settings.to_dict(),
            "warnings": warnings,
        },
    )
    print(f"  {len(frames)} frames -> {run.path('recording.npz')} ({size_mb:.1f} MB)")
    return status
