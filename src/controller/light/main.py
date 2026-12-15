# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoScope project contributors; PlanktoSense contributors.
"""Light controller: light (upstream) / actuator/light -> status/light, led-operating-time."""

import asyncio
import math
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
        self.rgb = (1.0, 1.0, 1.0)
        self.mode = "off"
        self._operation_lock = asyncio.Lock()
        self._operation_id = 0
        self._pattern_task: asyncio.Task[None] | None = None
        self._lit_since: float | None = None
        self._lit_seconds = 0.0
        self._operating_session = False

    async def on_connected(self) -> None:
        await self.publish_status_light()

    async def on_shutdown(self) -> None:
        await self.handle_off({})

    async def handle_on(self, payload: dict[str, Any]) -> None:
        try:
            value = float(payload.get("value", 1))
        except (TypeError, ValueError) as e:
            raise ValueError(f"value must be a number: {e!r}") from e
        if (
            isinstance(payload.get("value", 1), bool)
            or not math.isfinite(value)
            or not 0 <= value <= 1
        ):
            raise ValueError("value must be between 0 and 1")

        if value == 0:
            await self.handle_off(payload)
            return

        async with self._operation_lock:
            await self._cancel_pattern_locked()
            self.rgb = (value, value, value)
            await self._start_led_locked(self.rgb, "constant")

    async def handle_set_rgb(self, payload: dict[str, Any]) -> None:
        rgb = self._read_rgb(payload)
        async with self._operation_lock:
            await self._cancel_pattern_locked()
            self.rgb = rgb
            if rgb == (0.0, 0.0, 0.0):
                self.hal.set_rgb(*rgb)
                await self._turn_off_locked()
            else:
                await self._start_led_locked(rgb, "constant")

    async def handle_flash(self, payload: dict[str, Any]) -> None:
        duration = self._positive_number(payload, "duration", 0.1)
        assert duration is not None
        rgb = self._read_rgb(payload, allow_missing=True)
        async with self._operation_lock:
            await self._cancel_pattern_locked()
            self.rgb = rgb
            if rgb == (0.0, 0.0, 0.0):
                await self._turn_off_locked()
                return
            await self._start_led_locked(rgb, "flash")
            operation_id = self._operation_id
            self._pattern_task = self.spawn(self._flash_for(operation_id, duration))

    async def handle_strobe(self, payload: dict[str, Any]) -> None:
        on_sec = self._positive_number(payload, "on_sec", 0.1)
        off_sec = self._positive_number(payload, "off_sec", 0.1)
        assert on_sec is not None and off_sec is not None
        duration = self._positive_number(payload, "duration", None)
        cycles = payload.get("cycles")
        if cycles is not None and (
            isinstance(cycles, bool) or not isinstance(cycles, int) or cycles < 1
        ):
            raise ValueError("cycles must be an integer >= 1")
        if duration is not None and cycles is not None:
            raise ValueError("strobe accepts either duration or cycles, not both")
        rgb = self._read_rgb(payload, allow_missing=True)

        async with self._operation_lock:
            await self._cancel_pattern_locked()
            self.rgb = rgb
            if rgb == (0.0, 0.0, 0.0):
                await self._turn_off_locked()
                return
            await self._start_led_locked(rgb, "strobe")
            operation_id = self._operation_id
            self._pattern_task = self.spawn(
                self._strobe_for(operation_id, on_sec, off_sec, duration, cycles)
            )

    async def _flash_for(self, operation_id: int, duration: float) -> None:
        await asyncio.sleep(duration)
        await self._finish_pattern(operation_id)

    async def _strobe_for(
        self,
        operation_id: int,
        on_sec: float,
        off_sec: float,
        duration: float | None,
        cycles: int | None,
    ) -> None:
        deadline = time.monotonic() + duration if duration is not None else None
        completed_cycles = 0
        while cycles is None or completed_cycles < cycles:
            wait_time = on_sec
            if deadline is not None:
                wait_time = min(wait_time, max(0.0, deadline - time.monotonic()))
            if wait_time > 0:
                await asyncio.sleep(wait_time)
            async with self._operation_lock:
                if operation_id != self._operation_id:
                    return
                self.hal.off()
                self._mark_lit_off()
            completed_cycles += 1

            if (cycles is not None and completed_cycles >= cycles) or (
                deadline is not None and time.monotonic() >= deadline
            ):
                break

            wait_time = off_sec
            if deadline is not None:
                wait_time = min(wait_time, max(0.0, deadline - time.monotonic()))
            if wait_time > 0:
                await asyncio.sleep(wait_time)
            if deadline is not None and time.monotonic() >= deadline:
                break
            async with self._operation_lock:
                if operation_id != self._operation_id:
                    return
                self.hal.on()
                self._mark_lit_on()

        await self._finish_pattern(operation_id)

    async def _finish_pattern(self, operation_id: int) -> None:
        async with self._operation_lock:
            if operation_id != self._operation_id:
                return
            self._pattern_task = None
            await self._turn_off_locked()

    async def _cancel_pattern_locked(self) -> None:
        self._operation_id += 1
        pattern_task = self._pattern_task
        self._pattern_task = None
        if pattern_task is not None and pattern_task is not asyncio.current_task():
            pattern_task.cancel()
            try:
                await pattern_task
            except asyncio.CancelledError:
                pass

    def _read_rgb(
        self, payload: dict[str, Any], allow_missing: bool = False
    ) -> tuple[float, float, float]:
        keys = ("red", "green", "blue")
        provided = [key in payload for key in keys]
        if not any(provided):
            if allow_missing:
                return self.rgb
            raise ValueError("set-rgb needs red, green and blue values")
        if not all(provided):
            raise ValueError("red, green and blue must be provided together")
        try:
            red, green, blue = (float(payload[key]) for key in keys)
        except (TypeError, ValueError) as e:
            raise ValueError(f"RGB channels must be numbers: {e!r}") from e
        values = (red, green, blue)
        if any(
            isinstance(payload[key], bool) or not math.isfinite(value) or not 0 <= value <= 1
            for key, value in zip(keys, values, strict=True)
        ):
            raise ValueError("RGB channels must be finite values between 0 and 1")
        return red, green, blue

    @staticmethod
    def _positive_number(payload: dict[str, Any], key: str, default: float | None) -> float | None:
        value = payload.get(key, default)
        if value is None:
            return None
        try:
            result = float(value)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{key} must be a number: {e!r}") from e
        if isinstance(value, bool) or not math.isfinite(result) or result <= 0:
            raise ValueError(f"{key} must be > 0")
        return result

    async def _start_led_locked(self, rgb: tuple[float, float, float], mode: str) -> None:
        self.hal.set_rgb(*rgb)
        self.hal.on()
        self._mark_lit_on()
        self.mode = mode
        await self.publish_status_light()

    async def handle_off(self, payload: dict[str, Any]) -> None:
        async with self._operation_lock:
            await self._cancel_pattern_locked()
            await self._turn_off_locked()

    async def _turn_off_locked(self) -> None:
        self.hal.off()
        self._mark_lit_off()
        self.mode = "off"
        await self.publish_status_light()
        await self.save_operating_time()

    async def handle_save(self, payload: dict[str, Any]) -> None:
        self.hal.save()

    async def publish_status_light(self) -> None:
        value = self.hal.get_value()
        await self.publish_legacy_status(
            {
                "status": "Off" if self.hal.is_off() else "On",
                "value": value,
                "rgb": list(self.hal.get_rgb()),
                "mode": self.mode,
            }
        )

    async def save_operating_time(self) -> None:
        if not self._operating_session:
            return

        self._mark_lit_off()
        await self.publish(
            "led-operating-time",
            {"action": "increment", "seconds": int(round(self._lit_seconds))},
        )
        self._lit_seconds = 0.0
        self._operating_session = False

    def _mark_lit_on(self) -> None:
        if self._lit_since is None:
            self._lit_since = time.monotonic()
            self._operating_session = True

    def _mark_lit_off(self) -> None:
        if self._lit_since is not None:
            self._lit_seconds += time.monotonic() - self._lit_since
            self._lit_since = None


async def make_hal() -> LightHAL:
    if hal_mode() is HalMode.MOCK:
        return MockLight()
    return RealLight()


def main():
    LightService(asyncio.run(make_hal())).run()


if __name__ == "__main__":
    main()
