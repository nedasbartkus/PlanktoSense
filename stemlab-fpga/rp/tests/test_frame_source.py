import numpy as np
import pytest

from stemlab_fpga import N_PIXELS
from stemlab_fpga.frame_source import HardwareSource, SimulatedSource


def test_simulated_source_returns_uint16_frame_of_configured_length():
    source = SimulatedSource(n_pixels=128, line_rate_hz=1000, seed=3)
    source.open()
    try:
        frame = source.read_frame(timeout=1)
        assert frame.shape == (128,)
        assert frame.dtype == np.uint16
        assert np.any(frame > 0)
    finally:
        source.close()


def test_simulated_source_uses_default_pixel_count():
    source = SimulatedSource(line_rate_hz=1000, seed=1)
    source.open()
    try:
        assert source.read_frame(timeout=1).shape == (N_PIXELS,)
    finally:
        source.close()


def test_simulated_source_timeout_and_open_state():
    source = SimulatedSource(line_rate_hz=0.1, seed=1)
    source.open()
    source.read_frame(timeout=0)
    with pytest.raises(TimeoutError):
        source.read_frame(timeout=0)
    source.close()
    with pytest.raises(RuntimeError):
        source.read_frame()


def test_hardware_source_explains_missing_interface():
    with pytest.raises(NotImplementedError, match="TODO\\(interface\\)"):
        HardwareSource().open()
