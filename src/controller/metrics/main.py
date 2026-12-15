"""Subscribes to data/#, status/# and health/# and
exposes the latest values on ``GET /metrics`` (internal port 8000).

It only reads the JSON envelopes that every sensor
publishes, so it works identically with mock and real hardware. Prometheus then
scrapes it, Grafana queries Prometheus.
"""

import asyncio
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from loguru import logger
from planktosense_common import Service, ServiceState
from planktosense_common.service import env_flag

from .registry import MetricRegistry

METRICS_PORT = int(os.environ.get("METRICS_PORT", "8000"))
METRICS_TTL = float(os.environ.get("METRICS_TTL", "300"))


def make_handler(registry: MetricRegistry) -> type[BaseHTTPRequestHandler]:
    """Build a request handler bound to a registry (no global state)."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path.split("?", 1)[0] != "/metrics":
                self.send_error(404)
                return
            body = registry.render(time.time()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            logger.debug(f"metrics HTTP {self.address_string()} - {format % args}")

    return Handler


class MetricsService(Service):
    name = "metrics"
    command_family = "sensor"
    subscriptions = ("data/#", "status/#", "health/#")

    def __init__(self, registry: MetricRegistry | None = None) -> None:
        super().__init__(None)
        self.registry = registry or MetricRegistry(
            ttl=METRICS_TTL, string_labels=env_flag("METRICS_STRING_LABELS", True)
        )
        self.port = METRICS_PORT
        self.server: ThreadingHTTPServer | None = None

    async def on_startup(self) -> None:
        self.server = ThreadingHTTPServer(("0.0.0.0", self.port), make_handler(self.registry))
        self.server.daemon_threads = True
        self.spawn(asyncio.to_thread(self.server.serve_forever))
        logger.info(f"metrics exposition on http://0.0.0.0:{self.port}/metrics")

    async def on_shutdown(self) -> None:
        if self.server is not None:
            await asyncio.to_thread(self.server.shutdown)
            await asyncio.to_thread(self.server.server_close)
            self.server = None

    async def on_connected(self) -> None:
        await self.publish_status(ServiceState.RUNNING)

    async def handle_message(self, topic: str, payload: Any) -> None:
        self.registry.observe(topic, payload, time.time())

    async def handle_get_configuration(self, payload: dict[str, Any]) -> Any:
        return {"port": self.port, **self.registry.describe()}


def main() -> None:
    MetricsService().run()


if __name__ == "__main__":
    main()
