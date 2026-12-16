import pytest

from pump.uart_diagnostic import (
    build_read_request,
    crc8,
    parse_read_response,
    read_register,
)


class FakeSerial:
    def __init__(self, response: bytes):
        self.response = response
        self.request = None

    def reset_input_buffer(self):
        pass

    def write(self, data: bytes) -> int:
        self.request = data
        return len(data)

    def flush(self):
        pass

    def read(self, size: int) -> bytes:
        assert size == 8
        return self.response


def response_frame(register: int, value: int) -> bytes:
    frame = bytes((0x05, 0xFF, register)) + value.to_bytes(4, "big")
    return frame + bytes((crc8(frame),))


def test_crc8_matches_tmc2209_reference_vector():
    assert crc8(bytes.fromhex("05 00 00")) == 0x48


def test_read_register_sends_request_and_decodes_response():
    serial = FakeSerial(response_frame(0x06, 0x21000000))

    assert read_register(serial, 1, 0x06) == 0x21000000
    assert serial.request == bytes.fromhex("05 01 06 D9")


def test_read_register_rejects_bad_response_crc():
    response = bytearray(response_frame(0x06, 0x21000000))
    response[-1] ^= 0x01

    with pytest.raises(ValueError, match="CRC mismatch"):
        parse_read_response(bytes(response), 0x06)


@pytest.mark.parametrize("address", [-1, 4])
def test_read_request_rejects_invalid_address(address):
    with pytest.raises(ValueError, match="address"):
        build_read_request(address, 0x06)
