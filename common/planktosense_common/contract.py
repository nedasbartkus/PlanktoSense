# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright PlanktoSense contributors, based on the PlanktoScope project.
"""Validation of MQTT payloads against the JSON Schemas in ``contract/schemas``.

Schema files are named after the topic with ``/`` replaced by ``.``:
``actuator/pump`` -> ``actuator.pump.json``, ``data/spectrometer/chunk`` ->
``data.spectrometer.chunk.json``. Every ``health/<name>`` topic shares
``health.json``. Shared definitions live in ``_defs.json``.
"""

import json
import os
from functools import cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

SCHEMA_BASE_URI = "https://planktosense.local/schemas/"


def find_contract_dir() -> Path:
    """Locate the ``contract`` directory.

    ``PLANKTOSENSE_CONTRACT_DIR`` wins; otherwise walk up from this file and from
    the working directory (works in the repo checkout and in the Docker image,
    where the layout is mirrored under ``/app``).
    """
    if env := os.environ.get("PLANKTOSENSE_CONTRACT_DIR"):
        return Path(env)
    for start in (Path(__file__).resolve(), Path.cwd().resolve()):
        for parent in (start, *start.parents):
            candidate = parent / "contract"
            if (candidate / "schemas").is_dir():
                return candidate
    raise FileNotFoundError("contract/schemas not found; set PLANKTOSENSE_CONTRACT_DIR")


def schema_filename(topic: str) -> str:
    if topic.startswith("health/"):
        return "health.json"
    return topic.replace("/", ".") + ".json"


class Contract:
    def __init__(self, contract_dir: Path):
        self.dir = contract_dir
        self.schemas: dict[str, dict[str, Any]] = {}
        resources = []
        for path in sorted((contract_dir / "schemas").glob("*.json")):
            schema = json.loads(path.read_text())
            schema.setdefault("$id", SCHEMA_BASE_URI + path.name)
            self.schemas[path.name] = schema
            resources.append((schema["$id"], Resource.from_contents(schema)))
        self.registry: Registry = Registry().with_resources(resources)

    @classmethod
    @cache
    def load(cls) -> "Contract":
        return cls(find_contract_dir())

    def schema_for(self, topic: str) -> dict[str, Any] | None:
        return self.schemas.get(schema_filename(topic))

    def validator(self, schema: dict[str, Any]) -> Draft202012Validator:
        return Draft202012Validator(schema, registry=self.registry)

    def errors(self, topic: str, payload: Any) -> list[str]:
        """Return human-readable validation errors (empty list = valid).

        Topics without a schema are reported as an error too, so the contract
        stays complete.
        """
        schema = self.schema_for(topic)
        if schema is None:
            return [f"no schema for topic {topic!r} ({schema_filename(topic)})"]
        return [
            f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
            for e in self.validator(schema).iter_errors(payload)
        ]
