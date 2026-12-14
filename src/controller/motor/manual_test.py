#!/usr/bin/env python3
"""Control the two TMC2209 stepper motors on the mainboard from a ROCK 5B.

MOTORS      1 = driver U1, motor on connector J8
            2 = driver U2, motor on connector J9

SETUP (once)
    pip install pyserial
    The drivers are on header pins 8/10 (UART2). By default Linux uses that
    UART as its serial console. Turn the console off first, or nothing here
    will work reliably. Check with:  cat /proc/cmdline
    There should be no console=ttyFIQ0 / console=ttyS2 entry, and no login
    prompt service (serial-getty) on that port.
    Your user needs access to the port:  sudo usermod -aG dialout $USER

USE
    python3 stepper.py status                      check both drivers (no motion)
    python3 stepper.py run 1 --seconds 5           run motor 1 for 5 s
    python3 stepper.py run 2 --steps 200 --reverse move motor 2 about 200 steps
    python3 stepper.py run 1 --forever             run until Ctrl+C
    python3 stepper.py stop                        stop and release both motors

    Add -h after a command to see its options (speed, current, microsteps).

SAFETY
    * Ctrl+C stops the motor.
    * The driver keeps moving on its own if this script is killed with
      "kill -9", or the board crashes. Run "stop", or switch off the 12 V.
    * There are no limit switches. On a linear actuator, start with small
      --steps values so it cannot hit the end of its travel.
    * Movement is timed, not counted: --steps is approximate.
    * Set --current to suit your motor's rating. The default is deliberately low.
"""

import argparse
import math
import os
import signal
import sys
import time

try:
    import serial
except ImportError:
    sys.exit("pyserial is missing. Install it with:  pip install pyserial")

MOTORS = (1, 2)  # also the UART address, set by the MS1/MS2 pins

# Registers (TMC2209 datasheet)
GCONF, GSTAT, IFCNT, NODECONF, IOIN = 0x00, 0x01, 0x02, 0x03, 0x06
IHOLD_IRUN, TPOWERDOWN, VACTUAL = 0x10, 0x11, 0x22
CHOPCONF, DRV_STATUS = 0x6C, 0x6F

CLOCK_HZ = 12_000_000     # driver's internal oscillator
SENSE_OHMS = 0.11         # sense resistor on common TMC2209 modules; check yours
CHOPCONF_BASE = 0x10000053  # reset value: interpolation on, chopper on
MAX_SPEED = 1000          # full steps/s
MAX_CURRENT_MA = 1200     # RMS
MAX_SECONDS = 3600


class DriverError(Exception):
    pass


def crc8(data):
    crc = 0
    for byte in data:
        for _ in range(8):
            if (crc >> 7) ^ (byte & 1):
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
            byte >>= 1
    return crc


def frame(*values):
    data = bytes(values)
    return data + bytes([crc8(data)])


class Bus:
    """The single UART shared by both drivers."""

    def __init__(self, port, baudrate):
        # exclusive: a second copy of the script would corrupt the traffic
        self.serial = serial.Serial(port, baudrate, timeout=0.01,
                                    write_timeout=0.5, exclusive=True)

    def write(self, address, register, value):
        payload = (value & 0xFFFFFFFF).to_bytes(4, "big")
        self.serial.write(frame(0x05, address, register | 0x80, *payload))
        self.serial.flush()
        time.sleep(0.002)

    def read(self, address, register, attempts=3):
        header = bytes([0x05, 0xFF, register])
        for _ in range(attempts):
            self.serial.reset_input_buffer()
            self.serial.write(frame(0x05, address, register))
            self.serial.flush()
            received = bytearray()
            deadline = time.monotonic() + 0.1
            while time.monotonic() < deadline:
                received += self.serial.read(64)
                # Our own request may be echoed back, so search for the reply.
                start = received.find(header)
                if start >= 0 and len(received) >= start + 8:
                    reply = received[start:start + 8]
                    if crc8(reply[:7]) == reply[7]:
                        return int.from_bytes(reply[3:7], "big")
                    break
        raise DriverError(
            f"no answer from driver {address}. Check 12 V and 3.3 V power, "
            "and that the serial console is disabled on this port."
        )

    def write_checked(self, address, register, value):
        """Write, then confirm through the driver's write counter."""
        before = self.read(address, IFCNT)
        self.write(address, register, value)
        if self.read(address, IFCNT) != (before + 1) & 0xFF:
            raise DriverError(f"driver {address} did not accept a setting")

    def close(self):
        self.serial.close()


