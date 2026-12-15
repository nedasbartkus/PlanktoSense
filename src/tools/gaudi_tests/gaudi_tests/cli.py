# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Command line: ``python -m gaudi_tests <command> [options]``.

Every command writes to ``results/<UTC timestamp>/`` (``report.md``, ``summary.json``, plots,
CSV). Values found by earlier commands (camera settings, band rows, exposure, ...) are taken
from this run, ``--from RUN`` or the newest earlier run; command-line options override them.
"""

import argparse
import importlib
import sys
from collections.abc import Callable
from pathlib import Path

from . import prompts
from .camera import CameraError
from .prompts import Aborted
from .run import Run, Status
from .session import MissingPrerequisite

DEFAULT_RESULTS = Path(__file__).resolve().parents[1] / "results"

#: name -> (module under gaudi_tests.commands, one-line help). Order = order of ``all``.
COMMANDS: dict[str, tuple[str, str]] = {
    "devices": ("devices", "list video devices, formats and controls; flag the Gaudi camera"),
    "controls": ("controls", "lock manual exposure/WB/gamma/...; check that controls stick"),
    "format": ("fmt", "measure fps and frame noise per format/resolution"),
    "locate": ("locate", "find the spectrum band rows, orientation and extent (torch on paper)"),
    "dark": ("dark", "dark level, zero clipping, hot pixels; brightness sweep (fiber covered)"),
    "noise": ("noise", "SNR vs band height and vs frames averaged (steady light)"),
    "linearity": ("linearity", "exposure sweep: linearity, gamma, saturation, working exposure"),
    "channels": ("channels", "compare R, G, B, gray, sum and Y channel modes"),
    "settle": ("settle", "frames to settle after a light step and an exposure change"),
    "drift": ("drift", "band integral and dark level over time"),
    "peaks": ("peaks", "find peaks and dips in a saved or live spectrum"),
    "wavelength": ("wavelength", "assign known wavelengths, fit a PROVISIONAL calibration"),
    "record": ("record", "save raw frames + band spectra + settings to .npz"),
    "light": ("light", "live light-level check while you position the light (not in all)"),
    "all": ("all", "run devices ... drift in order, in one results folder"),
}
ALL_SEQUENCE = list(COMMANDS)[:10]


def control_assignment(text: str) -> tuple[str, int]:
    """``NAME=VALUE`` (integer value) for ``controls --set``."""
    name, sep, value = text.partition("=")
    try:
        if not sep or not name.strip():
            raise ValueError
        return name.strip(), int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected NAME=INTEGER, got {text!r}") from None


def _int_list(text: str) -> list[int]:
    try:
        return [int(x) for x in text.split(",") if x.strip()]
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected comma-separated integers: {text!r}") from None


def _rows(text: str) -> tuple[int, int]:
    try:
        a, b = (int(x) for x in text.split(":"))
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected START:END, got {text!r}") from None
    if not 0 <= a < b:
        raise argparse.ArgumentTypeError(f"need 0 <= START < END, got {text!r}")
    return a, b


def _common(save_raw: bool = True) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group("common options")
    g.add_argument(
        "--device",
        help="camera path, preferably /dev/v4l/by-id/...; bare indexes are refused "
        "(default: auto-detect, then confirm)",
    )
    g.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS, help="results root")
    g.add_argument(
        "--from",
        dest="from_run",
        type=Path,
        help="take earlier values from this run folder (default: newest run that has them)",
    )
    if save_raw:
        g.add_argument("--save-raw", action="store_true", help="also save raw frames as .npz")
    g.add_argument(
        "--countdown",
        type=int,
        default=5,
        help="seconds between pressing Enter and the start of a capture (default 5)",
    )
    return p


def _capture() -> argparse.ArgumentParser:
    """Options for commands that read the band spectrum (override earlier results)."""
    p = argparse.ArgumentParser(add_help=False)
    g = p.add_argument_group("capture overrides")
    g.add_argument("--rows", type=_rows, help="band rows START:END (default: from locate)")
    g.add_argument(
        "--exposure",
        type=int,
        help="exposure_time_absolute in 100 us units (default: from linearity, else controls)",
    )
    g.add_argument(
        "--channels",
        choices=("R", "G", "B", "gray", "sum", "Y"),
        help="channel mode for the band spectrum (default: from channels, else sum)",
    )
    return p


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m gaudi_tests",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    common = _common()
    capture = _capture()

    def add(name: str, *parents: argparse.ArgumentParser) -> argparse.ArgumentParser:
        return sub.add_parser(
            name, help=COMMANDS[name][1], description=COMMANDS[name][1], parents=list(parents)
        )

    add("devices", _common(save_raw=False))

    p = add("controls", common)
    p.add_argument(
        "--set",
        action="append",
        type=control_assignment,
        metavar="NAME=VALUE",
        help="override a locked value or set another control, e.g. saturation=0 (repeatable)",
    )
    p.add_argument(
        "--exposure",
        type=int,
        default=100,
        help="manual exposure, 100 us units (default 100 = 10 ms)",
    )
    p.add_argument(
        "--wb-temperature",
        type=int,
        help="fixed white balance temperature in K (default: camera default)",
    )
    p.add_argument(
        "--stick-seconds",
        type=float,
        default=10.0,
        help="stream this long before the second read-back",
    )

    p = add("format", common)
    p.add_argument("--min-fps", type=float, default=10.0, help="lowest acceptable fps")
    p.add_argument("--frames", type=int, default=60, help="frames per mode")
    p.add_argument("--formats", default="YUYV,MJPG", help="fourccs to test")

    p = add("locate", common, capture)
    p.add_argument(
        "--threshold",
        type=float,
        default=0.5,
        help="band = rows above this fraction of the row-profile maximum",
    )
    p.add_argument("--frames", type=int, default=16, help="frames averaged")

    p = add("dark", common, capture)
    p.add_argument("--frames", type=int, default=100)
    p.add_argument("--no-sweep", action="store_true", help="skip the brightness sweep")
    p.add_argument(
        "--hot-sigma",
        type=float,
        default=6.0,
        help="hot pixel = dark mean above median + this many robust sigmas",
    )

    p = add("noise", common, capture)
    p.add_argument(
        "--frames", type=int, default=512, help="frames recorded (>= 8 x the largest n_average)"
    )
    p.add_argument("--row-counts", type=_int_list, default=[1, 5, 10, 20, 40])
    p.add_argument("--averages", type=_int_list, default=[1, 4, 16, 64])

    p = add("linearity", common, capture)
    p.add_argument("--steps", type=int, default=8, help="exposure steps (>= 8)")
    p.add_argument("--frames", type=int, default=8, help="frames averaged per step")
    p.add_argument("--window", type=int, default=5, help="pixel window width (columns)")
    p.add_argument(
        "--alt-gamma", type=int, default=400, help="second gamma value for the repeat sweep"
    )
    p.add_argument("--no-gamma-repeat", action="store_true")

    p = add("channels", common, capture)
    p.add_argument("--frames", type=int, default=64)

    p = add("settle", common, capture)
    p.add_argument("--cycles", type=int, default=3, help="cover/uncover cycles")
    p.add_argument("--phase-seconds", type=float, default=4.0, help="seconds per phase")
    p.add_argument("--tolerance", type=float, default=0.02, help="settled = within this fraction")
    p.add_argument("--fast", action="store_true", help="use YUYV 640x480 at 30 fps")

    p = add("drift", common, capture)
    p.add_argument("--interval", type=float, default=10.0, help="seconds between spectra")
    p.add_argument("--duration", type=float, default=15.0, help="minutes")
    p.add_argument("--frames", type=int, default=16, help="frames averaged per point")

    p = add("peaks", common, capture)
    p.add_argument("--input", type=Path, help="saved spectrum (.csv or .npz); default: live")
    p.add_argument("--frames", type=int, default=64, help="frames averaged (live)")
    p.add_argument(
        "--prominence",
        type=float,
        default=0.02,
        help="minimum prominence as a fraction of the spectrum maximum",
    )
    p.add_argument("--smooth", type=int, default=5, help="moving-average width (px)")
    p.add_argument(
        "--all-columns",
        action="store_true",
        help="search the whole width, not only the main spectrum (e.g. the second order)",
    )

    p = add("wavelength", common, capture)
    p.add_argument("--input", type=Path, help="saved spectrum (.csv or .npz); default: live")
    p.add_argument("--frames", type=int, default=64, help="frames averaged (live)")
    p.add_argument(
        "--points",
        help="non-interactive: PIXEL:NM,PIXEL:NM,... (NM may be a line key, e.g. 512.4:D) "
        "or a wavelength_points.csv",
    )
    p.add_argument("--prominence", type=float, default=0.02, help="as for peaks")
    p.add_argument("--smooth", type=int, default=5, help="as for peaks")
    p.add_argument("--all-columns", action="store_true", help="as for peaks")
    p.add_argument("--degree", type=int, default=3, help="maximum polynomial degree")
    p.add_argument("--version", dest="cal_version", help="calibration version label")

    p = add("record", _common(save_raw=False), capture)
    p.add_argument("--frames", type=int, default=30)
    p.add_argument("--label", default="", help="free text stored with the recording")

    p = add("light", _common(save_raw=False), capture)
    p.add_argument("--seconds", type=float, default=60.0, help="how long to show the level")

    p = add("all", _common())
    p.add_argument(
        "--set",
        action="append",
        type=control_assignment,
        metavar="NAME=VALUE",
        help="passed on to `controls` (repeatable)",
    )
    p.add_argument(
        "--skip",
        type=lambda s: [x for x in s.split(",") if x],
        default=[],
        help=f"comma-separated commands to skip ({', '.join(ALL_SEQUENCE)})",
    )
    p.add_argument("--drift-duration", type=float, default=15.0, help="drift minutes")
    p.add_argument("--drift-interval", type=float, default=10.0, help="drift interval (s)")
    return parser


def command_defaults(
    parser: argparse.ArgumentParser, name: str, base: argparse.Namespace
) -> argparse.Namespace:
    """Default options of ``name``, with the common options taken from ``base`` (for ``all``)."""
    args = parser.parse_args([name])
    for key in ("device", "results_dir", "from_run", "save_raw", "countdown"):
        if hasattr(base, key) and hasattr(args, key):
            setattr(args, key, getattr(base, key))
    return args


def load_command(name: str) -> Callable[[argparse.Namespace, Run], Status]:
    module_name = f"{__package__}.commands.{COMMANDS[name][0]}"
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        if e.name == module_name:
            raise NotImplementedError(f"command {name!r} is not implemented yet") from None
        raise
    return module.run  # type: ignore[no-any-return]


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    args.parser = parser
    prompts.countdown_s = max(0, int(getattr(args, "countdown", prompts.countdown_s)))
    try:
        handler = load_command(args.command)
    except NotImplementedError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    run = Run(args.results_dir, previous=args.from_run)
    print(f"results: {run.dir}")
    try:
        status = handler(args, run)
    except Aborted as e:
        print(f"\naborted: {e}", file=sys.stderr)
        return 130
    except (CameraError, MissingPrerequisite) as e:
        # ControlError included: a control that does not stick is a FAIL, never ignored.
        print(f"\nFAIL: {e}", file=sys.stderr)
        run.section(args.command, args.command, Status.FAIL, f"{type(e).__name__}: {e}")
        return 1
    except KeyboardInterrupt:
        print("\naborted (Ctrl-C); partial results are in the run folder", file=sys.stderr)
        return 130
    print(f"\n{args.command}: {status}  ->  {run.path('report.md')}")
    return 0 if status in (Status.PASS, Status.INFO, Status.WARN) else 1
