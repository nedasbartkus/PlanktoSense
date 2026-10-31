# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Container healthcheck: exit 0 if the retained ``health/<name>`` is ``online``.

Usage: ``python -m planktosense_common.healthcheck <name> [timeout_s]``
"""

import asyncio
import os
import sys

import aiomqtt


async def check(name: str, timeout: float) -> bool:
    host = os.environ.get("MQTT_HOST") or os.environ.get("MQTT_HOSTNAME") or "mosquitto"
    port = int(os.environ.get("MQTT_PORT", "1883"))
    async with aiomqtt.Client(host, port, protocol=aiomqtt.ProtocolVersion.V5) as client:
        await client.subscribe(f"health/{name}")
        async with asyncio.timeout(timeout):
            async for message in client.messages:
                return bytes(message.payload) == b"online"  # type: ignore[arg-type]
    return False


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    timeout = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0
    try:
        healthy = asyncio.run(check(sys.argv[1], timeout))
    except (TimeoutError, aiomqtt.MqttError) as e:
        print(f"unhealthy: {e!r}", file=sys.stderr)
        sys.exit(1)
    sys.exit(0 if healthy else 1)


if __name__ == "__main__":
    main()
