import pytest

from stemlab_fpga.led_control import LP5814


class RecordingBus:
    def __init__(self):
        self.writes = []

    def write_byte_data(self, address, register, value):
        self.writes.append((address, register, value))


def make_controller(currents=None):
    bus = RecordingBus()
    controller = LP5814(
        bus,
        currents or {1: 10.0, 2: 15.0, 3: 20.0, 4: 25.0},
    )
    return controller, bus


def test_initialize_configures_outputs_and_leaves_them_off():
    controller, bus = make_controller()

    controller.initialize()

    assert bus.writes[:5] == [
        (0x2C, 0x0E, 0xCC),
        (0x2C, 0x00, 0x01),
        (0x2C, 0x01, 0x00),
        (0x2C, 0x02, 0x0F),
        (0x2C, 0x0F, 0x55),
    ]
    assert bus.writes[-4:] == [
        (0x2C, 0x18, 0),
        (0x2C, 0x19, 0),
        (0x2C, 0x1A, 0),
        (0x2C, 0x1B, 0),
    ]


def test_channel_switch_turns_every_output_off_before_enabling_one():
    controller, bus = make_controller()
    controller.initialize()
    bus.writes.clear()

    controller.select_channel(3)

    assert bus.writes == [
        (0x2C, 0x18, 0),
        (0x2C, 0x19, 0),
        (0x2C, 0x1A, 0),
        (0x2C, 0x1B, 0),
        (0x2C, 0x1A, 255),
    ]


def test_channel_zero_is_all_off_and_close_disables_chip():
    controller, bus = make_controller()
    controller.initialize()
    bus.writes.clear()

    controller.select_channel(0)
    controller.close()

    assert bus.writes[-5:] == [
        (0x2C, 0x18, 0),
        (0x2C, 0x19, 0),
        (0x2C, 0x1A, 0),
        (0x2C, 0x1B, 0),
        (0x2C, 0x00, 0),
    ]


def test_high_current_range_is_enabled_only_when_requested_current_needs_it():
    controller, bus = make_controller({1: 40.0, 2: 15.0, 3: 20.0, 4: 25.0})

    controller.initialize()

    assert (0x2C, 0x01, 0x01) in bus.writes


@pytest.mark.parametrize(
    "currents",
    [
        {1: 10.0},
        {1: 0.0, 2: 10.0, 3: 10.0, 4: 10.0},
        {1: 52.0, 2: 10.0, 3: 10.0, 4: 10.0},
    ],
)
def test_invalid_current_configuration_is_rejected(currents):
    with pytest.raises(ValueError):
        make_controller(currents)


def test_select_requires_initialization_and_valid_channel():
    controller, _ = make_controller()
    with pytest.raises(RuntimeError, match="not initialized"):
        controller.select_channel(1)

    controller.initialize()
    with pytest.raises(ValueError, match="0..4"):
        controller.select_channel(5)


def test_initialization_failure_forces_outputs_off_and_disables_chip():
    class FailingBus(RecordingBus):
        failed = False

        def write_byte_data(self, address, register, value):
            if register == 0x14 and not self.failed:
                self.failed = True
                raise OSError("injected I2C failure")
            super().write_byte_data(address, register, value)

    bus = FailingBus()
    controller = LP5814(bus, {1: 10.0, 2: 15.0, 3: 20.0, 4: 25.0})

    with pytest.raises(OSError, match="injected I2C failure"):
        controller.initialize()

    assert bus.writes[-5:] == [
        (0x2C, 0x18, 0),
        (0x2C, 0x19, 0),
        (0x2C, 0x1A, 0),
        (0x2C, 0x1B, 0),
        (0x2C, 0x00, 0),
    ]
