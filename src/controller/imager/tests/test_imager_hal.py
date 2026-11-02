# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""The imager keeps its upstream threaded MQTT code; only the camera HAL is unit-tested here.

TODO(imager): end-to-end test of the stop-flow routine against a broker (see compose).
"""

from PIL import Image

from imager.camera import hardware
from imager.hal import MockCamera, make_camera


def test_mock_is_default(monkeypatch):
    monkeypatch.delenv("HAL", raising=False)
    assert isinstance(make_camera(hardware.SettingsValues()), MockCamera)


def test_mock_capture(tmp_path):
    camera = MockCamera(initial_settings=hardware.SettingsValues(jpeg_quality=90))
    camera.open()
    camera.settings = hardware.SettingsValues(image_gain=2.0)
    assert camera.settings.image_gain == 2.0
    assert camera.stream_config.capture_size is not None
    path = tmp_path / "frame.jpg"
    camera.capture_file(str(path))
    assert Image.open(path).format == "JPEG"
    camera.close()