def chopconf(microsteps, low_range, enabled):
    value = CHOPCONF_BASE & ~((0xF << 24) | (1 << 17) | 0xF)
    value |= (8 - int(math.log2(microsteps))) << 24
    value |= int(low_range) << 17
    value |= 3 if enabled else 0  # TOFF=0 switches the motor outputs off
    return value


def current_setting(milliamps):
    """Return (current scale 0..31, use low sense-voltage range)."""
    for low_range, volts in ((True, 0.180), (False, 0.325)):
        full_scale_ma = volts / (SENSE_OHMS + 0.02) / math.sqrt(2) * 1000
        scale = int(milliamps / full_scale_ma * 32) - 1
        if scale <= 31:
            return max(scale, 0), low_range
    return 31, False


def configure(bus, address, microsteps, milliamps):
    run_scale, low_range = current_setting(milliamps)
    bus.write_checked(address, VACTUAL, 0)
    # UART control, current and microsteps set by registers, quiet StealthChop
    bus.write_checked(address, GCONF, (1 << 6) | (1 << 7) | (1 << 8))
    hold_scale = run_scale // 2
    bus.write_checked(address, IHOLD_IRUN, hold_scale | (run_scale << 8) | (6 << 16))
    bus.write_checked(address, TPOWERDOWN, 20)
    bus.write_checked(address, CHOPCONF, chopconf(microsteps, low_range, True))
    bus.write(address, GSTAT, 0x7)  # clear old reset/error flags
    return low_range


def faults(bus, address):
    """List of problems the driver is reporting right now."""
    gstat = bus.read(address, GSTAT)
    status = bus.read(address, DRV_STATUS)
    found = []
    if gstat & 0x1:
        found.append("driver has reset (power dip?)")
    if gstat & 0x4:
        found.append("motor supply too low (is 12 V on?)")
    if status & 0x2:
        found.append("overheated and shut down")
    if status & 0x3C:
        found.append("short circuit on the motor wiring")
    if gstat & 0x2 and not found:
        found.append("driver error")
    return found


def show_status(bus, motors):
    healthy = True
    for address in motors:
        try:
            ioin = bus.read(address, IOIN)
            problems = faults(bus, address)
        except DriverError as exc:
            print(f"Motor {address}: {exc}")
            healthy = False
            continue
        enabled = not ioin & 0x1
        print(f"Motor {address}: responding, chip version 0x{ioin >> 24:02X}, "
              f"EN pin {'low (enabled)' if enabled else 'HIGH (disabled)'}")
        for problem in problems:
            print(f"    warning: {problem}")
        healthy = healthy and enabled
    return healthy


def stop(bus, address, release=True):
    """Stop using blind writes, so it works even if replies are not arriving."""
    for _ in range(3):
        bus.write(address, VACTUAL, 0)
        if release:
            bus.write(address, CHOPCONF, chopconf(16, True, False))


def move(bus, address, speed, seconds, accel, microsteps, reverse):
    """Ramp up, cruise, ramp down. speed in full steps/s, seconds may be inf."""
    sign = -1 if reverse else 1
    start = time.monotonic()
    next_check = start + 0.5
    while True:
        now = time.monotonic()
        elapsed = now - start
        if elapsed >= seconds:
            break
        current = min(speed, accel * elapsed, accel * (seconds - elapsed))
        velocity = round(current * microsteps * 2**24 / CLOCK_HZ)
        bus.write(address, VACTUAL, sign * velocity)
        if now >= next_check:
            problems = faults(bus, address)
            if problems:
                raise DriverError("; ".join(problems))
            next_check = now + 0.5
        time.sleep(0.02)
    bus.write(address, VACTUAL, 0)


