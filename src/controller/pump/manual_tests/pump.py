#!/usr/bin/env python3
"""
Manual Test CLI for the Innofluid HandyPump OEM-HYB001 Peristaltic Pump
Connected to TMC2209 Driver U1 (Address 0x01) on ROCK 5B UART2 (/dev/ttyS2).

Hardware & Operating Limits (OEM-HYB001 + TMC2209):
- Stepper motor: NEMA 17 (42), 2-phase, 1.8 deg (200 full steps/rev), 3.6 V, 1.7 A/phase
- Speed range: 0.1 - 300 RPM (warns if |RPM| > 300)
- Flow range: 0.0033 - 365.69 mL/min (depends on pump head, rollers, and tubing)
- Microstepping (--mres): 0..8 -> 256 down to 1 microstep/full step
    - Default mres=4 (16 usteps/step) -> 3,200 usteps/rev (~0.1125 deg/ustep)
    - Finest  mres=0 (256 usteps/step) -> 51,200 usteps/rev (~0.00703 deg/ustep)
- TMC2209 current scale (--irun / --ihold): 0..31 (default --irun 18, --ihold 4)
- Minimum physical step caveat: UART VACTUAL is velocity mode (not step-pulse counting);
  sub-microstep or tiny moves suffer from timing jitter, tubing elasticity, and stiction.

Flow Reference (ml/rev) for HandyPump01 (3 rollers / 6 rollers):
  #13 (0.8 x 1.6 mm): 0.033 / 0.031 ml/rev
  #14 (1.6 x 1.6 mm): 0.187 / 0.126 ml/rev
  #19 (2.4 x 1.6 mm): 0.371 / 0.215 ml/rev
  #16 (3.1 x 1.6 mm): 0.636 / 0.345 ml/rev
  #25 (4.8 x 1.6 mm): 1.219 / 0.636 ml/rev

Parameter Overview:
  Parameter        | Commands           | Range / Options   | Default     | Description
  -----------------|--------------------|-------------------|-------------|------------------------------------------------------------
  --port           | Global             | Serial path       | /dev/ttyS2  | ROCK 5B UART port on the TMC2209 bus
  --baudrate       | Global             | Integer baud      | 115200      | Serial baud rate
  --addr           | Global             | 0x00..0x03        | 0x01        | TMC2209 UART address (U1=0x01, U2=0x02)
  --rpm            | run, revs, dose    | 0.1..300 RPM      | 60.0        | Rotational speed in RPM (signed in run; magnitude in revs/dose)
  --duration       | run                | Seconds (float)   | 3.0         | Run duration in seconds for `run`
  --revs           | revs               | Signed float      | Required    | Target shaft revolutions (+fwd / -rev)
  --ml             | dose               | Signed float      | Required    | Target fluid volume in mL (+fwd / -rev)
  --tubing         | dose               | 13, 14, 16, 19, 25| 16          | HYB001 tubing preset ID for nominal mL/rev lookup
  --rollers        | dose               | 3 or 6            | 3           | Pump head roller count (affects nominal mL/rev)
  --ml-per-rev     | dose               | Positive float    | None        | Custom calibrated mL/rev (overrides --tubing & --rollers)
  --irun           | run, revs, dose    | 0..31             | 18          | Active run current scale (IHOLD_IRUN) for 1.7A NEMA 17
  --ihold          | run, revs, dose    | 0..31             | 4           | Holding current scale when stationary (when --hold is set)
  --mres           | run, revs, dose    | 0..8              | 4           | Microstep shift (0=256 usteps/step, 4=16, 8=full step)
  --vactual-scale  | run, revs, dose    | Positive float    | 1.3981      | VACTUAL units per microstep/sec (~2^24 / 12MHz)
  --hold           | run, revs, dose    | Flag              | False       | Keep holding current active instead of disabling driver after move

Quick Mechatronics Test Commands:
  1. Check UART link on U1 (0x01):
     python3 pump.py status

  2. Run at a set RPM for a duration (+fwd / -rev):
     python3 pump.py run --rpm 60 --duration 5.0
     python3 pump.py run --rpm -30 --duration 3.0

  3. Dispense a target volume in mL (specify --tubing or --ml-per-rev):
     python3 pump.py dose --ml 2.5 --rpm 60 --tubing 16
     python3 pump.py dose --ml 1.0 --rpm 40 --tubing 14 --rollers 6

  4. Rotate a specific number of revolutions (great for calibrating ml/rev):
     python3 pump.py revs --revs 10 --rpm 60

  5. Stop & release motor:
     python3 pump.py stop
"""

