# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""DRV8231A bubbler controller using the upstream actuator/bubbler MQTT topic."""

import asyncio
import math
from typing import Any

from planktosense_common import HalMode, Service, hal_mode

from .hal import BubblerHAL, MockBubbler, RealBubbler

KICKSTART_DURATION = 0.1  # 100ms to overcome inertia


class BubblerService(Service):
    name = "bubbler"
    command_family = "actuator"

    hal: BubblerHAL

    def __init__(self, hal: BubblerHAL) -> None:
        super().__init__(hal)
        self.state_value = hal.get_value()
        self.direction = "FORWARD"

    async def on_connected(self) -> None:
        await self.publish_status_bubbler()

    async def on_shutdown(self) -> None:
        await self.handle_off({})

    async def handle_on(self, payload: dict[str, Any]) -> None:
        try:
            value = float(payload.get("value", 1))
        except (TypeError, ValueError) as e:
            raise ValueError(f"value must be a number: {e!r}") from e
        if not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError("value must be between 0 and 1")
        direction = payload.get("direction", "FORWARD")
        if direction not in ("FORWARD", "BACKWARD"):
            raise ValueError("direction must be FORWARD or BACKWARD")

        if value == 0:
            await self.handle_off(payload)
            return

        self.state_value = value
        self.direction = direction

        # If pump was off, kickstart
        if value >= 0.25 and self.hal.is_off():
            self.hal.set_value(1.0, direction)
            await asyncio.sleep(KICKSTART_DURATION)

        self.hal.set_value(value, direction)
        await self.publish_status_bubbler()

    async def handle_off(self, payload: dict[str, Any]) -> None:
        self.hal.off()
        self.state_value = 0
        await self.publish_status_bubbler()

    async def handle_save(self, payload: dict[str, Any]) -> None:
        self.hal.save()

    async def publish_status_bubbler(self) -> None:
        await self.publish_legacy_status(
            {
                "status": "Off" if self.hal.is_off() else "On",
                "value": self.state_value,
                "direction": self.direction,
            }
        )


async def make_hal() -> BubblerHAL:
    if hal_mode() is HalMode.MOCK:
        return MockBubbler()
    return RealBubbler()


def main():
    BubblerService(asyncio.run(make_hal())).run()


if __name__ == "__main__":
    main()
