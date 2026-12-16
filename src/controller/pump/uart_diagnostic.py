"""Read-only UART diagnostic for the TMC2209 pump drivers on the Rock 5B."""

from __future__ import annotations

import argparse
import sys
from typing import Protocol

SYNC = 0x05
MASTER_ADDRESS = 0xFF
REGISTERS = {"IOIN": 0x06, "IFCNT": 0x02, "GCONF": 0x00}


class SerialPort(Protocol):
    def reset_input_buffer(self) -> None: ...

    def write(self, data: bytes) -> int: ...

    def flush(self) -> None: ...

    def read(self, size: int) -> bytes: ...


def crc8(data: bytes) -> int:
    """Calculate the TMC2209 UART CRC (polynomial 0x07, LSB-first input)."""
    crc = 0
    for byte in data:
        for _ in range(8):
            if ((crc >> 7) ^ (byte & 1)) != 0:
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
            byte >>= 1
    return crc


def build_read_request(address: int, register: int) -> bytes:
    if not 0 <= address <= 3:
        raise ValueError("TMC2209 slave address must be in the range 0..3")
    if not 0 <= register <= 0x7F:
        raise ValueError("TMC2209 register address must be in the range 0..127")

    frame = bytes((SYNC, address, register))
    return frame + bytes((crc8(frame),))


def parse_read_response(response: bytes, register: int) -> int:
    if len(response) != 8:
        raise ValueError(f"expected 8 response bytes, received {response.hex() or 'none'}")
    if response[:3] != bytes((SYNC, MASTER_ADDRESS, register)):
        raise ValueError(f"unexpected response header: {response[:3].hex()}")
    if crc8(response[:-1]) != response[-1]:
        raise ValueError(f"response CRC mismatch: {response.hex()}")
    return int.from_bytes(response[3:7], byteorder="big")


def read_register(port: SerialPort, address: int, register: int) -> int:
    port.reset_input_buffer()
    request = build_read_request(address, register)
    if port.write(request) != len(request):
        raise OSError("serial port did not write the complete request")
    port.flush()
    return parse_read_response(port.read(8), register)


def main() -> int:
    parser = argparse.ArgumentParser(description="Read TMC2209 registers without moving the pump.")
    parser.add_argument("--port", default="/dev/ttyS2", help="ROCK 5B UART device")
    parser.add_argument("--baud", type=int, default=115200, help="UART baud rate")
    parser.add_argument("--address", type=int, choices=range(4), default=1, help="TMC2209 address")
    parser.add_argument("--timeout", type=float, default=0.2, help="serial timeout in seconds")
    args = parser.parse_args()

    try:
        import serial
    except ImportError:
        print("pyserial is required (install the `pyserial` package).", file=sys.stderr)
        return 2

    try:
        with serial.Serial(
            args.port,
            baudrate=args.baud,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=args.timeout,
            write_timeout=args.timeout,
        ) as port:
            values = {}
            for name, register in REGISTERS.items():
                values[name] = read_register(port, args.address, register)
                print(f"{name} (0x{register:02X}): 0x{values[name]:08X}")
    except (OSError, ValueError) as error:
        print(f"UART diagnostic failed: {error}", file=sys.stderr)
        return 1

    version = (values["IOIN"] >> 24) & 0xFF
    if version != 0x21:
        print(f"Warning: IOIN version is 0x{version:02X}; TMC2209 expects 0x21.")
    print("UART register reads succeeded; no motor movement was attempted.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