import argparse
import struct
import sys
import time
import serial

# ==========================================
# Hardware & TMC2209 Register Constants
# ==========================================
DEFAULT_PORT = "/dev/ttyS2"
DEFAULT_BAUDRATE = 115200
DEFAULT_ADDR = 0x01  # U1: MS1=+3.3V (1), MS2=GND (0)

# OEM-HYB001 Stepper Kinematics
FULL_STEPS_PER_REV = 200  # 1.8 deg NEMA 17
DEFAULT_MRES = 4          # 4 -> 16 microsteps/full step -> 3,200 microsteps/rev
MAX_SAFE_RPM = 300.0

# TMC2209 internal oscillator is ~12 MHz: VACTUAL = usteps_per_sec * (2^24 / f_CLK)
# 2^24 / 12,000,000 ≈ 1.3981
DEFAULT_VACTUAL_SCALE = 1.3981

# Datasheet ml/rev lookup: tubing_id -> (3_rollers_ml_per_rev, 6_rollers_ml_per_rev)
TUBING_ML_PER_REV = {
    "13": (0.033, 0.031),
    "14": (0.187, 0.126),
    "19": (0.371, 0.215),
    "16": (0.636, 0.345),
    "25": (1.219, 0.636),
}

REG_GCONF = 0x00
REG_IFCNT = 0x02
REG_IHOLD_IRUN = 0x10
REG_VACTUAL = 0x22
REG_CHOPCONF = 0x6C
WRITE_FLAG = 0x80


# ==========================================
# Low-Level TMC2209 UART Helpers
# ==========================================
def calc_crc(data: bytes) -> int:
    crc = 0
    for byte in data:
        for _ in range(8):
            if (crc >> 7) ^ (byte & 0x01):
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
            byte >>= 1
    return crc


def write_reg(ser: serial.Serial, addr: int, reg: int, value: int) -> None:
    payload = struct.pack(">BBBI", 0x05, addr, reg | WRITE_FLAG, value & 0xFFFFFFFF)
    datagram = payload + bytes([calc_crc(payload)])
    ser.reset_input_buffer()
    ser.write(datagram)
    ser.flush()
    time.sleep(0.005)
    ser.read(len(datagram))


def read_reg(ser: serial.Serial, addr: int, reg: int) -> int | None:
    payload = struct.pack(">BBB", 0x05, addr, reg & 0x7F)
    datagram = payload + bytes([calc_crc(payload)])
    ser.reset_input_buffer()
    ser.write(datagram)
    ser.flush()
    time.sleep(0.01)

    raw = ser.read(12)
    if len(raw) < 8:
        return None

    reply = raw[-8:]
    if calc_crc(reply[:-1]) != reply[-1]:
        return None

    _, master_addr, reply_reg, val = struct.unpack(">BBBI", reply[:-1])
    if master_addr == 0xFF and reply_reg == (reg & 0x7F):
        return val
    return None


def microsteps_per_full_step(mres: int) -> int:
    return 1 << max(0, min(8, mres))


def rpm_to_vactual(rpm: float, mres: int, vactual_scale: float) -> int:
    usteps_per_rev = FULL_STEPS_PER_REV * microsteps_per_full_step(mres)
    usteps_per_sec = (rpm / 60.0) * usteps_per_rev
    return int(round(usteps_per_sec * vactual_scale))


def configure_driver(ser: serial.Serial, addr: int, irun: int, ihold: int, mres: int) -> None:
    write_reg(ser, addr, REG_GCONF, (1 << 6) | (1 << 7))
    ihold_irun = (4 << 16) | ((irun & 0x1F) << 8) | (ihold & 0x1F)
    write_reg(ser, addr, REG_IHOLD_IRUN, ihold_irun)
    chopconf = ((mres & 0x0F) << 24) | 3
    write_reg(ser, addr, REG_CHOPCONF, chopconf)


def disable_driver(ser: serial.Serial, addr: int, mres: int) -> None:
    write_reg(ser, addr, REG_VACTUAL, 0)
    write_reg(ser, addr, REG_CHOPCONF, ((mres & 0x0F) << 24) | 0)


def open_serial(port: str, baudrate: int) -> serial.Serial:
    try:
        return serial.Serial(port, baudrate, timeout=0.1)
    except serial.SerialException as exc:
        print(f"[FAIL] Could not open {port}: {exc}")
        sys.exit(1)


