# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Camera HAL boundary for the imager.

HAL=real -> camera.hardware.PiCamera (upstream picamera2 code, untouched).
HAL=mock -> MockCamera: same public API, writes synthetic JPEGs with Pillow.

The camera is the Raspberry Pi HQ Camera (IMX477), reused on the Rock 5B.
TODO(imager): picamera2 only runs on Raspberry Pi. On the RK3588 the IMX477 needs a
Rockchip ISP / V4L2 (or libcamera rkisp1) pipeline. Write a RealRockCamera with the
PiCamera API below (open, close, settings, stream_config, capture_file) and return it
from make_camera() instead of PiCamera. Also replace the RTSP preview to mediamtx
(PiCamera.open) and the direct picam2 use in camera/mqtt.py Worker.capture (DNG).
"""

import os
import time
import typing

from planktosense_common import HalMode, hal_mode

from .camera import hardware


class MockCamera:
    """Implements the subset of hardware.PiCamera that the imager uses."""

    def __init__(
        self,
        stream_config: hardware.StreamConfig = hardware.StreamConfig(),
        initial_settings: hardware.SettingsValues = hardware.SettingsValues(),
    ) -> None:
        self._stream_config = stream_config._replace(
            capture_size=stream_config.capture_size or (4056, 3040)
        )
        self._cached_settings = initial_settings
        # camera/mqtt.py Worker.capture reaches into PiCamera._camera (picamera2); there is
        # nothing to reach into in mock mode, so the "capture" action is not supported there.
        self._camera = None
        self._opened = False
        self._frame = 0

    def open(self) -> None:
        self._opened = True

    def close(self) -> None:
        self._opened = False

    @property
    def stream_config(self) -> hardware.StreamConfig:
        return self._stream_config

    @property
    def settings(self) -> hardware.SettingsValues:
        return self._cached_settings

    @settings.setter
    def settings(self, updates: hardware.SettingsValues) -> None:
        if not updates.has_values():
            return
        new_values = self._cached_settings.overlay(updates)
        if errors := new_values.validate():
            raise ValueError(f"Invalid settings: {'; '.join(errors)}")
        self._cached_settings = new_values

    def capture_file(self, path: str) -> None:
        if not self._opened:
            raise RuntimeError("The camera has not been started yet!")
        from PIL import Image, ImageDraw

        # Small synthetic frame (not full resolution) to keep laptop disks happy.
        self._frame += 1
        image = Image.new("RGB", (640, 480), (20, 40, 60))
        draw = ImageDraw.Draw(image)
        for i in range(12):
            x = (self._frame * 37 + i * 53) % 600
            y = (self._frame * 23 + i * 71) % 440
            draw.ellipse((x, y, x + 20 + i, y + 10 + i), fill=(200, 220, 180))
        draw.text((10, 10), f"MOCK {self._frame} {time.strftime('%H:%M:%S')}", fill="white")
        image.save(path, quality=self._cached_settings.jpeg_quality or 95)
        with open(path, "ab") as f:
            os.fsync(f.fileno())


def make_camera(
    initial_settings: hardware.SettingsValues,
) -> typing.Union[hardware.PiCamera, MockCamera]:
    if hal_mode() is HalMode.REAL:
        return hardware.PiCamera(initial_settings=initial_settings)
    return MockCamera(initial_settings=initial_settings)
