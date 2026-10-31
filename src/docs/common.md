# planktosense-common

Shared Python package for every PlanktoSense service. It holds the MQTT plumbing, so a service
file only declares its topics, its HAL and its `handle_<action>()` methods.

| Module | What it gives you |
|---|---|
| `service.py` | `Service` and `SensorService` base classes (aiomqtt, MQTT v5) |
| `hal.py` | `HAL=mock\|real` selection (`select_hal`), `SensorHAL` interface |
| `contract.py` | validates payloads against [`contract/schemas`](../contract/schemas) |
| `healthcheck.py` | `python -m planktosense_common.healthcheck <name>`, used by compose |
| `testing.py` | `FakeClient`, so you can test a service without a broker |

## What `Service` does for you

- **Connection.** The broker host comes from `MQTT_HOST`. The default is `mosquitto`; the upstream `MQTT_HOSTNAME` also works. The port comes from `MQTT_PORT` (default 1883).
- **Reconnect.** After a broken connection it reconnects with backoff (1 s up to 30 s).
- **Health.**
  - `health/<name>` gets `online` on connect (retained, QoS 1).
  - The same topic is the MQTT Last Will with `offline`, so a crash or power loss is visible.
  - It publishes `offline` on graceful shutdown.
- **Commands.**
  - The service subscribes to `<command_family>/<name>` (QoS 1), plus any `extra_command_topics`.
  - Each payload `{"action": "set-configuration", ...}` is first validated against the contract schema.
  - It then calls `handle_set_configuration(payload)`: dashes become underscores.
  - Every message runs in its own task, like upstream, so `stop` can interrupt a running `move`.
- **Replies.** If the request has an MQTT v5 ResponseTopic, the service replies `{"result": <return value>}` or `{"error": {"message": ...}}`. It echoes CorrelationData and uses QoS 1.
  - This is the same shape as `lib/mqtt.js` `procedure()`, and `request()` unwraps it.
  - An exception in a handler becomes an error reply: `ValueError`, `KeyError`, `TypeError`, `CommandError`, or `NotImplementedError` from a real HAL stub.
- **`{"action": "status"}`** works on every service by default. It returns the last status it published.
- **Publishing helpers:**
  - `publish_status(state, detail=None)`: `status/<name>` with `{"status": "idle|starting|running|stopping|error", "detail"?}`, retained.
  - `publish_legacy_status(dict)`: an upstream-shaped status such as `{"status": "Done"}`, retained.
  - `publish_data(values, unit, subtopic="")`: `data/<name>[/subtopic]` with `{"t": ISO UTC, "values", "unit", "seq"}`, QoS 0.
  - `publish(topic, payload, qos=, retain=)`: anything else.
- **Outgoing validation.** With `VALIDATE_OUTGOING=1` (on in compose), every outgoing JSON payload is checked against the contract. A violation is logged as an error.
- **Shutdown.** On SIGTERM/SIGINT the service:
  1. calls `on_shutdown()` (e.g. stop motors),
  2. publishes `offline`,
  3. cancels background tasks,
  4. calls `hal.close()`.
- **Hooks:** `on_startup()`, `on_connected()` (after every reconnect), `on_shutdown()`, and `handle_message(topic, payload)` for non-command `subscriptions` (see the recorder).
- **Background work.** `spawn(coro)` starts a task that survives reconnects.

`SensorService` adds a generic acquisition loop. It uses `command_family = "sensor"` and handles these actions:

| Action | What it does |
|---|---|
| `start` | begins calling `hal.read()` every `SAMPLE_INTERVAL` s and publishing `data/<name>` |
| `stop` | stops the loop |
| `calibrate` | calls `hal.calibrate(params)` |
| `get-configuration` | calls `hal.get_configuration()` |
| `set-configuration` | sets `sample_interval`; every other key goes to `hal.set_configuration()` |

- `AUTOSTART=1` starts acquisition after the first connection. Compose sets it for mock data.
- If `hal.read()` raises `NotImplementedError` (a real HAL stub), the service publishes `status: error` with a detail message and stops acquiring.
- Override `acquire_once()` if a device doesn't fit `read()`. The spectrometer does this.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `MQTT_HOST` / `MQTT_HOSTNAME` | `mosquitto` | broker host |
| `MQTT_PORT` | `1883` | broker port |
| `HAL` | `mock` | `mock` or `real` |
| `AUTOSTART` | off | `SensorService` starts acquiring on boot |
| `SAMPLE_INTERVAL` | per service | seconds between samples |
| `VALIDATE_OUTGOING` | off | log contract violations for outgoing payloads |
| `PLANKTOSENSE_CONTRACT_DIR` | auto | where `contract/` is (it searches up from the package and the working directory) |

## Example

```python
from planktosense_common import SensorHAL, SensorService, select_hal

class MockThing(SensorHAL):
    def read(self):
        return {"level": 1.0}

class RealThing(SensorHAL):
    def read(self):
        raise NotImplementedError("RealThing.read")  # TODO(thing): driver

class ThingService(SensorService):
    name = "thing"            # sensor/thing, status/thing, data/thing, health/thing
    units = {"level": "V"}

if __name__ == "__main__":
    ThingService(select_hal(MockThing, RealThing)).run()
```

The [root README](../../README.md#adding-a-new-sensor-service) walks through the whole procedure, including the contract and compose.

## Tests

```sh
uv run --project common pytest common/tests tests/contract
# end-to-end against a real broker (e.g. `docker compose up -d mosquitto`):
MQTT_TEST_HOST=localhost uv run --project common pytest common/tests
```

License: GPL-3.0-or-later, like upstream PlanktoScope.
