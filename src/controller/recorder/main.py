# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Recorder service (stub): subscribes to data/# and status/#, single writer to SQLite.

sensor/recorder start/stop pauses/resumes recording; get-configuration returns counters.
"""

import asyncio
from typing import Any

from loguru import logger
from planktosense_common import Service, ServiceState

from .hal import RecorderStore, make_store


class RecorderService(Service):
    name = "recorder"
    command_family = "sensor"
    subscriptions = ("data/#", "status/#")

    hal: RecorderStore

    def __init__(self, store: RecorderStore) -> None:
        super().__init__(store)
        self.recording = True

    async def on_connected(self) -> None:
        await self.publish_status(ServiceState.RUNNING if self.recording else ServiceState.IDLE)

    async def handle_message(self, topic: str, payload: Any) -> None:
        if not self.recording or topic == self.status_topic:
            return
        family, _, rest = topic.partition("/")
        service = rest.split("/", 1)[0]
        # One writer, one call at a time: SQLite is used from a single worker thread.
        if topic == "data/spectrometer/chunk":
            await asyncio.to_thread(self.hal.add_spectrum_chunk, payload)
        elif family == "data" and isinstance(payload, dict):
            await asyncio.to_thread(self.hal.add_measurement, service, topic, payload)
        elif family == "status":
            await asyncio.to_thread(self.hal.add_status, service, topic, payload)
        else:
            logger.debug(f"recorder ignores {topic}")

    async def handle_start(self, payload: dict[str, Any]) -> Any:
        self.recording = True
        await self.publish_status(ServiceState.RUNNING)
        return self.last_status

    async def handle_stop(self, payload: dict[str, Any]) -> Any:
        self.recording = False
        await self.publish_status(ServiceState.IDLE)
        return self.last_status

    async def handle_get_configuration(self, payload: dict[str, Any]) -> Any:
        return {"recording": self.recording, **self.hal.describe()}


def main():
    RecorderService(make_store()).run()


if __name__ == "__main__":
    main()
