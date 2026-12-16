# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors.
"""MQTT actuator service for the DFR0523 environmental pump."""

import asyncio
import math
from typing import Any

from planktosense_common import Service, select_hal

from .hal import EnvPumpHAL, MockEnvPump, RealEnvPump


class EnvPumpService(Service):
    name = "env-pump"
    command_family = "actuator"

    hal: EnvPumpHAL

    def __init__(self, hal: EnvPumpHAL) -> None:
        super().__init__(hal)
        self._operation_lock = asyncio.Lock()
        self._operation_id = 0
        self._timer_task: asyncio.Task[None] | None = None
        self._running = False
        self._direction: str | None = None
        self._speed = 0.0
        self._pulse_us = 1500

    async def on_connected(self) -> None:
        if self.last_status is None:
            await self._publish_status("Done")
        else:
            await self.publish_legacy_status(self.last_status)

    async def on_shutdown(self) -> None:
        await self.handle_stop({})

    async def handle_run(self, payload: dict[str, Any]) -> None:
        direction = payload.get("direction")
        if direction not in ("cw", "ccw"):
            raise ValueError("direction must be cw or ccw")
        try:
            speed = float(payload.get("speed", 1.0))
        except (TypeError, ValueError) as e:
            raise ValueError(f"speed must be a number: {e!r}") from e
        if (
            isinstance(payload.get("speed", 1.0), bool)
            or not math.isfinite(speed)
            or not 0 <= speed <= 1
        ):
            raise ValueError("speed must be between 0 and 1")

        duration_value = payload.get("duration")
        duration: float | None = None
        if duration_value is not None:
            try:
                duration = float(duration_value)
            except (TypeError, ValueError) as e:
                raise ValueError(f"duration must be a number: {e!r}") from e
            if isinstance(duration_value, bool) or not math.isfinite(duration) or duration <= 0:
                raise ValueError("duration must be > 0")

        async with self._operation_lock:
            await self._stop_locked()
            pulse_us = await asyncio.to_thread(self.hal.start, direction, speed)
            if speed == 0:
                await self._publish_status("Done")
                return

            self._running = True
            self._direction = direction
            self._speed = speed
            self._pulse_us = pulse_us
            self._operation_id += 1
            operation_id = self._operation_id
            await self._publish_status(
                "Started", direction=direction, speed=speed, pulse_us=pulse_us
            )
            if duration is not None:
                self._timer_task = self.spawn(self._stop_after(operation_id, duration))

    async def _stop_after(self, operation_id: int, duration: float) -> None:
        try:
            await asyncio.sleep(duration)
            async with self._operation_lock:
                if operation_id != self._operation_id or not self._running:
                    return
                self._timer_task = None
                await asyncio.to_thread(self.hal.stop)
                self._running = False
                await self._publish_status("Done")
        except asyncio.CancelledError:
            raise

    async def handle_stop(self, payload: dict[str, Any]) -> None:
        async with self._operation_lock:
            await self._stop_locked()

    async def _stop_locked(self) -> None:
        self._operation_id += 1
        timer_task = self._timer_task
        self._timer_task = None
        if timer_task is not None and timer_task is not asyncio.current_task():
            timer_task.cancel()
            try:
                await timer_task
            except asyncio.CancelledError:
                pass

        was_running = self._running
        await asyncio.to_thread(self.hal.stop)
        self._running = False
        if was_running:
            await self._publish_status("Interrupted")

    async def _publish_status(self, status: str, **extra: Any) -> None:
        await self.publish_legacy_status(
            {
                "status": status,
                "direction": self._direction,
                "speed": self._speed,
                "pulse_us": self._pulse_us,
                **extra,
            }
        )


def main() -> None:
    EnvPumpService(select_hal(MockEnvPump, RealEnvPump)).run()


if __name__ == "__main__":
    main()
