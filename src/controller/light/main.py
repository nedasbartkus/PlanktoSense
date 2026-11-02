# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Light controller: light (upstream) / actuator/light -> status/light, led-operating-time."""

import asyncio
import sys
import time
from typing import Any

from planktosense_common import HalMode, Service, hal_mode

import helpers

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
            {"status": "Off" if self.hal.is_off() else "On", "value": value}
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
    hat_version = await helpers.get_hat_version()
    if hat_version is None:
        # Upstream behaviour: no hardware.json / hat_version -> exit.
        sys.exit()
    return RealLight(hat_version)


def main():
    LightService(asyncio.run(make_hal())).run()


if __name__ == "__main__":
    main()
