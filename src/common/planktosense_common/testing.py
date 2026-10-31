# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Test helpers: run services without a broker.

service = OxygenService(MockOxygen())
client = attach_fake_client(service)
reply = await service.dispatch("sensor/oxygen", {"action": "get-configuration"})
assert client.payloads("status/oxygen")
"""

import json
from dataclasses import dataclass, field
from typing import Any

from .service import Service


@dataclass
class Published:
    topic: str
    payload: Any
    qos: int
    retain: bool


@dataclass
class FakeClient:
    """Stands in for ``aiomqtt.Client``; records every publish."""

    messages: list[Published] = field(default_factory=list)

    async def publish(
        self, topic: str, payload: Any = None, qos: int = 0, retain: bool = False, **_: Any
    ) -> None:
        try:
            decoded = json.loads(payload)
        except (TypeError, ValueError):
            decoded = payload
        self.messages.append(Published(topic, decoded, qos, retain))

    def payloads(self, topic: str) -> list[Any]:
        return [m.payload for m in self.messages if m.topic == topic]


def attach_fake_client(service: Service) -> FakeClient:
    client = FakeClient()
    service.client = client  # type: ignore[assignment]
    return client


def contract_violations(service: Service, client: FakeClient) -> list[str]:
    """Validate every recorded publish against the contract."""
    problems = []
    for m in client.messages:
        for err in service.contract.errors(m.topic, m.payload):
            problems.append(f"{m.topic}: {err}")
    return problems
