#!/usr/bin/env python3
"""Manual test CLI for TMC2209 stepper drivers (defaults to U2 at 0x02).

Hardware Mapping (Mainboard schematic):
- ROCK 5B UART2: Pin 8 (TX) & Pin 10 (RX) -> /dev/ttyS2 @ 115200 baud
- U2 Address: MS1 = GND (0), MS2 = +3.3V (1) -> 0x02
- U1 Address: MS1 = +3.3V (1), MS2 = GND (0) -> 0x01
- EN (Pin 16): Tied to GND (always hardware-enabled; controlled via TOFF / VACTUAL)

Quick Mechatronics Test Commands:
  1. Check UART link (U2):
     python3 stepper.py status

  2. Safe direction nudges (+fwd / -rev):
     python3 stepper.py nudge --speed 8000 --duration 0.4
     python3 stepper.py nudge --speed -8000 --duration 0.4

  3. Full forward / pause / reverse cycle:
     python3 stepper.py run --speed 15000 --duration 2.5 --irun 12

  4. Tune speed, duration, or current (irun 0..31, ihold 0..31):
     python3 stepper.py run --speed 8000 --duration 2.0 --irun 16 --ihold 8
     python3 stepper.py nudge --speed 6000 --duration 0.5 --irun 10

  5. Stop & disable motor output:
     python3 stepper.py stop

  6. Test U1 instead (--addr 0x01):
     python3 stepper.py --addr 0x01 status
     python3 stepper.py --addr 0x01 nudge --speed 8000 --duration 0.4
     python3 stepper.py --addr 0x01 stop

"""



import argparse
import sys
import time
import serial

from tmc2209_uart import (
    REG_CHOPCONF,
    REG_GCONF,
    REG_IFCNT,
    configure_driver,
    disable_driver,
    read_reg,
    set_velocity,
)

DEFAULT_PORT = "/dev/ttyS2"
DEFAULT_BAUDRATE = 115200
DEFAULT_ADDR = 0x02  # U2: MS1=GND (0), MS2=+3.3V (1)


def open_serial(port: str, baudrate: int) -> serial.Serial:
    try:
        return serial.Serial(port, baudrate, timeout=0.1)
    except serial.SerialException as exc:
        print(f"[FAIL] Could not open {port}: {exc}")
        sys.exit(1)


def cmd_status(ser: serial.Serial, addr: int) -> None:
    ifcnt = read_reg(ser, addr, REG_IFCNT)
    gconf = read_reg(ser, addr, REG_GCONF)
    chopconf = read_reg(ser, addr, REG_CHOPCONF)
    if ifcnt is None:
        print(f"[FAIL] No response from driver 0x{addr:02X}.")
        sys.exit(1)
    toff = (chopconf & 0x0F) if chopconf is not None else None
    print(f"[OK] addr=0x{addr:02X} | IFCNT={ifcnt} | GCONF={gconf} | TOFF={toff}")


def cmd_stop(ser: serial.Serial, addr: int) -> None:
    disable_driver(ser, addr)
    print(f"[OK] addr=0x{addr:02X} stopped and disabled.")


def cmd_nudge(ser: serial.Serial, addr: int, speed: int, duration: float, irun: int, ihold: int) -> None:
    if read_reg(ser, addr, REG_IFCNT) is None:
        print(f"[FAIL] No response from driver 0x{addr:02X}.")
        sys.exit(1)

    configure_driver(ser, addr, irun=irun, ihold=ihold)
    print(f"[NUDGE] addr=0x{addr:02X} VACTUAL={speed} for {duration:.2f}s")
    set_velocity(ser, addr, speed)
    time.sleep(duration)
    set_velocity(ser, addr, 0)
    print("[NUDGE] Stopped (holding current active).")


def cmd_run(ser: serial.Serial, addr: int, speed: int, duration: float, irun: int, ihold: int) -> None:
    if read_reg(ser, addr, REG_IFCNT) is None:
        print(f"[FAIL] No response from driver 0x{addr:02X}.")
        sys.exit(1)

    configure_driver(ser, addr, irun=irun, ihold=ihold)
    spd = abs(speed)

    print(f"[RUN] Forward VACTUAL=+{spd} for {duration:.1f}s")
    set_velocity(ser, addr, spd)
    time.sleep(duration)

    print("[RUN] Pause 1.0s")
    set_velocity(ser, addr, 0)
    time.sleep(1.0)

    print(f"[RUN] Reverse VACTUAL=-{spd} for {duration:.1f}s")
    set_velocity(ser, addr, -spd)
    time.sleep(duration)

    cmd_stop(ser, addr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manual TMC2209 test script.")
    parser.add_argument("--port", default=DEFAULT_PORT, help=f"Serial port (default: {DEFAULT_PORT})")
    parser.add_argument("--baudrate", type=int, default=DEFAULT_BAUDRATE, help=f"Baud rate (default: {DEFAULT_BAUDRATE})")
    parser.add_argument("--addr", type=lambda x: int(x, 0), default=DEFAULT_ADDR, help="Driver UART addr (default: 0x02)")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Verify UART link and print register summary")
    sub.add_parser("stop", help="Stop motion and disable driver output")

    nudge_p = sub.add_parser("nudge", help="Single short move (+fwd / -rev)")
    nudge_p.add_argument("--speed", type=int, default=8000, help="Signed VACTUAL (default: 8000)")
    nudge_p.add_argument("--duration", type=float, default=0.5, help="Duration in seconds (default: 0.5)")
    nudge_p.add_argument("--irun", type=int, default=12, help="Run current 0..31 (default: 12)")
    nudge_p.add_argument("--ihold", type=int, default=6, help="Hold current 0..31 (default: 6)")

    run_p = sub.add_parser("run", help="Forward -> pause -> reverse cycle")
    run_p.add_argument("--speed", type=int, default=15000, help="Speed magnitude (default: 15000)")
    run_p.add_argument("--duration", type=float, default=3.0, help="Seconds per direction (default: 3.0)")
    run_p.add_argument("--irun", type=int, default=12, help="Run current 0..31 (default: 12)")
    run_p.add_argument("--ihold", type=int, default=6, help="Hold current 0..31 (default: 6)")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    ser = open_serial(args.port, args.baudrate)
    try:
        if args.command == "status":
            cmd_status(ser, args.addr)
        elif args.command == "stop":
            cmd_stop(ser, args.addr)
        elif args.command == "nudge":
            cmd_nudge(ser, args.addr, args.speed, args.duration, args.irun, args.ihold)
        elif args.command == "run":
            cmd_run(ser, args.addr, args.speed, args.duration, args.irun, args.ihold)
    except KeyboardInterrupt:
        print("\n[ABORT] Stopping motor...")
        cmd_stop(ser, args.addr)
    finally:
        ser.close()


if __name__ == "__main__":
    main()
