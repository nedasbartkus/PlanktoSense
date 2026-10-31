# controller.ph

pH. **Skeleton**: the mock HAL produces fake data, the real HAL is a stub.

- Hardware: PyroScience pH flow-through cell
- Interface: TBD: PyroScience reader module, likely the same serial protocol as oxygen

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/ph` | `{"action": "start" \| "stop" \| "calibrate" \| "get-configuration" \| "set-configuration" \| "status", ...}`, with MQTT v5 reply |
| out | `status/ph` (retained) | `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}` |
| out | `data/ph` | `{"t", "values", "unit", "seq"}` |
| out | `health/ph` (retained, Last Will) | `online` / `offline` |

Schemas: [`contract/schemas/sensor.ph.json`](../../contract/schemas/sensor.ph.json),
[`status.ph.json`](../../contract/schemas/status.ph.json),
[`data.ph.json`](../../contract/schemas/data.ph.json).

`values`:

| key | unit |
|---|---|
| `ph` | pH |
| `temperature` | degC |

`set-configuration` accepts `sample_interval` (s) plus device keys passed to the HAL.

## HAL

[`hal.py`](../../controller/ph/hal.py): `PhHAL(SensorHAL)` with `open()`, `close()`, `read() -> dict`,
`calibrate(params)`, `get_configuration()`, `set_configuration(config)`.

- `MockPh`: drifting values + noise, used with `HAL=mock` (default).
- `RealPh`: stub, every call raises `NotImplementedError` (service publishes `status: error`).

## TODO

- [ ] open the reader (shared module with oxygen? then coordinate serial access)
- [ ] read: pH + temperature compensation
- [ ] calibrate: buffer calibration procedure

## Run

```sh
# from src/controller, broker on localhost
MQTT_HOST=localhost HAL=mock AUTOSTART=1 uv run --no-default-groups python -m ph.main
# or the whole stack: `just mock` at the repo root
```

Tests: `uv run --no-default-groups --group dev pytest ph` (from `src/controller`).
