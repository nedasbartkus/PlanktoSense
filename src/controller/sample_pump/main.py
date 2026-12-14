# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""Environmental/sample-pump controller: actuator/sample_pump -> status/sample_pump."""

import asyncio
import math
from typing import Any

from planktosense_common import Service, select_hal

from .hal import MockSamplePump, RealSamplePump, SamplePumpHAL


class SamplePumpService(Service):
    name = "sample_pump"
    command_family = "actuator"

    hal: SamplePumpHAL

    def __init__(self, hal: SamplePumpHAL) -> None:
        super().__init__(hal)

    async def on_connected(self) -> None:
        await self.publish_status_sample_pump()

    async def on_shutdown(self) -> None:
        await self.handle_stop({})

    async def handle_set_speed(self, payload: dict[str, Any]) -> None:
        try:
            speed = float(payload["speed"])
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"set-speed needs a numeric speed: {e!r}") from e
        if not math.isfinite(speed) or not -1 <= speed <= 1:
            raise ValueError("speed must be between -1 and 1")
        await asyncio.to_thread(self.hal.set_speed, speed)
        await self.publish_status_sample_pump()

    async def handle_stop(self, payload: dict[str, Any]) -> None:
        await asyncio.to_thread(self.hal.stop)
        await self.publish_status_sample_pump()

    async def publish_status_sample_pump(self) -> None:
        speed = self.hal.get_speed()
        await self.publish_legacy_status({"status": "Off" if speed == 0 else "On", "speed": speed})


def main() -> None:
    SamplePumpService(select_hal(MockSamplePump, RealSamplePump)).run()


if __name__ == "__main__":
    main()
