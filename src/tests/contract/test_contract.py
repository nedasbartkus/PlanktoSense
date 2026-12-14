# SPDX-License-Identifier: GPL-3.0-or-later
"""Contract tests.

1. asyncapi.yaml parses and every message example validates against its schema.
2. Every schema file is referenced by asyncapi.yaml (no orphans) and vice versa.
3. Every MQTT topic used in the Python code exists as a channel.

Run from src/: uv run --project common pytest tests/contract
"""

import ast
import re
from pathlib import Path

import pytest
import yaml
from planktosense_common.contract import Contract, schema_filename

SRC = Path(__file__).resolve().parents[2]
CONTRACT_DIR = SRC / "contract"
ASYNCAPI = yaml.safe_load((CONTRACT_DIR / "asyncapi.yaml").read_text())
CONTRACT = Contract(CONTRACT_DIR)

PYTHON_ROOTS = [
    SRC / "common",
    SRC / "controller",
    SRC / "segmenter",
]
TOPIC_ROOTS = (
    "actuator",
    "sensor",
    "status",
    "data",
    "health",
    "imager",
    "segmenter",
    "light",
    "led-operating-time",
    "display",
)
TOPIC_LITERAL = re.compile(
    rf"^({'|'.join(map(re.escape, TOPIC_ROOTS))})(/[A-Za-z0-9_\-#+]+)+$"
)


def channel_addresses() -> set[str]:
    return {c["address"] for c in ASYNCAPI["channels"].values() if c.get("address")}


def message_cases():
    for name, message in ASYNCAPI["components"]["messages"].items():
        ref = message["payload"]["$ref"]
        for example in message.get("examples", []):
            yield pytest.param(ref, example["payload"], id=f"{name}:{example['name']}")


def test_asyncapi_version():
    assert ASYNCAPI["asyncapi"].startswith("3.")


@pytest.mark.parametrize(("ref", "payload"), list(message_cases()))
def test_examples_validate(ref, payload):
    file = ref.removeprefix("./schemas/")
    schema = CONTRACT.schemas[file]
    errors = [e.message for e in CONTRACT.validator(schema).iter_errors(payload)]
    assert not errors, errors


def test_schemas_are_referenced():
    referenced = {
        m["payload"]["$ref"].removeprefix("./schemas/")
        for m in ASYNCAPI["components"]["messages"].values()
    }
    for file in referenced:
        assert file in CONTRACT.schemas, f"asyncapi references missing schema {file}"
    orphans = set(CONTRACT.schemas) - referenced - {"_defs.json"}
    assert not orphans, f"schemas not used by any asyncapi message: {sorted(orphans)}"


def test_every_channel_has_a_schema():
    for address in channel_addresses():
        if "#" in address or "+" in address:
            continue
        assert CONTRACT.schema_for(address) is not None, (
            f"{address} -> {schema_filename(address)}"
        )


def test_message_payload_matches_channel_schema():
    """The schema chosen at runtime (by topic name) is the one documented."""
    messages = ASYNCAPI["components"]["messages"]
    for channel in ASYNCAPI["channels"].values():
        address = channel.get("address")
        if not address or "#" in address:
            continue
        for ref in channel["messages"].values():
            message = messages[ref["$ref"].rsplit("/", 1)[1]]
            assert (
                message["payload"]["$ref"] == f"./schemas/{schema_filename(address)}"
            ), address


