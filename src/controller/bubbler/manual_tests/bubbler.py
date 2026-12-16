#!/usr/bin/env python3
"""
Manual Test CLI for the Mini Vacuum / Air Pump (Bubbler)
Driven by a TI DRV8231A Brushed DC H-Bridge on ROCK 5B gpiochip3:
  - Line 15 (GPIO3_B7) -> DRV8231A IN1
  - Line 16 (GPIO3_C0) -> DRV8231A IN2

Hardware & Operating Limits (H34475 Air Pump + DRV8231A):
- Pump motor: Brushed DC diaphragm air pump, 6 V DC nominal (4 - 7 V DC range)
- Rated current: ~250 mA | Max free-air flow: ~3.2 L/min (at 6 V)
- Driver: TI DRV8231A H-bridge (IN1 / IN2 logic inputs, 3.3 V compatible)
    - IN1=1, IN2=0 -> Forward (blow / bubble)
    - IN1=0, IN2=1 -> Reverse (note: diaphragm pumps are unidirectional; use forward for airflow)
    - IN1=1, IN2=1 -> Active brake (outputs shorted low)
    - IN1=0, IN2=0 -> Coast / low-power sleep mode
- PWM duty cycle (--duty): 0..100 % (software PWM via gpioset; use <100% if VM is above 6-7 V or to throttle airflow)

Parameter Overview:
  Parameter        | Commands           | Range / Options   | Default     | Description
  -----------------|--------------------|-------------------|-------------|------------------------------------------------------------
  --chip           | Global             | gpiochip name/int | gpiochip3   | GPIO chip containing the DRV8231A control lines
  --in1-line       | Global             | Line offset (int) | 15          | Line offset for DRV8231A IN1 (GPIO3_B7 -> line 15)
  --in2-line       | Global             | Line offset (int) | 16          | Line offset for DRV8231A IN2 (GPIO3_C0 -> line 16)
  --swap-pins      | Global             | Flag              | False       | Swap IN1 and IN2 if polarity is inverted on the board
  --duration       | run, pulse         | Seconds (float)   | 3.0         | Run duration in seconds
  --duty           | run, pulse         | 1..100 (%)        | 100.0       | PWM duty cycle % (100 = continuous DC ON; <100 = pulsed PWM)
  --pwm-hz         | run, pulse         | 10..500 Hz        | 50.0        | Software PWM frequency when --duty < 100
  --reverse        | run                | Flag              | False       | Drive IN1=0, IN2=1 instead of forward (electrical check only)
  --on-sec         | pulse              | Seconds (float)   | 0.5         | ON time per burst cycle in `pulse` mode
  --off-sec        | pulse              | Seconds (float)   | 0.5         | OFF time per burst cycle in `pulse` mode
  --cycles         | pulse              | Integer >= 1      | 5           | Number of ON/OFF bubble bursts in `pulse` mode

Quick Mechatronics Test Commands:
  1. Check GPIO/libgpiod status for lines 15 & 16:
     python3 bubbler.py status

  2. Check resolved GPIO chip, lines, and libgpiod version:
     python3 bubbler.py info

  3. Run bubbler continuously at 100% for 3 seconds:
     python3 bubbler.py run --duration 3.0

  4. Run at 50% duty cycle (useful to throttle airflow or limit average power):
     python3 bubbler.py run --duration 5.0 --duty 50

  5. Run intermittent bubble bursts (5 cycles of 0.5s ON / 0.5s OFF):
     python3 bubbler.py pulse --cycles 5 --on-sec 0.5 --off-sec 0.5

  6. Stop & put DRV8231A into coast/sleep (IN1=0, IN2=0):
     python3 bubbler.py stop
"""

import argparse
import re
import shutil
import signal
import subprocess
import sys
import time

# ROCK 5B gpiochip3 defaults:
# GPIO3_B7 -> line 15 (1*8 + 7 = 15) -> IN1
# GPIO3_C0 -> line 16 (2*8 + 0 = 16) -> IN2
DEFAULT_CHIP = "gpiochip3"
DEFAULT_IN1_LINE = 15
DEFAULT_IN2_LINE = 16


def get_gpiod_major_version(gpioset_bin: str) -> int:
    """Detect whether libgpiod CLI is v1 or v2+."""
    res = subprocess.run([gpioset_bin, "--version"], capture_output=True, text=True, check=False)
    out = (res.stdout + " " + res.stderr).strip()
    match = re.search(r"v?(\d+)\.\d+", out)
    if match:
        return int(match.group(1))
    return 2


def resolve_gpio_mapping(args: argparse.Namespace) -> tuple[str, int, int, str]:
    chip = args.chip if args.chip is not None else DEFAULT_CHIP
    in1 = args.in1_line if args.in1_line is not None else DEFAULT_IN1_LINE
    in2 = args.in2_line if args.in2_line is not None else DEFAULT_IN2_LINE

    if args.swap_pins:
        in1, in2 = in2, in1

    source = "CLI override" if (
        args.chip is not None or args.in1_line is not None or args.in2_line is not None
    ) else "RK3588 default (GPIO3_B7=15, GPIO3_C0=16)"

    return chip, in1, in2, source