def duration_for_steps(steps, speed, accel):
    if steps < speed**2 / accel:  # too short to reach full speed
        return 2 * math.sqrt(steps / accel)
    return steps / speed + speed / accel


def number(low, high):
    def parse(text):
        value = float(text)
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f"must be from {low} to {high}")
        return value
    return parse


def parse_args():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", default=os.environ.get("TMC2209_PORT", "/dev/ttyS2"))
    parser.add_argument("--baudrate", type=int, default=115200)
    commands = parser.add_subparsers(dest="command", required=True)

    for name, text in (("status", "check the drivers"), ("stop", "stop and release")):
        sub = commands.add_parser(name, help=text)
        sub.add_argument("motor", type=int, nargs="?", choices=MOTORS)

    run = commands.add_parser("run", help="move one motor")
    run.add_argument("motor", type=int, choices=MOTORS)
    length = run.add_mutually_exclusive_group(required=True)
    length.add_argument("--seconds", type=number(0.05, MAX_SECONDS))
    length.add_argument("--steps", type=number(1, 1_000_000), help="full steps")
    length.add_argument("--forever", action="store_true", help="until Ctrl+C")
    run.add_argument("--speed", type=number(1, MAX_SPEED), default=200,
                     help="full steps per second (default 200)")
    run.add_argument("--accel", type=number(10, 5000), default=400,
                     help="full steps per second squared (default 400)")
    run.add_argument("--current", type=number(100, MAX_CURRENT_MA), default=300,
                     help="motor current, mA RMS (default 300)")
    run.add_argument("--microsteps", type=int, default=16,
                     choices=(1, 2, 4, 8, 16, 32, 64, 128, 256))
    run.add_argument("--reverse", action="store_true")
    run.add_argument("--hold", action="store_true",
                     help="keep the motor powered (holding) after the move")
    return parser.parse_args()


def interrupt(signum, _frame):
    raise KeyboardInterrupt


def main():
    args = parse_args()
    for name in ("SIGINT", "SIGTERM", "SIGHUP"):
        signal.signal(getattr(signal, name), interrupt)

    try:
        bus = Bus(args.port, args.baudrate)
    except (serial.SerialException, OSError, ValueError) as exc:
        print(f"Cannot open {args.port}: {exc}", file=sys.stderr)
        return 1

    motors = (args.motor,) if args.motor else MOTORS
    try:
        # With two drivers on one line, both need a longer reply delay.
        for address in MOTORS:
            bus.write(address, NODECONF, 2 << 8)

        if args.command == "status":
            return 0 if show_status(bus, motors) else 1

        if args.command == "stop":
            for address in motors:
                stop(bus, address)
            print("Stop command sent.")
            return 0

        address = args.motor
        if bus.read(address, IOIN) & 0x1:
            raise DriverError(
                f"driver {address} is disabled: its EN pin is high. "
                "Connect EN to GND.")

        seconds = args.seconds
        if args.steps:
            seconds = duration_for_steps(args.steps, args.speed, args.accel)
        elif args.forever:
            seconds = math.inf

        holding = False
        try:
            low_range = configure(bus, address, args.microsteps, args.current)
            length = "until Ctrl+C" if args.forever else f"for {seconds:.1f} s"
            print(f"Motor {address} running {length}. Ctrl+C stops it.")
            move(bus, address, args.speed, seconds, args.accel,
                 args.microsteps, args.reverse)
            holding = args.hold
            if holding:
                bus.write(address, CHOPCONF,
                          chopconf(args.microsteps, low_range, True))
            print("Done.")
        finally:
            # Don't let a second Ctrl+C interrupt the stop itself.
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            if not holding:
                stop(bus, address)
        return 0
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except (DriverError, serial.SerialException, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        bus.close()


if __name__ == "__main__":
    sys.exit(main())