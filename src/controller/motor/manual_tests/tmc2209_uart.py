#!/usr/bin/env python3
"""Shared UART helpers for TMC2209 drivers on the Mainboard."""

import struct
import time
import serial

REG_GCONF = 0x00
REG_IFCNT = 0x02
REG_IHOLD_IRUN = 0x10
REG_VACTUAL = 0x22
REG_CHOPCONF = 0x6C
WRITE_FLAG = 0x80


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


def configure_driver(ser: serial.Serial, addr: int, irun: int, ihold: int, mres: int = 4) -> None:
    write_reg(ser, addr, REG_GCONF, (1 << 6) | (1 << 7))
    ihold_irun = (4 << 16) | ((irun & 0x1F) << 8) | (ihold & 0x1F)
    write_reg(ser, addr, REG_IHOLD_IRUN, ihold_irun)
    chopconf = ((mres & 0x0F) << 24) | 3
    write_reg(ser, addr, REG_CHOPCONF, chopconf)


def set_velocity(ser: serial.Serial, addr: int, vactual: int) -> None:
    vactual = max(-8388607, min(8388607, int(vactual)))
    write_reg(ser, addr, REG_VACTUAL, vactual)


def disable_driver(ser: serial.Serial, addr: int, mres: int = 4) -> None:
    set_velocity(ser, addr, 0)
    write_reg(ser, addr, REG_CHOPCONF, ((mres & 0x0F) << 24) | 0)