def ensure_gpioset() -> tuple[str, int]:
    gpioset = shutil.which("gpioset")
    if not gpioset:
        print("[FAIL] `gpioset` not found. Install libgpiod tools: sudo apt-get install -y gpiod")
        sys.exit(1)
    return gpioset, get_gpiod_major_version(gpioset)


def set_hbridge_pulse(
    gpioset_bin: str,
    gpiod_major: int,
    chip: str,
    in1_line: int,
    in2_line: int,
    in1_val: int,
    in2_val: int,
    hold_sec: float = 0.01,
) -> None:
    """Set IN1 and IN2 simultaneously for `hold_sec` seconds (compatible with libgpiod v1 & v2)."""
    if gpiod_major >= 2:
        # In libgpiod v2, `gpioset -c <chip> <line>=<val> ...` holds lines until terminated.
        cmd = [gpioset_bin, "-c", chip, f"{in1_line}={in1_val}", f"{in2_line}={in2_val}"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(max(0.001, hold_sec))
            if proc.poll() is not None and proc.returncode != 0:
                err = (proc.stderr.read() if proc.stderr else "").strip()
                print(f"[FAIL] gpioset failed ({' '.join(cmd)}): {err}")
                sys.exit(1)
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    else:
        cmd = [gpioset_bin, chip, f"{in1_line}={in1_val}", f"{in2_line}={in2_val}"]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            err = res.stderr.strip() or res.stdout.strip()
            print(f"[FAIL] gpioset failed ({' '.join(cmd)}): {err}")
            sys.exit(1)
        if hold_sec > 0:
            time.sleep(hold_sec)


def drive_for_duration(
    gpioset_bin: str,
    gpiod_major: int,
    chip: str,
    in1_line: int,
    in2_line: int,
    duration: float,
    duty: float,
    pwm_hz: float,
    reverse: bool = False,
) -> None:
    if duration <= 0:
        return
    if not (0.0 < duty <= 100.0):
        print("[FAIL] --duty must be between 0 (exclusive) and 100.")
        sys.exit(1)

    active_in1, active_in2 = (0, 1) if reverse else (1, 0)

    try:
        if duty >= 100.0:
            set_hbridge_pulse(
                gpioset_bin, gpiod_major, chip, in1_line, in2_line, active_in1, active_in2, hold_sec=duration
            )
            return

        period = 1.0 / max(1.0, pwm_hz)
        on_time = period * (duty / 100.0)
        off_time = period - on_time
        deadline = time.monotonic() + duration

        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            t_on = min(on_time, remaining)
            if t_on > 0:
                set_hbridge_pulse(
                    gpioset_bin, gpiod_major, chip, in1_line, in2_line, active_in1, active_in2, hold_sec=t_on
                )

            remaining = deadline - time.monotonic()
            t_off = min(off_time, remaining)
            if t_off > 0:
                set_hbridge_pulse(gpioset_bin, gpiod_major, chip, in1_line, in2_line, 0, 0, hold_sec=t_off)
    finally:
        set_hbridge_pulse(gpioset_bin, gpiod_major, chip, in1_line, in2_line, 0, 0, hold_sec=0.02)


# ==========================================
# CLI Commands
# ==========================================
def cmd_status(args: argparse.Namespace) -> None:
    chip, in1, in2, source = resolve_gpio_mapping(args)
    gpioset = shutil.which("gpioset")
    gpioinfo = shutil.which("gpioinfo")
    major = get_gpiod_major_version(gpioset) if gpioset else None

    print(f"[STATUS] Driver: DRV8231A (no UART/register readback) | Chip: {chip} ({source})")
    print(f"[STATUS] IN1 (GPIO3_B7): line {in1} | IN2 (GPIO3_C0): line {in2}")
    print(f"[STATUS] gpioset: {gpioset or 'MISSING'} | libgpiod: {f'v{major}' if major else 'unknown'}")

    if gpioinfo:
        cmd = [gpioinfo, chip] if (major and major < 2) else [gpioinfo, "-c", chip]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0:
            for line in res.stdout.splitlines():
                if re.search(rf"\bline\s+{in1}\b|\bline\s+{in2}\b", line):
                    print(f"  {line.strip()}")


def cmd_info(args: argparse.Namespace) -> None:
    chip, in1, in2, source = resolve_gpio_mapping(args)
    gpioset = shutil.which("gpioset")
    ver = f"v{get_gpiod_major_version(gpioset)}" if gpioset else "NOT INSTALLED"
    print(f"[INFO] Chip: {chip} | IN1 (GPIO3_B7): line {in1} | IN2 (GPIO3_C0): line {in2} ({source})")
    print(f"[INFO] gpioset: {gpioset or 'NOT INSTALLED'} (libgpiod {ver})")


def cmd_stop(args: argparse.Namespace) -> None:
    gpioset, major = ensure_gpioset()
    chip, in1, in2, _ = resolve_gpio_mapping(args)
    set_hbridge_pulse(gpioset, major, chip, in1, in2, 0, 0, hold_sec=0.02)
    print(f"[OK] Bubbler stopped (IN1=0, IN2=0 -> coast/sleep on {chip} lines {in1}/{in2}).")


def cmd_run(args: argparse.Namespace) -> None:
    gpioset, major = ensure_gpioset()
    chip, in1, in2, _ = resolve_gpio_mapping(args)
    direction = "REVERSE (IN1=0, IN2=1)" if args.reverse else "FORWARD (IN1=1, IN2=0)"
    print(
        f"[BUBBLER] {direction} | {chip} IN1={in1}, IN2={in2} | "
        f"duty={args.duty:.1f}% | duration={args.duration:.2f}s"
    )
    drive_for_duration(
        gpioset,
        major,
        chip,
        in1,
        in2,
        duration=args.duration,
        duty=args.duty,
        pwm_hz=args.pwm_hz,
        reverse=args.reverse,
    )
    print("[BUBBLER] Done (IN1=0, IN2=0).")


def cmd_pulse(args: argparse.Namespace) -> None:
    gpioset, major = ensure_gpioset()
    chip, in1, in2, _ = resolve_gpio_mapping(args)
    print(
        f"[PULSE] {args.cycles} cycles ({args.on_sec:.2f}s ON / {args.off_sec:.2f}s OFF) | "
        f"duty={args.duty:.1f}% | {chip} IN1={in1}, IN2={in2}"
    )
    for idx in range(1, args.cycles + 1):
        print(f"  Cycle {idx}/{args.cycles}: ON")
        drive_for_duration(
            gpioset,
            major,
            chip,
            in1,
            in2,
            duration=args.on_sec,
            duty=args.duty,
            pwm_hz=args.pwm_hz,
            reverse=False,
        )
        if idx < args.cycles and args.off_sec > 0:
            time.sleep(args.off_sec)
    set_hbridge_pulse(gpioset, major, chip, in1, in2, 0, 0, hold_sec=0.02)
    print("[PULSE] Done (IN1=0, IN2=0).")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Manual test CLI for H34475 Air Pump (Bubbler) via DRV8231A on ROCK 5B gpiochip3 lines 15 & 16.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--chip", default=None, help=f"Override GPIO chip (default: {DEFAULT_CHIP})")
    parser.add_argument("--in1-line", type=int, default=None, help=f"Override IN1 line offset (default: {DEFAULT_IN1_LINE})")
    parser.add_argument("--in2-line", type=int, default=None, help=f"Override IN2 line offset (default: {DEFAULT_IN2_LINE})")
    parser.add_argument("--swap-pins", action="store_true", help="Swap IN1 and IN2 lines")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Check gpioset, libgpiod version, and GPIO line state")
    sub.add_parser("info", help="Show resolved gpiochip and line offsets for IN1 & IN2")
    sub.add_parser("stop", help="Set IN1=0, IN2=0 (coast / DRV8231A sleep)")

    run_p = sub.add_parser("run", help="Run bubbler for --duration seconds")
    run_p.add_argument("--duration", type=float, default=3.0, help="Run duration in seconds (default: 3.0)")
    run_p.add_argument("--duty", type=float, default=100.0, help="PWM duty cycle 1..100%% (default: 100.0)")
    run_p.add_argument("--pwm-hz", type=float, default=50.0, help="Software PWM frequency in Hz (default: 50.0)")
    run_p.add_argument("--reverse", action="store_true", help="Invert IN1/IN2 polarity")

    pulse_p = sub.add_parser("pulse", help="Run repeated ON/OFF bubble bursts")
    pulse_p.add_argument("--cycles", type=int, default=5, help="Number of bursts (default: 5)")
    pulse_p.add_argument("--on-sec", type=float, default=0.5, help="ON time per cycle in seconds (default: 0.5)")
    pulse_p.add_argument("--off-sec", type=float, default=0.5, help="OFF time per cycle in seconds (default: 0.5)")
    pulse_p.add_argument("--duty", type=float, default=100.0, help="PWM duty cycle 1..100%% (default: 100.0)")
    pulse_p.add_argument("--pwm-hz", type=float, default=50.0, help="Software PWM frequency in Hz (default: 50.0)")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        if args.command == "status":
            cmd_status(args)
        elif args.command == "info":
            cmd_info(args)
        elif args.command == "stop":
            cmd_stop(args)
        elif args.command == "run":
            cmd_run(args)
        elif args.command == "pulse":
            cmd_pulse(args)
    except KeyboardInterrupt:
        print("\n[ABORT] Stopping bubbler...")
        cmd_stop(args)


if __name__ == "__main__":
    main()