# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Light controller: light (upstream) / actuator/light -> status/light, led-operating-time."""

import asyncio
import time
from typing import Any

from planktosense_common import HalMode, Service, hal_mode

from .hal import LightHAL, MockLight, RealLight


class LightService(Service):
    name = "light"
    command_family = "actuator"
    # Upstream PlanktoScope uses the bare "light" topic (lib/scope.js, backend factory.js).
    extra_command_topics = ("light",)

    hal: LightHAL

    def __init__(self, hal: LightHAL) -> None:
        super().__init__(hal)
        self.chronometer: int | None = None

    async def on_connected(self) -> None:
        await self.publish_status_light()

    async def on_shutdown(self) -> None:
        await self.handle_off({})

    async def handle_on(self, payload: dict[str, Any]) -> None:
        value = payload.get("value", 1)
        value = max(0.0, min(value, 1))

        if value == 0:
            await self.handle_off(payload)
            return

        if self.chronometer is None:
            self.chronometer = int(time.time())

        self.hal.on()
        self.hal.set_value(value)

        await self.publish_status_light()

    async def handle_set_rgb(self, payload: dict[str, Any]) -> None:
        try:
            red, green, blue = (float(payload[color]) for color in ("red", "green", "blue"))
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"set-rgb needs red, green and blue values: {e!r}") from e
        if any(not 0 <= channel <= 1 for channel in (red, green, blue)):
            raise ValueError("RGB channels must be between 0 and 1")
        if red == green == blue == 0:
            await self.handle_off(payload)
            return
        if self.chronometer is None:
            self.chronometer = int(time.time())
        self.hal.on()
        self.hal.set_rgb(red, green, blue)
        await self.publish_status_light()

    async def handle_off(self, payload: dict[str, Any]) -> None:
        self.hal.off()

        await self.publish_status_light()

        try:
            await self.save_operating_time()
        except Exception as e:
            print(e)

    async def handle_save(self, payload: dict[str, Any]) -> None:
        self.hal.save()

    async def publish_status_light(self) -> None:
        value = self.hal.get_value()
        await self.publish_legacy_status(
            {
                "status": "Off" if self.hal.is_off() else "On",
                "value": value,
                "rgb": list(self.hal.get_rgb()),
            }
        )

    async def save_operating_time(self) -> None:
        if self.chronometer is None:
            return

        operating_time = int(time.time()) - self.chronometer

        payload = {
            "action": "increment",
            "seconds": operating_time,
        }
        await self.publish("led-operating-time", payload)
        self.chronometer = None


async def make_hal() -> LightHAL:
    if hal_mode() is HalMode.MOCK:
        return MockLight()
    return RealLight()


def main():
    LightService(asyncio.run(make_hal())).run()


if __name__ == "__main__":
    main()
