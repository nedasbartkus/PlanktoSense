# TODO Adjust to Rock 5B
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Focus controller: actuator/focus -> status/focus (upstream topics and payloads)."""

import asyncio
import sys
from typing import Any

from loguru import logger
from planktosense_common import Service, select_hal

import helpers

from .hal import FocusHAL, MockFocus, RealFocus


class FocusService(Service):
    name = "focus"
    command_family = "actuator"

    hal: FocusHAL

    def __init__(self, hal: FocusHAL) -> None:
        super().__init__(hal)
        # https://github.com/fairscope/PlanktoScope/issues/691
        self.focus_steps_per_mm: float = 27
        # focus max speed is in mm/sec and is limited by the maximum number of pulses per
        # second the PlanktoScope can send
        self.focus_max_speed: float = 5
        self.focus_started = False

    async def on_startup(self) -> None:
        try:
            hardware_config = await helpers.read_hardware_config()
        except FileNotFoundError:
            # Upstream behaviour: without hardware.json the focus process exits.
            logger.error(f"{helpers.HARDWARE_CONFIG_PATH} not found, exiting")
            sys.exit(1)

        # parse the config data. If the key is absent, we are using the default value
        self.focus_steps_per_mm = hardware_config.get("focus_steps_per_mm", self.focus_steps_per_mm)
        self.focus_max_speed = hardware_config.get("focus_max_speed", self.focus_max_speed)
        self.hal.configure(self.focus_steps_per_mm, self.focus_max_speed)

    async def on_shutdown(self) -> None:
        await self.handle_stop({})

    async def handle_move(self, payload: dict[str, Any]) -> None:
        try:
            direction = payload["direction"]
            distance = float(payload["distance"])
            speed = float(payload["speed"] if "speed" in payload else self.focus_max_speed)
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"move needs direction and distance: {e!r}") from e

        await self.focus(direction, distance, speed)

    async def focus(self, direction: str, distance: float, speed: float) -> None:
        """Moves the focus stepper

        direction is either UP or DOWN
        distance is received in mm
        speed is in mm/sec
        """
        # Validation of inputs
        if direction not in ["UP", "DOWN"]:
            raise ValueError(f"direction must be UP or DOWN, got {direction!r}")

        # Stage physical size
        if distance > 45:
            raise ValueError("distance must be <= 45 mm")

        if speed > self.focus_max_speed:
            speed = self.focus_max_speed

        self.focus_started = True
        duration = await asyncio.to_thread(self.hal.move, direction, distance, speed)
        await self.publish_legacy_status({"status": "Started", "duration": duration})

        while not await asyncio.to_thread(self.hal.at_goal):
            await asyncio.sleep(0.01)

        self.focus_started = False
        await asyncio.to_thread(self.hal.release)
        await self.publish_legacy_status({"status": "Done"})

    async def handle_stop(self, payload: dict[str, Any]) -> None:
        await asyncio.to_thread(self.hal.stop)
        self.focus_started = False
        await self.publish_legacy_status({"status": "Interrupted"})


def main():
    FocusService(select_hal(MockFocus, RealFocus)).run()


if __name__ == "__main__":
    main()
