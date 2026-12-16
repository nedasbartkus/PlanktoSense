#!/usr/bin/env python3
"""
Mechatronics test script for the DFR0523 Digital Peristaltic Pump (Mainboard J6 / B_PUMP)
using ROCK 5B sysfs GPIO 113 (header pin 11, 50 Hz / 20 ms period).
"""

import argparse
import os
from pathlib import Path
import sys
import time

DEFAULT_GPIO_NUMBER = 113
PERIOD_SECONDS = 0.020  # 50 Hz (20 ms)
STOP_PULSE_US = 1500
CW_MAX_US = 500
CW_SLOW_US = 1400
CCW_SLOW_US = 1600
CCW_MAX_US = 2500
DEFAULT_FLOW_ML_S = 0.75  # >= 45 mL/min datasheet baseline


def write_attribute(path: Path, value: str) -> None:
    with path.open("w", encoding="ascii") as file:
        file.write(value)


def resolve_pulse_us(direction: str, speed: float, pulse_us: int | None) -> int:
    if pulse_us is not None:
        if not (500 <= pulse_us <= 2500):
            raise ValueError("--pulse-us must be between 500 and 2500.")
        return int(pulse_us)

    if not (0.0 <= speed <= 1.0):
        raise ValueError("--speed must be between 0.0 and 1.0.")

    d = direction.lower()
    if d == "stop" or speed == 0.0:
        return STOP_PULSE_US
    if d == "cw":
        return int(round(CW_SLOW_US - speed * (CW_SLOW_US - CW_MAX_US)))
    if d == "ccw":
        return int(round(CCW_SLOW_US + speed * (CCW_MAX_US - CCW_SLOW_US)))

    raise ValueError(f"Unsupported direction '{direction}'. Use cw, ccw, or stop.")


def send_pulse(value_fd: int, pulse_seconds: float, period_seconds: float = PERIOD_SECONDS) -> None:
    cycle_start = time.monotonic()

    os.lseek(value_fd, 0, os.SEEK_SET)
    os.write(value_fd, b"1")
    if pulse_seconds > 0:
        time.sleep(pulse_seconds)

    os.lseek(value_fd, 0, os.SEEK_SET)
    os.write(value_fd, b"0")

    remaining = cycle_start + period_seconds - time.monotonic()
    if remaining > 0:
        time.sleep(remaining)


def run_pulse_for(value_fd: int, pulse_us: int, duration: float) -> None:
    if duration <= 0:
        return
    pulse_seconds = pulse_us / 1_000_000.0
    end_time = time.monotonic() + duration
    while time.monotonic() < end_time:
        send_pulse(value_fd, pulse_seconds)


class SysfsGpio113Pump:
    def __init__(self, gpio_number: int = DEFAULT_GPIO_NUMBER) -> None:
        self.gpio_number = gpio_number
        self.gpio_path = Path(f"/sys/class/gpio/gpio{gpio_number}")
        self.exported_here = False
        self.value_fd: int | None = None

    def __enter__(self) -> "SysfsGpio113Pump":
        self.exported_here = not self.gpio_path.exists()
        if self.exported_here:
            write_attribute(Path("/sys/class/gpio/export"), str(self.gpio_number))

        deadline = time.monotonic() + 1.0
        while not self.gpio_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)

        if not self.gpio_path.exists():
            raise RuntimeError(f"GPIO {self.gpio_number} did not appear under /sys/class/gpio")

        write_attribute(self.gpio_path / "direction", "out")
        self.value_fd = os.open(self.gpio_path / "value", os.O_WRONLY)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        try:
            if self.value_fd is not None:
                run_pulse_for(self.value_fd, STOP_PULSE_US, 0.10)
                os.lseek(self.value_fd, 0, os.SEEK_SET)
                os.write(self.value_fd, b"0")
                os.close(self.value_fd)
                self.value_fd = None
        finally:
            if self.exported_here and self.gpio_path.exists():
                write_attribute(Path("/sys/class/gpio/unexport"), str(self.gpio_number))


def cmd_run(args: argparse.Namespace) -> None:
    pulse_us = resolve_pulse_us(args.dir, args.speed, args.pulse_us)
    print(
        f"[ENV PUMP] gpio={args.gpio} | dir={args.dir} | speed={args.speed:.2f} | "
        f"pulse={pulse_us} us | duration={args.duration:.2f}s"
    )
    with SysfsGpio113Pump(args.gpio) as pump:
        assert pump.value_fd is not None
        if args.duration is None:
            while True:
                run_pulse_for(pump.value_fd, pulse_us, 0.5)
        else:
            run_pulse_for(pump.value_fd, pulse_us, args.duration)
    print("[ENV PUMP] Done (stopped).")


