# controller.pressure

Pressure (2 sensors). **Skeleton**: the mock HAL produces fake data, the real HAL is a stub.

- Hardware: 2 pressure sensors in the fluidic path (model TBD)
- Interface: TBD (likely I2C or analog via ADC)

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/pressure` | `{"action": "start" \| "stop" \| "calibrate" \| "get-configuration" \| "set-configuration" \| "status", ...}`, with MQTT v5 reply |
| out | `status/pressure` (retained) | `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}` |
| out | `data/pressure` | `{"t", "values", "unit", "seq"}` |
| out | `health/pressure` (retained, Last Will) | `online` / `offline` |

Schemas: [`contract/schemas/sensor.pressure.json`](../../contract/schemas/sensor.pressure.json),
[`status.pressure.json`](../../contract/schemas/status.pressure.json),
[`data.pressure.json`](../../contract/schemas/data.pressure.json).

`values`:

| key | unit |
|---|---|
| `p1` | kPa |
| `p2` | kPa |

`set-configuration` accepts `sample_interval` (s) plus device keys passed to the HAL.

## HAL

[`hal.py`](../../controller/pressure/hal.py): `PressureHAL(SensorHAL)` with `open()`, `close()`, `read() -> dict`,
`calibrate(params)`, `get_configuration()`, `set_configuration(config)`.

- `MockPressure`: drifting values + noise, used with `HAL=mock` (default).
- `RealPressure`: stub, every call raises `NotImplementedError` (service publishes `status: error`).

## TODO

- [ ] choose the sensors, bus and addresses
- [ ] read: both sensors in one call so p1/p2 share a timestamp
- [ ] calibrate: zero offset

## Run

```sh
# from src/controller, broker on localhost
MQTT_HOST=localhost HAL=mock AUTOSTART=1 uv run --no-default-groups python -m pressure.main
# or the whole stack: `just mock` at the repo root
```

Tests: `uv run --no-default-groups --group dev pytest pressure` (from `src/controller`).
