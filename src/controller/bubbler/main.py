# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Bubbler controller: actuator/bubbler -> status/bubbler (upstream topics and payloads).

TODO(bubbler): confirm whether PlanktoSense still needs the bubbler.
"""

import asyncio
import sys
from typing import Any

from planktosense_common import HalMode, Service, hal_mode

import helpers

from .hal import BubblerHAL, MockBubbler, RealBubbler

# Calibrated configuration
DAC_MIN_START = 1030  # Value at 25%
DAC_MAX_POWER = 1300  # Value at 100%
KICKSTART_DURATION = 0.1  # 100ms to overcome inertia


# Translate a normalized value 0-1 to a DAC value with a special calibration : 0.25 -> 0.272, 1.0 -> 0.350.
def map_value_to_dac(value: float) -> int:
    value = max(0.0, min(value, 1.0))

    # For values between 1% and 24% (e.g. via slider)
    # we slowly increase between 0 and DAC_MIN_START
    if value < 0.25:
        dac = (value / 0.25) * DAC_MIN_START
    # Strict linear interpolation for range [25% - 100%]
    # At 25%, the right hand side is 0, we've got DAC_MIN_START
    # At 100%, the fraction equals 1, we've got DAC_MAX_POWER
    else:
        dac = DAC_MIN_START + ((value - 0.25) / 0.75) * (DAC_MAX_POWER - DAC_MIN_START)

    return int(round(max(0, min(dac, DAC_MAX_POWER))))


# Reverse of map_value_to_dac
def map_dac_to_value(dac: int) -> float:
    dac = max(0, min(dac, DAC_MAX_POWER))

    if dac < DAC_MIN_START:
        value = (dac / DAC_MIN_START) * 0.25
    else:
        value = 0.25 + ((dac - DAC_MIN_START) / (DAC_MAX_POWER - DAC_MIN_START)) * 0.75

    return max(0.0, min(value, 1.0))


class BubblerService(Service):
    name = "bubbler"
    command_family = "actuator"

    hal: BubblerHAL

    def __init__(self, hal: BubblerHAL) -> None:
        super().__init__(hal)
        # Restore value from DAC
        self.state_value = map_dac_to_value(hal.get_raw_value())

    async def on_connected(self) -> None:
        await self.publish_status_bubbler()

    async def on_shutdown(self) -> None:
        await self.handle_off({})

    async def handle_on(self, payload: dict[str, Any]) -> None:
        value = payload.get("value", 1)
        value = max(0.0, min(value, 1))

        if value == 0:
            await self.handle_off(payload)
            return

        self.state_value = value

        # If pump was off, kickstart
        if value >= 0.25 and self.hal.is_off():
            self.hal.set_raw_value(DAC_MAX_POWER)  # Kickstart with max power
            await asyncio.sleep(KICKSTART_DURATION)

        self.hal.set_raw_value(map_value_to_dac(value))
        await self.publish_status_bubbler()

    async def handle_off(self, payload: dict[str, Any]) -> None:
        self.hal.off()
        self.state_value = 0
        await self.publish_status_bubbler()

    async def handle_save(self, payload: dict[str, Any]) -> None:
        self.hal.save()

    async def publish_status_bubbler(self) -> None:
        await self.publish_legacy_status(
            {"status": "Off" if self.hal.is_off() else "On", "value": self.state_value}
        )


async def make_hal() -> BubblerHAL:
    if hal_mode() is HalMode.MOCK:
        return MockBubbler()
    # There is no GPIO bubbler on PlanktoScope HAT < 3.3
    # only USB powered bubbler
    if (await helpers.get_hat_version()) != 3.3:
        sys.exit()
    return RealBubbler()


def main():
    BubblerService(asyncio.run(make_hal())).run()


if __name__ == "__main__":
    main()
