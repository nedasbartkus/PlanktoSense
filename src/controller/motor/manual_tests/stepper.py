#!/usr/bin/env python3
"""
-Manual Test CLI for TMC2209 Stepper Drivers (Defaults to U2 at 0x02).

Hardware Mapping (Mainboard schematic):
- ROCK 5B UART2: Pin 8 (TX) & Pin 10 (RX) -> /dev/ttyS2 @ 115200 baud
- U2 Address: MS1 = GND (0), MS2 = +3.3V (1) -> 0x02
- U1 Address: MS1 = +3.3V (1), MS2 = GND (0) -> 0x01
- EN (Pin 16): Tied to GND (always hardware-enabled; controlled via TOFF / VACTUAL)

Motor / Lead-Screw Defaults (15 mm miniature linear stepper):
- Lead screw pitch: 0.5 mm / revolution
- Full steps per revolution: 20 (18 deg step angle)
- Microsteps per full step: 16 (mres = 4) -> 320 microsteps/rev -> 640 microsteps/mm

Quick Mechatronics Test Commands:
  1. Check UART link (U2):
     python3 stepper.py status

  2. Move by distance in mm (+fwd / -rev):
     python3 stepper.py nudge --mm 2.0 --irun 5 --ihold 2
     python3 stepper.py nudge --mm -1.5 --irun 5 --ihold 2

  3. Full forward / pause / reverse cycle by distance:
     python3 stepper.py run --mm 5.0 --irun 5 --ihold 2

  4. Fallback timed moves (if --mm is omitted):
     python3 stepper.py nudge --speed 4000 --duration 0.4 --irun 5 --ihold 2
     python3 stepper.py run --speed 6000 --duration 2.0 --irun 5 --ihold 2

  5. Stop & disable motor output:
     python3 stepper.py stop

  6. Test U1 instead (--addr 0x01):
     python3 stepper.py --addr 0x01 status
     python3 stepper.py --addr 0x01 nudge --mm 2.0 --irun 5 --ihold 2
     python3 stepper.py --addr 0x01 stop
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
DEFAULT_ADDR = 0x02  # U2: MS1=GND (0), MS2=+3.3V (1)

# Kinematics defaults for 15 mm linear actuator
DEFAULT_LEAD_MM = 0.5
DEFAULT_FULL_STEPS_PER_REV = 20
DEFAULT_MRES = 4  # 4 -> 16 microsteps/full step

# TMC2209 internal clock is typically ~12 MHz; VACTUAL units are microsteps per (2^24 / f_CLK)
# At ~12 MHz, 2^24 / 12,000,000 ≈ 1.398 s, so VACTUAL ≈ 1.4 * microsteps_per_sec.
# Calibrate on the bench with a known move if exact travel differs.
DEFAULT_VACTUAL_SCALE = 1.4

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


def mm_to_microsteps(mm: float, lead_mm: float, full_steps_per_rev: int, mres: int) -> float:
    usteps_per_rev = full_steps_per_rev * microsteps_per_full_step(mres)
    return (mm / lead_mm) * usteps_per_rev


def move_distance_mm(
    ser: serial.Serial,
    addr: int,
    mm: float,
    speed: int,
    lead_mm: float,
    full_steps_per_rev: int,
    mres: int,
    vactual_scale: float,
) -> None:
    if mm == 0:
        print("[MOVE] 0.000 mm -> no motion.")
        return

    direction = 1 if mm > 0 else -1
    usteps = abs(mm_to_microsteps(mm, lead_mm, full_steps_per_rev, mres))
    mag_speed = max(1, abs(speed))

    # Approximate microsteps/sec from VACTUAL speed
    usteps_per_sec = max(1.0, mag_speed / vactual_scale)
    duration = usteps / usteps_per_sec
    signed_vactual = direction * mag_speed

    print(
        f"[MOVE] Target: {mm:+.3f} mm (~{usteps:.1f} usteps) | "
        f"VACTUAL={signed_vactual} | est. {duration:.3f}s"
    )
    write_reg(ser, addr, REG_VACTUAL, signed_vactual)
    time.sleep(duration)
    write_reg(ser, addr, REG_VACTUAL, 0)


def configure_driver(ser: serial.Serial, addr: int, irun: int, ihold: int, mres: int) -> None:
    write_reg(ser, addr, REG_GCONF, (1 << 6) | (1 << 7))
    ihold_irun = (4 << 16) | ((irun & 0x1F) << 8) | (ihold & 0x1F)
    write_reg(ser, addr, REG_IHOLD_IRUN, ihold_irun)
    chopconf = ((mres & 0x0F) << 24) | 3
    write_reg(ser, addr, REG_CHOPCONF, chopconf)


def disable_driver(ser: serial.Serial, addr: int, mres: int) -> None:
    write_reg(ser, addr, REG_VACTUAL, 0)
    write_reg(ser, addr, REG_CHOPCONF, ((mres & 0x0F) << 24) | 0)


# ==========================================
# CLI Commands
# ==========================================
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


def cmd_stop(ser: serial.Serial, addr: int, mres: int) -> None:
    disable_driver(ser, addr, mres=mres)
    print(f"[OK] addr=0x{addr:02X} stopped and disabled.")


def cmd_nudge(ser: serial.Serial, addr: int, args: argparse.Namespace) -> None:
    if read_reg(ser, addr, REG_IFCNT) is None:
        print(f"[FAIL] No response from driver 0x{addr:02X}.")
        sys.exit(1)

    configure_driver(ser, addr, irun=args.irun, ihold=args.ihold, mres=args.mres)
    if args.mm is not None:
        move_distance_mm(
            ser,
            addr,
            mm=args.mm,
            speed=args.speed,
            lead_mm=args.lead_mm,
            full_steps_per_rev=args.steps_per_rev,
            mres=args.mres,
            vactual_scale=args.vactual_scale,
        )
    else:
        signed_vactual = args.speed if args.duration >= 0 else -args.speed
        print(f"[NUDGE] VACTUAL={signed_vactual} for {args.duration:.2f}s")
        write_reg(ser, addr, REG_VACTUAL, signed_vactual)
        time.sleep(abs(args.duration))
        write_reg(ser, addr, REG_VACTUAL, 0)
    print("[NUDGE] Done (holding current active).")


def cmd_run(ser: serial.Serial, addr: int, args: argparse.Namespace) -> None:
    if read_reg(ser, addr, REG_IFCNT) is None:
        print(f"[FAIL] No response from driver 0x{addr:02X}.")
        sys.exit(1)

    configure_driver(ser, addr, irun=args.irun, ihold=args.ihold, mres=args.mres)
    if args.mm is not None:
        dist = abs(args.mm)
        move_distance_mm(
            ser,
            addr,
            mm=dist,
            speed=args.speed,
            lead_mm=args.lead_mm,
            full_steps_per_rev=args.steps_per_rev,
            mres=args.mres,
            vactual_scale=args.vactual_scale,
        )
        print("[RUN] Pause 1.0s")
        time.sleep(1.0)
        move_distance_mm(
            ser,
            addr,
            mm=-dist,
            speed=args.speed,
            lead_mm=args.lead_mm,
            full_steps_per_rev=args.steps_per_rev,
            mres=args.mres,
            vactual_scale=args.vactual_scale,
        )
    else:
        spd = abs(args.speed)
        print(f"[RUN] Forward VACTUAL=+{spd} for {args.duration:.1f}s")
        write_reg(ser, addr, REG_VACTUAL, spd)
        time.sleep(args.duration)
        print("[RUN] Pause 1.0s")
        write_reg(ser, addr, REG_VACTUAL, 0)
        time.sleep(1.0)
        print(f"[RUN] Reverse VACTUAL=-{spd} for {args.duration:.1f}s")
        write_reg(ser, addr, REG_VACTUAL, -spd)
        time.sleep(args.duration)

    cmd_stop(ser, addr, mres=args.mres)


def add_common_motion_args(
    p: argparse.ArgumentParser,
    default_speed: int,
    default_duration: float,
) -> None:
    p.add_argument(
        "--mm",
        type=float,
        default=None,
        help="Target distance in mm (+fwd / -rev; overrides --duration)",
    )
    p.add_argument(
        "--speed",
        type=int,
        default=default_speed,
        help=f"VACTUAL speed magnitude (default: {default_speed})",
    )
    p.add_argument(
        "--duration",
        type=float,
        default=default_duration,
        help=f"Fallback duration in s when --mm is omitted (default: {default_duration})",
    )
    p.add_argument(
        "--irun",
        type=int,
        default=5,
        help="Run current 0..31 (default: 5 for 15mm motor)",
    )
    p.add_argument(
        "--ihold",
        type=int,
        default=2,
        help="Hold current 0..31 (default: 2 for 15mm motor)",
    )
    p.add_argument(
        "--lead-mm",
        type=float,
        default=DEFAULT_LEAD_MM,
        help=f"Screw lead in mm/rev (default: {DEFAULT_LEAD_MM})",
    )
    p.add_argument(
        "--steps-per-rev",
        type=int,
        default=DEFAULT_FULL_STEPS_PER_REV,
        help=f"Full steps/rev (default: {DEFAULT_FULL_STEPS_PER_REV})",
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
        help=f"Approx VACTUAL per ustep/s (default: {DEFAULT_VACTUAL_SCALE})",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Manual TMC2209 test script (defaults to U2 at 0x02).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--port",
        default=DEFAULT_PORT,
        help=f"Serial port (default: {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--baudrate",
        type=int,
        default=DEFAULT_BAUDRATE,
        help=f"Baud rate (default: {DEFAULT_BAUDRATE})",
    )
    parser.add_argument(
        "--addr",
        type=lambda x: int(x, 0),
        default=DEFAULT_ADDR,
        help="Driver UART addr (default: 0x02)",
    )

    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status", help="Verify UART link and print register summary")
    sub.add_parser("stop", help="Stop motion and disable driver output")

    nudge_p = sub.add_parser("nudge", help="Single move by --mm (or fallback --duration)")
    add_common_motion_args(nudge_p, default_speed=4000, default_duration=0.4)

    run_p = sub.add_parser("run", help="Forward -> pause -> reverse cycle by --mm (or fallback --duration)")
    add_common_motion_args(run_p, default_speed=6000, default_duration=2.0)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    ser = open_serial(args.port, args.baudrate)
    try:
        if args.command == "status":
            cmd_status(ser, args.addr)
        elif args.command == "stop":
            cmd_stop(ser, args.addr, mres=DEFAULT_MRES)
        elif args.command == "nudge":
            cmd_nudge(ser, args.addr, args)
        elif args.command == "run":
            cmd_run(ser, args.addr, args)
    except KeyboardInterrupt:
        print("\n[ABORT] Stopping motor...")
        cmd_stop(ser, args.addr, mres=getattr(args, "mres", DEFAULT_MRES))
    finally:
        ser.close()


if __name__ == "__main__":
    main()