def resolve_ml_per_rev(args: argparse.Namespace) -> float:
    if args.ml_per_rev is not None:
        if args.ml_per_rev <= 0:
            print("[FAIL] --ml-per-rev must be > 0.")
            sys.exit(1)
        return args.ml_per_rev

    row = TUBING_ML_PER_REV[args.tubing]
    return row[0] if args.rollers == 3 else row[1]


def run_timed_rpm(
    ser: serial.Serial,
    addr: int,
    rpm: float,
    duration: float,
    irun: int,
    ihold: int,
    mres: int,
    vactual_scale: float,
    keep_holding: bool = False,
) -> None:
    if abs(rpm) > MAX_SAFE_RPM:
        print(f"[WARN] Requested {rpm:.1f} RPM exceeds HYB001 rated {MAX_SAFE_RPM:.0f} RPM.")

    if read_reg(ser, addr, REG_IFCNT) is None:
        print(f"[FAIL] No response from driver 0x{addr:02X}.")
        sys.exit(1)

    vactual = rpm_to_vactual(rpm, mres, vactual_scale)
    configure_driver(ser, addr, irun=irun, ihold=ihold, mres=mres)
    print(f"[PUMP] {rpm:+.2f} RPM | VACTUAL={vactual} | running for {duration:.2f}s")
    write_reg(ser, addr, REG_VACTUAL, vactual)
    time.sleep(max(0.0, duration))

    if keep_holding:
        write_reg(ser, addr, REG_VACTUAL, 0)
        print("[PUMP] Stopped (holding current active).")
    else:
        disable_driver(ser, addr, mres=mres)
        print("[PUMP] Stopped and driver disabled.")


# ==========================================
# CLI Commands
# ==========================================
def cmd_status(ser: serial.Serial, addr: int) -> None:
    ifcnt = read_reg(ser, addr, REG_IFCNT)
    gconf = read_reg(ser, addr, REG_GCONF)
    chopconf = read_reg(ser, addr, REG_CHOPCONF)
    if ifcnt is None:
        print(f"[FAIL] No response from pump driver 0x{addr:02X}.")
        sys.exit(1)
    toff = (chopconf & 0x0F) if chopconf is not None else None
    print(f"[OK] addr=0x{addr:02X} | IFCNT={ifcnt} | GCONF={gconf} | TOFF={toff}")


def cmd_stop(ser: serial.Serial, addr: int, mres: int) -> None:
    disable_driver(ser, addr, mres=mres)
    print(f"[OK] Pump driver 0x{addr:02X} stopped and disabled.")


def cmd_run(ser: serial.Serial, addr: int, args: argparse.Namespace) -> None:
    run_timed_rpm(
        ser,
        addr,
        rpm=args.rpm,
        duration=args.duration,
        irun=args.irun,
        ihold=args.ihold,
        mres=args.mres,
        vactual_scale=args.vactual_scale,
        keep_holding=args.hold,
    )


def cmd_revs(ser: serial.Serial, addr: int, args: argparse.Namespace) -> None:
    if args.revs == 0:
        print("[PUMP] 0 revolutions -> no motion.")
        return

    direction = 1.0 if args.revs > 0 else -1.0
    rpm = direction * abs(args.rpm)
    if rpm == 0:
        print("[FAIL] --rpm must be non-zero.")
        sys.exit(1)

    duration = (abs(args.revs) / abs(rpm)) * 60.0
    print(f"[REVS] Target: {args.revs:+.2f} revolutions at {rpm:+.2f} RPM")
    run_timed_rpm(
        ser,
        addr,
        rpm=rpm,
        duration=duration,
        irun=args.irun,
        ihold=args.ihold,
        mres=args.mres,
        vactual_scale=args.vactual_scale,
        keep_holding=args.hold,
    )


def cmd_dose(ser: serial.Serial, addr: int, args: argparse.Namespace) -> None:
    if args.ml == 0:
        print("[DOSE] 0.000 mL -> no motion.")
        return

    ml_per_rev = resolve_ml_per_rev(args)
    revs_needed = args.ml / ml_per_rev
    direction = 1.0 if args.ml > 0 else -1.0
    rpm = direction * abs(args.rpm)
    if rpm == 0:
        print("[FAIL] --rpm must be non-zero.")
        sys.exit(1)

    flow_ml_min = abs(rpm) * ml_per_rev
    duration = (abs(revs_needed) / abs(rpm)) * 60.0
    print(
        f"[DOSE] Target: {args.ml:+.3f} mL ({revs_needed:+.2f} revs @ {ml_per_rev:.3f} mL/rev) | "
        f"Flow: {flow_ml_min:.2f} mL/min"
    )
    run_timed_rpm(
        ser,
        addr,
        rpm=rpm,
        duration=duration,
        irun=args.irun,
        ihold=args.ihold,
        mres=args.mres,
        vactual_scale=args.vactual_scale,
        keep_holding=args.hold,
    )


