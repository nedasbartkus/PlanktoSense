# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""``format``: real fps and frame-to-frame noise of every format and resolution.

Runs with the locked controls of ``camera_settings.json`` at a short exposure (10 ms), so the
exposure does not limit the frame rate. Recommends YUYV (uncompressed) at the widest
resolution whose measured fps is acceptable (``--min-fps``).
"""

import argparse
from dataclasses import asdict, dataclass, field

from .. import plots, prompts
from ..analysis.noise import frame_noise
from ..camera import Camera, CameraError, ControlError, ordered_targets
from ..run import Run, Status, md_table
from ..session import choose_device, load_settings

TITLE = "Formats and frame rates"
#: Short exposure for this test: 100 x 100 us = 10 ms (below the 33 ms frame time at 30 fps).
FORMAT_EXPOSURE = 100
#: Measured fps may fall this far below --min-fps and still count (timing jitter).
FPS_TOLERANCE = 0.95
#: Below this lit mean (uint8 DN) the scene is too dark for the noise numbers to mean much.
MIN_LIT_MEAN = 10.0


@dataclass
class ModeResult:
    fourcc: str
    width: int
    height: int
    nominal_fps: float
    measured_fps: float = 0.0
    error: str = ""
    noise: dict[str, float | int] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.error

    @property
    def label(self) -> str:
        return f"{self.fourcc} {self.width}x{self.height}"

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def recommend_format(
    results: list[ModeResult], min_fps: float
) -> tuple[ModeResult | None, Status, str]:
    """YUYV at the widest resolution with acceptable fps (PASS); else the fastest YUYV (WARN)."""
    yuyv = [r for r in results if r.ok and r.fourcc == "YUYV"]
    fast = [r for r in yuyv if r.measured_fps >= FPS_TOLERANCE * min_fps]
    if fast:
        best = max(fast, key=lambda r: (r.width, r.height, r.measured_fps))
        return best, Status.PASS, f"widest YUYV mode with >= {min_fps:g} fps"
    if yuyv:
        best = max(yuyv, key=lambda r: (r.measured_fps, r.width, r.height))
        return best, Status.WARN, f"no YUYV mode reaches {min_fps:g} fps; fastest YUYV mode"
    return None, Status.FAIL, "no YUYV mode could be opened"


def run(args: argparse.Namespace, run: Run) -> Status:
    dev = choose_device(args, run)
    settings = load_settings(run)
    fourccs = [f.strip().upper() for f in args.formats.split(",") if f.strip()]
    modes = [m for m in dev.formats if m.fourcc in fourccs]
    if not modes:
        run.section("format", TITLE, Status.FAIL, f"the camera lists none of {fourccs}")
        return Status.FAIL
    controls = {**settings.controls, "exposure_time_absolute": FORMAT_EXPOSURE}
    prompts.wait_enter(
        "Point a steady light (phone flashlight or daylight) at the fiber input and keep "
        f"everything still for about {len(modes) * (args.frames / 10 + 2) / 60:.0f} min"
    )

    results: list[ModeResult] = []
    raw: dict[str, object] = {}
    for m in modes:
        r = ModeResult(m.fourcc, m.width, m.height, m.max_fps)
        print(f"  {r.label} @ {m.max_fps:g} fps ...", end=" ", flush=True)
        cam = Camera(dev.path)
        try:
            cam.open(m.fourcc, m.width, m.height, m.max_fps)
            # Re-apply and verify on every open: a ControlError here aborts the test (FAIL).
            cam.set_controls(ordered_targets(controls))
            cam.flush(5)
            frames = cam.grab(args.frames)
        except ControlError:
            cam.close()
            raise
        except CameraError as e:
            r.error = str(e)
            print(f"error: {e}")
            results.append(r)
            cam.close()
            continue
        cam.close()
        r.measured_fps = frames.fps
        r.noise = frame_noise(frames.bgr).to_dict()
        if args.save_raw:
            raw[f"{m.fourcc}_{m.width}x{m.height}"] = frames.bgr[:5]
        print(
            f"{r.measured_fps:.2f} fps, noise {r.noise['noise_lit']:.2f} DN "
            f"(lit mean {r.noise['mean_lit']:.1f})"
        )
        results.append(r)

    prompts.release("done: you can put the light down")
    best, status, why = recommend_format(results, args.min_fps)
    dark_scene = best is not None and float(best.noise.get("mean_lit", 0.0)) < MIN_LIT_MEAN
    if dark_scene:
        status = Status.worst([status, Status.WARN])
    rows = [
        (
            r.label,
            r.nominal_fps,
            round(r.measured_fps, 2),
            r.noise.get("mean_lit"),
            r.noise.get("noise_lit"),
            r.noise.get("snr_lit"),
            r.noise.get("saturated_fraction"),
            "**recommended**" if r is best else (r.error or ""),
        )
        for r in results
    ]
    header = [
        "mode",
        "nominal fps",
        "measured fps",
        "lit mean",
        "lit noise (DN)",
        "lit SNR",
        "saturated frac",
        "note",
    ]
    run.write_csv(
        "format.csv",
        header[:-1] + ["error"],
        [row[:-1] + (r.error,) for row, r in zip(rows, results, strict=True)],
    )
    if raw:
        run.save_npz("format_frames.npz", **raw)
    # YUYV first (the recommended family), then largest resolution first.
    ok = sorted(
        (r for r in results if r.ok),
        key=lambda r: (r.fourcc != "YUYV", r.fourcc, -r.width * r.height),
    )
    if ok:
        plots.bars(
            run.path("format_fps.png"),
            [r.label for r in ok],
            [r.measured_fps for r in ok],
            "Measured frame rate per mode",
            "fps",
            groups=[r.fourcc for r in ok],
            reference=args.min_fps,
            reference_label=f"min {args.min_fps:g} fps",
        )
        plots.bars(
            run.path("format_noise.png"),
            [r.label for r in ok],
            [float(r.noise["noise_lit"]) for r in ok],
            "Frame-to-frame noise on lit pixels (gray, uint8 DN)",
            "temporal std (DN)",
            groups=[r.fourcc for r in ok],
        )

    body = [
        f"Steady light, exposure {FORMAT_EXPOSURE / 10:g} ms, {args.frames} frames per mode, "
        "locked controls from `camera_settings.json`. Noise = temporal std of the gray image "
        'on unsaturated pixels brighter than 20 % of the brightest ("lit").',
        "",
        *md_table(header, rows),
        "",
        "MJPG noise is not comparable one-to-one: compression smooths noise and adds block "
        "artefacts. YUYV is uncompressed (but chroma is shared by pixel pairs).",
        "",
        "![fps](format_fps.png)",
        "![noise](format_noise.png)",
    ]
    if best is not None:
        mode = {
            "fourcc": best.fourcc,
            "width": best.width,
            "height": best.height,
            "fps": best.nominal_fps,
        }
        run.recommend("format", mode, "format", f"{why}; {best.measured_fps:.2f} fps measured")
        body.insert(0, f"Recommended: **{best.label} at {best.nominal_fps:g} fps** ({why}).\n")
    else:
        body.insert(0, f"**{why}**\n")
    if dark_scene:
        body.insert(
            1,
            f"**WARN**: the scene was too dark (lit mean below {MIN_LIT_MEAN:g} DN): "
            "the noise columns are meaningless; repeat with a brighter steady light.\n",
        )
    run.section(
        "format",
        TITLE,
        status,
        body,
        {
            "modes": [r.to_dict() for r in results],
            "recommended": best.label if best else None,
            "exposure": FORMAT_EXPOSURE,
        },
    )
    return status