def test_invalid_payloads_are_rejected():
    assert CONTRACT.errors("data/oxygen", {"values": {}})
    assert CONTRACT.errors("sensor/oxygen", {"action": "fly"})
    assert CONTRACT.errors("status/oxygen", {"status": "Running"})
    assert CONTRACT.errors(
        "actuator/pump", {"action": "move"}
    )  # missing direction/volume/flowrate
    assert CONTRACT.errors("data/spectrometer/chunk", {"path": "/tmp/x"})
    assert CONTRACT.errors("health/pump", "maybe")
    # spectrometer: unknown keys / actions, calibrate needs kind + path, flags are an enum
    assert CONTRACT.errors(
        "sensor/spectrometer", {"action": "measure", "integration": 5}
    )
    assert CONTRACT.errors("sensor/spectrometer", {"action": "calibrate"})
    assert not CONTRACT.errors(
        "sensor/spectrometer",
        {"action": "calibrate", "kind": "chlorophyll", "path": "/x.json"},
    )
    envelope = {
        "t": "2026-11-26T12:00:00.000Z",
        "unit": {"chlorophyll": "RFU"},
        "seq": 0,
    }
    chl = {
        "ok": True,
        "flags": ["UNCALIBRATED"],
        "method": "fluorescence",
        "measurement_id": "m",
        "relative_unit": "RFU",
        "calibration_version": "",
        "wavelength_cal_version": "v",
        "placeholder_coefficients": False,
    }
    assert not CONTRACT.errors(
        "data/spectrometer/chlorophyll", {**envelope, "values": chl}
    )
    bad_flag = {**chl, "flags": ["MAYBE_FINE"]}
    assert CONTRACT.errors(
        "data/spectrometer/chlorophyll", {**envelope, "values": bad_flag}
    )
    assert CONTRACT.errors(
        "data/spectrometer/chlorophyll",
        {**envelope, "unit": {"chlorophyll": "mg/m3"}, "values": chl},
    )
    assert CONTRACT.errors(
        "data/spectrometer/stats", {**envelope, "values": {"link": "up"}}
    )
    assert CONTRACT.errors(
        "data/spectrometer/spectrum", {**envelope, "values": {"phase": "x"}}
    )
    # string arrays (and empty arrays) are valid measurement values
    no_flags = {**chl, "flags": [], "notes": ["a", "b"]}
    assert not CONTRACT.errors(
        "data/spectrometer/chlorophyll", {**envelope, "values": no_flags}
    )


# ------------------------------------------------------------ topic coverage


def _class_topics(node: ast.ClassDef) -> set[str]:
    """Topics implied by a planktosense_common.Service subclass declaration."""
    attrs: dict[str, object] = {}
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target = stmt.targets[0]
        elif isinstance(stmt, ast.AnnAssign):
            target = stmt.target
        else:
            continue
        if isinstance(target, ast.Name) and stmt.value is not None:
            try:
                attrs[target.id] = ast.literal_eval(stmt.value)
            except ValueError:
                pass
    name = attrs.get("name")
    if not isinstance(name, str) or not name:
        return set()
    bases = {getattr(b, "id", getattr(b, "attr", "")) for b in node.bases}
    family = attrs.get(
        "command_family", "sensor" if "SensorService" in bases else "actuator"
    )
    topics = {f"{family}/{name}", f"status/{name}", f"health/{name}"}
    data_subtopics = attrs.get(
        "data_subtopics", ("",) if "SensorService" in bases else ()
    )
    for sub in data_subtopics:  # type: ignore[union-attr]
        topics.add(f"data/{name}/{sub}" if sub else f"data/{name}")
    topics.update(attrs.get("extra_command_topics", ()))  # type: ignore[arg-type]
    topics.update(attrs.get("subscriptions", ()))  # type: ignore[arg-type]
    return topics


def python_topics() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for root in PYTHON_ROOTS:
        for path in root.rglob("*.py"):
            if ".venv" in path.parts or "tests" in path.parts:
                continue
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                topics: set[str] = set()
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if TOPIC_LITERAL.match(node.value):
                        topics.add(node.value)
                elif isinstance(node, ast.ClassDef):
                    topics |= _class_topics(node)
                for topic in topics:
                    found.setdefault(topic, set()).add(str(path.relative_to(SRC)))
    return found


def _matches(pattern: str, topic: str) -> bool:
    """MQTT wildcard match of `topic` against `pattern`."""
    p, t = pattern.split("/"), topic.split("/")
    for i, part in enumerate(p):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(p) == len(t)


def test_python_topics_found():
    topics = python_topics()
    # sanity: the scanner sees both styles of code
    assert "actuator/pump" in topics
    assert "status/segmenter" in topics
    assert "data/oxygen" in topics


def test_every_python_topic_is_in_contract():
    addresses = channel_addresses()
    missing = {}
    for topic, files in python_topics().items():
        if "#" in topic or "+" in topic:
            ok = topic in addresses or any(_matches(topic, a) for a in addresses)
        else:
            ok = topic in addresses
        if not ok:
            missing[topic] = sorted(files)
    assert not missing, (
        f"topics used in code but missing from contract/asyncapi.yaml: {missing}"
    )