def add_common_pump_args(p: argparse.ArgumentParser, default_rpm: float) -> None:
    p.add_argument(
        "--rpm",
        type=float,
        default=default_rpm,
        help=f"Pump speed in RPM (0.1..300, default: {default_rpm})",
    )
    p.add_argument(
        "--irun",
        type=int,
        default=18,
        help="Run current 0..31 (default: 18 for 1.7A NEMA 17)",
    )
    p.add_argument(
        "--ihold",
        type=int,
        default=4,
        help="Hold current 0..31 (default: 4)",
    )
    p.add_argument(
        "--mres",
        type=int,
        default=DEFAULT_MRES,
        help=f"Microstep shift 0..8 (4=16 usteps, default: {DEFAULT_MRES})",
    )
    p.add_argument(
        "--vactual-scale",
        type=float,
        default=DEFAULT_VACTUAL_SCALE,
        help=f"VACTUAL per ustep/s (default: {DEFAULT_VACTUAL_SCALE})",
    )
    p.add_argument(
        "--hold",
        action="store_true",
        help="Keep holding current active after move instead of disabling driver",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Manual test CLI for Innofluid HandyPump OEM-HYB001 (defaults to U1 at 0x01).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--port", default=DEFAULT_PORT, help=f"Serial port (default: {DEFAULT_PORT})")
    parser.add_argument("--baudrate", type=int, default=DEFAULT_BAUDRATE, help=f"Baud rate (default: {DEFAULT_BAUDRATE})")
    parser.add_argument("--addr", type=lambda x: int(x, 0), default=DEFAULT_ADDR, help="Driver UART addr (default: 0x01)")

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Verify UART link on U1 and print register summary")
    sub.add_parser("stop", help="Stop pump and disable driver output")

    run_p = sub.add_parser("run", help="Run pump at --rpm for --duration seconds (+fwd / -rev)")
    add_common_pump_args(run_p, default_rpm=60.0)
    run_p.add_argument("--duration", type=float, default=3.0, help="Run duration in seconds (default: 3.0)")

    revs_p = sub.add_parser("revs", help="Rotate exact number of pump revolutions (+fwd / -rev)")
    add_common_pump_args(revs_p, default_rpm=60.0)
    revs_p.add_argument("--revs", type=float, required=True, help="Target revolutions (+fwd / -rev)")

    dose_p = sub.add_parser("dose", help="Dispense target volume in mL (+fwd / -rev)")
    add_common_pump_args(dose_p, default_rpm=60.0)
    dose_p.add_argument("--ml", type=float, required=True, help="Target volume in mL (+fwd / -rev)")
    dose_p.add_argument(
        "--tubing",
        choices=sorted(TUBING_ML_PER_REV.keys()),
        default="16",
        help="Tubing size # (13, 14, 16, 19, 25; default: 16)",
    )
    dose_p.add_argument(
        "--rollers",
        type=int,
        choices=[3, 6],
        default=3,
        help="Pump head roller count: 3 or 6 (default: 3)",
    )
    dose_p.add_argument(
        "--ml-per-rev",
        type=float,
        default=None,
        help="Custom measured mL/rev (overrides --tubing and --rollers)",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    ser = open_serial(args.port, args.baudrate)
    try:
        if args.command == "status":
            cmd_status(ser, args.addr)
        elif args.command == "stop":
            cmd_stop(ser, args.addr, mres=DEFAULT_MRES)
        elif args.command == "run":
            cmd_run(ser, args.addr, args)
        elif args.command == "revs":
            cmd_revs(ser, args.addr, args)
        elif args.command == "dose":
            cmd_dose(ser, args.addr, args)
    except KeyboardInterrupt:
        print("\n[ABORT] Stopping pump...")
        cmd_stop(ser, args.addr, mres=getattr(args, "mres", DEFAULT_MRES))
    finally:
        ser.close()


if __name__ == "__main__":
    main()