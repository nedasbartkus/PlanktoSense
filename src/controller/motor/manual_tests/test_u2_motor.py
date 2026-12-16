import struct
import time
import serial

# ==========================================
# Hardware Configuration (from Schematic)
# ==========================================
UART_PORT = "/dev/ttyS2"  # ROCK 5B Pins 8 (TX) and 10 (RX)
BAUD_RATE = 115200
U2_SLAVE_ADDR = 0x02      # MS1 = GND (0), MS2 = +3.3V (1) -> Address 2

# TMC2209 Register Addresses
REG_GCONF      = 0x00
REG_IFCNT      = 0x02
REG_IHOLD_IRUN = 0x10
REG_VACTUAL    = 0x22
REG_CHOPCONF   = 0x6C

WRITE_FLAG     = 0x80


def calc_crc(data: bytes) -> int:
    """Calculates the TMC2209 8-bit CRC (polynomial x^8 + x^2 + x^1 + 1)."""
    crc = 0
    for byte in data:
        for _ in range(8):
            if (crc >> 7) ^ (byte & 0x01):
                crc = ((crc << 1) ^ 0x07) & 0xFF
            else:
                crc = (crc << 1) & 0xFF
            byte >>= 1
    return crc


def write_register(ser: serial.Serial, addr: int, reg: int, value: int):
    """Writes a 32-bit unsigned/signed value to a TMC2209 register via UART."""
    # Pack 32-bit big-endian value
    payload = struct.pack(">BBBI", 0x05, addr, reg | WRITE_FLAG, value & 0xFFFFFFFF)
    crc = calc_crc(payload)
    datagram = payload + bytes([crc])

    ser.reset_input_buffer()
    ser.write(datagram)
    ser.flush()
    # Small delay to allow single-wire echo & driver processing
    time.sleep(0.005)
    # Clear the echoed bytes if TX and RX are tied together
    ser.read(len(datagram))


def read_register(ser: serial.Serial, addr: int, reg: int) -> int | None:
    """Reads a 32-bit register from the TMC2209 via UART."""
    payload = struct.pack(">BBB", 0x05, addr, reg & 0x7F)
    crc = calc_crc(payload)
    datagram = payload + bytes([crc])

    ser.reset_input_buffer()
    ser.write(datagram)
    ser.flush()
    time.sleep(0.01)

    # Note: If TX and RX are tied on a single-wire bus, the first 4 bytes read
    # will be our own transmitted request datagram, followed by the 8-byte reply.
    response = ser.read(12)
    if len(response) < 8:
        return None

    # Extract the last 8 bytes (the reply datagram from TMC2209)
    reply = response[-8:]
    if calc_crc(reply[:-1]) != reply[-1]:
        print("CRC mismatch on read!")
        return None

    _, master_addr, reply_reg, value = struct.unpack(">BBBI", reply[:-1])
    if master_addr == 0xFF and reply_reg == (reg & 0x7F):
        return value
    return None


def main():
    print(f"Opening {UART_PORT} at {BAUD_RATE} baud for TMC2209 U2 (Addr {U2_SLAVE_ADDR})...")
    ser = serial.Serial(UART_PORT, BAUD_RATE, timeout=0.1)

    try:
        # 1. Verify UART communication by reading IFCNT (Interface Transmission Counter)
        ifcnt_before = read_register(ser, U2_SLAVE_ADDR, REG_IFCNT)
        if ifcnt_before is None:
            print("ERROR: No response from U2. Check +12V VM power, +3.3V VIO, and UART wiring.")
            return
        print(f"Connected to U2! Initial IFCNT = {ifcnt_before}")

        # 2. Configure GCONF:
        # Bit 6 (pdn_disable = 1): Disable PDN_UART pin functionality so UART works cleanly
        # Bit 7 (mstep_reg_select = 1): Select microstepping via MRES register instead of MS1/MS2 pins
        gconf_val = (1 << 6) | (1 << 7)
        write_register(ser, U2_SLAVE_ADDR, REG_GCONF, gconf_val)

        # 3. Configure Motor Current (IHOLD_IRUN):
        # IHOLD = 8 (bits 0..4), IRUN = 16 (bits 8..12), IHOLDDELAY = 4 (bits 16..19)
        # Note: Adjust IRUN (0-31) according to your stepper motor's rated current!
        ihold_irun = (4 << 16) | (16 << 8) | 8
        write_register(ser, U2_SLAVE_ADDR, REG_IHOLD_IRUN, ihold_irun)

        # 4. Enable Driver Stage (CHOPCONF):
        # Set TOFF = 3 (bits 0..3) and MRES = 4 (16 microsteps, bits 24..27)
        chopconf = (4 << 24) | 3
        write_register(ser, U2_SLAVE_ADDR, REG_CHOPCONF, chopconf)

        # Verify write succeeded
        ifcnt_after = read_register(ser, U2_SLAVE_ADDR, REG_IFCNT)
        print(f"Configuration written. New IFCNT = {ifcnt_after}")

        # 5. Spin Motor Forward using VACTUAL (UART velocity control)
        # VACTUAL is a 24-bit signed integer (+ / - microsteps per t = 2^24 / f_CLK)
        speed_fwd = 15000
        print(f"Spinning U2 motor FORWARD (VACTUAL = {speed_fwd}) for 3 seconds...")
        write_register(ser, U2_SLAVE_ADDR, REG_VACTUAL, speed_fwd)
        time.sleep(3)

        # 6. Stop Motor
        print("Stopping motor...")
        write_register(ser, U2_SLAVE_ADDR, REG_VACTUAL, 0)
        time.sleep(1)

        # 7. Spin Motor Reverse
        speed_rev = -15000
        print(f"Spinning U2 motor REVERSE (VACTUAL = {speed_rev}) for 3 seconds...")
        write_register(ser, U2_SLAVE_ADDR, REG_VACTUAL, speed_rev)
        time.sleep(3)

        # 8. Stop Motor & Disable Driver Outputs (TOFF = 0)
        print("Stopping motor and disabling driver stage...")
        write_register(ser, U2_SLAVE_ADDR, REG_VACTUAL, 0)
        write_register(ser, U2_SLAVE_ADDR, REG_CHOPCONF, (4 << 24) | 0)
        print("Test complete.")

    except KeyboardInterrupt:
        print("\nInterrupted! Stopping motor...")
        write_register(ser, U2_SLAVE_ADDR, REG_VACTUAL, 0)
    finally:
        ser.close()


if __name__ == "__main__":
    main()