def cmd_dose(args: argparse.Namespace) -> None:
    if args.ml <= 0:
        raise ValueError("--ml must be > 0.")
    if args.flow_ml_s <= 0:
        raise ValueError("--flow-ml-s must be > 0.")

    pulse_us = resolve_pulse_us(args.dir, args.speed, None)
    eff_speed = 0.0 if args.dir == "stop" else args.speed
    eff_rate = args.flow_ml_s * eff_speed
    if eff_rate <= 0:
        raise ValueError("Effective flow rate is 0 mL/s; choose cw/ccw with --speed > 0.")

    duration = args.ml / eff_rate
    print(
        f"[ENV PUMP DOSE] gpio={args.gpio} | target={args.ml:.2f} mL | dir={args.dir} | "
        f"speed={eff_speed:.2f} | rate={eff_rate:.3f} mL/s | est_time={duration:.2f}s | pulse={pulse_us} us"
    )
    with SysfsGpio113Pump(args.gpio) as pump:
        assert pump.value_fd is not None
        run_pulse_for(pump.value_fd, pulse_us, duration)
    print("[ENV PUMP DOSE] Done (stopped).")


def cmd_cycle(args: argparse.Namespace) -> None:
    steps = [
        ("CW (1000 us)", 1000),
        ("STOP (1500 us)", 1500),
        ("CCW (2000 us)", 2000),
        ("STOP (1500 us)", 1500),
    ]
    print(f"[ENV PUMP CYCLE] gpio={args.gpio} | wait={args.wait_sec:.2f}s | loops={args.loops or 'inf'}")
    with SysfsGpio113Pump(args.gpio) as pump:
        assert pump.value_fd is not None
        count = 0
        while args.loops is None or count < args.loops:
            count += 1
            for label, pulse_us in steps:
                print(f"  -> {label}")
                run_pulse_for(pump.value_fd, pulse_us, args.wait_sec)
    print("[ENV PUMP CYCLE] Done (stopped).")


def cmd_stop(args: argparse.Namespace) -> None:
    print(f"[ENV PUMP] Sending neutral stop pulse ({STOP_PULSE_US} us) on gpio={args.gpio}...")
    with SysfsGpio113Pump(args.gpio) as pump:
        assert pump.value_fd is not None
        run_pulse_for(pump.value_fd, STOP_PULSE_US, 0.20)
    print("[ENV PUMP] Stopped.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Mechatronics test CLI for DFR0523 peristaltic pump on ROCK 5B GPIO 113."
    )
    parser.add_argument("--gpio", type=int, default=DEFAULT_GPIO_NUMBER, help="Sysfs GPIO number (default: 113)")

    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Run pump at a direction/speed or pulse width")
    run_p.add_argument("--dir", choices=["cw", "ccw", "stop"], default="cw")
    run_p.add_argument("--speed", type=float, default=1.0)
    run_p.add_argument("--pulse-us", type=int, default=None)
    run_p.add_argument("--duration", type=float, default=2.0, help="Seconds to run (omit with --loop for continuous)")

    dose_p = sub.add_parser("dose", help="Dose a target volume in mL using calibrated flow rate")
    dose_p.add_argument("--ml", type=float, required=True)
    dose_p.add_argument("--dir", choices=["cw", "ccw", "stop"], default="cw")
    dose_p.add_argument("--speed", type=float, default=1.0)
    dose_p.add_argument("--flow-ml-s", type=float, default=DEFAULT_FLOW_ML_S)

    cycle_p = sub.add_parser("cycle", help="Cycle CW -> STOP -> CCW -> STOP")
    cycle_p.add_argument("--wait-sec", type=float, default=2.0)
    cycle_p.add_argument("--loops", type=int, default=None, help="Number of cycles (default: run until Ctrl+C)")

    sub.add_parser("stop", help="Send neutral stop pulse and leave GPIO low")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        if args.command == "run":
            cmd_run(args)
        elif args.command == "dose":
            cmd_dose(args)
        elif args.command == "cycle":
            cmd_cycle(args)
        elif args.command == "stop":
            cmd_stop(args)
    except KeyboardInterrupt:
        print("\n[ENV PUMP] Interrupted; stopped cleanly.")
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()