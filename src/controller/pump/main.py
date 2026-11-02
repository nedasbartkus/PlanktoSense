# TODO Adjust to Rock 5B
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Pump controller: actuator/pump -> status/pump.

Same topics and payloads as upstream PlanktoScope (lib/scope.js and the imager's
_PumpClient depend on them). Ported onto planktosense_common.Service; the motor driver
now sits behind pump/hal.py.
"""

import asyncio
import sys
from typing import Any

from loguru import logger
from planktosense_common import Service, select_hal

import helpers

from .hal import MockPump, PumpHAL, RealPump


class PumpService(Service):
    name = "pump"
    command_family = "actuator"

    hal: PumpHAL

    def __init__(self, hal: PumpHAL) -> None:
        super().__init__(hal)
        self.pump_steps_per_ml: float | None = None
        self.pump_max_speed: float | None = None
        self.pump_started = False

    async def on_startup(self) -> None:
        try:
            hardware_config = await helpers.read_hardware_config()
        except FileNotFoundError:
            # Upstream behaviour: without hardware.json the pump process exits.
            logger.error(f"{helpers.HARDWARE_CONFIG_PATH} not found, exiting")
            sys.exit(1)

        self.pump_steps_per_ml = hardware_config.get("pump_steps_per_ml")
        self.pump_max_speed = hardware_config.get("pump_max_speed")
        if self.pump_steps_per_ml is None or self.pump_max_speed is None:
            logger.error("pump_steps_per_ml / pump_max_speed missing from hardware.json, exiting")
            sys.exit(1)

        self.hal.configure(self.pump_steps_per_ml, self.pump_max_speed)

    async def on_shutdown(self) -> None:
        await self.handle_stop({})

    async def handle_move(self, payload: dict[str, Any]) -> None:
        try:
            direction = payload["direction"]
            volume = float(payload["volume"])
            flowrate = float(payload["flowrate"])
        except (KeyError, TypeError, ValueError) as e:
            raise ValueError(f"move needs direction, volume and flowrate: {e!r}") from e

        if flowrate == 0:
            raise ValueError("flowrate must not be 0")

        await self.pump(direction, volume, flowrate)

    async def pump(self, direction: str, volume: float, flowrate: float) -> None:
        """Moves the pump stepper

        Args:
            direction (string): direction of the pumping
            volume (float): volume to pump, in mL
            speed (float): speed of pumping, in mL/min. Defaults to pump_max_speed.
        """
        assert self.pump_steps_per_ml is not None
        assert self.pump_max_speed is not None

        # Validation of inputs
        if direction not in ["FORWARD", "BACKWARD"]:
            raise ValueError(f"direction must be FORWARD or BACKWARD, got {direction!r}")

        if flowrate > self.pump_max_speed:
            flowrate = self.pump_max_speed

        self.pump_started = True
        duration = await asyncio.to_thread(self.hal.move, direction, volume, flowrate)
        await self.publish_legacy_status({"status": "Started", "duration": duration})

        # Upstream behaviour kept: after "stop" the HAL reports at_goal, so "Done" still
        # follows "Interrupted" (lib/scope.js pump() waits for "Done").
        while not await asyncio.to_thread(self.hal.at_goal):
            await asyncio.sleep(0.01)

        self.pump_started = False
        await asyncio.to_thread(self.hal.release)
        await self.publish_legacy_status({"status": "Done"})

    async def handle_stop(self, payload: dict[str, Any]) -> None:
        await asyncio.to_thread(self.hal.stop)
        self.pump_started = False
        await self.publish_legacy_status({"status": "Interrupted"})

    async def handle_get_configuration(self, payload: dict[str, Any]) -> dict[str, Any]:
        return {"pump_steps_per_ml": self.pump_steps_per_ml}

    async def handle_set_configuration(self, payload: dict[str, Any]) -> None:
        steps_per_ml = payload.get("pump_steps_per_ml")
        if steps_per_ml is None:
            raise ValueError("pump_steps_per_ml is required")

        await helpers.update_hardware_config({"pump_steps_per_ml": steps_per_ml})

        self.pump_steps_per_ml = steps_per_ml
        assert self.pump_max_speed is not None
        self.hal.configure(steps_per_ml, self.pump_max_speed)


def main():
    PumpService(select_hal(MockPump, RealPump)).run()


if __name__ == "__main__":
    main()
