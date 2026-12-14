"""Short, low-speed TMC2209 bench test; run with ``python -m motor.manual_test``.

This only probes UART and sets VACTUAL. It does not configure motor current, chopper, or
microsteps; verify those settings and the driver's enable wiring before running a movement test.
"""

import argparse
import math
import os
import sys
import time

from motor.tmc2209 import TMC2209, velocity_value

MAX_STEPS_PER_SECOND = 200
MAX_RUN_SECONDS = 2


def _positive_float(value: str) -> float:
    parsed = float(value)
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError("must be a finite number greater than zero")
    return parsed


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be greater than zero")
    return parsed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", type=int, choices=(1, 2), required=True)
    parser.add_argument("--port", default=os.environ.get("TMC2209_PORT", "/dev/ttyS2"))
    parser.add_argument(
        "--baudrate",
        type=_positive_int,
        default=_positive_int(os.environ.get("TMC2209_BAUDRATE", "115200")),
    )
    parser.add_argument(
        "--clock-hz",
        type=_positive_int,
        default=_positive_int(os.environ.get("TMC2209_CLOCK_HZ", "12000000")),
    )
    parser.add_argument("--direction", choices=("forward", "reverse"), default="forward")
    parser.add_argument("--steps-per-second", type=_positive_float, default=100)
    parser.add_argument("--seconds", type=_positive_float, default=1)
    parser.add_argument(
        "--run",
        action="store_true",
        help="move briefly after a successful UART probe (otherwise probe only)",
    )
    args = parser.parse_args()

    if args.steps_per_second > MAX_STEPS_PER_SECOND:
        parser.error(f"--steps-per-second must not exceed {MAX_STEPS_PER_SECOND}")
    if args.seconds > MAX_RUN_SECONDS:
        parser.error(f"--seconds must not exceed {MAX_RUN_SECONDS}")

    velocity = velocity_value(args.steps_per_second, args.clock_hz)
    if velocity == 0:
        parser.error("--steps-per-second is too low for the selected TMC2209 clock")
    if args.direction == "reverse":
        velocity = -velocity

    os.environ.setdefault("TMC2209_LOCK_FILE", "/tmp/tmc2209-manual-test.lock")
    driver = TMC2209(args.port, args.address, args.baudrate, args.clock_hz)
    try:
        driver.probe()
    except OSError as exc:
        print(f"TMC2209 UART probe failed: {exc}", file=sys.stderr)
        return 1

    try:
        print(f"TMC2209 UART responded at {args.port}, address {args.address}.")
        if not args.run:
            print("Probe only; no movement requested. Add --run for a brief test.")
            return 0

        print(
            f"About to move {args.direction} at {args.steps_per_second:g} steps/s "
            f"for {args.seconds:g} s."
        )
        input(
            "Verify driver current/enable settings, secure the motor, clear the mechanism, "
            "then press Enter to run: "
        )
        driver.set_velocity(velocity)
        time.sleep(args.seconds)
        print("Test interval finished.")
    except KeyboardInterrupt:
        print("\nInterrupted; sending stop command.")
    finally:
        driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
