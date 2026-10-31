# controller.salinity

Salinity / conductivity. **Skeleton**: the mock HAL produces fake data, the real HAL is a stub.

- Hardware: inductive conductivity sensor (model TBD)
- Interface: TBD

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/salinity` | `{"action": "start" \| "stop" \| "calibrate" \| "get-configuration" \| "set-configuration" \| "status", ...}`, with MQTT v5 reply |
| out | `status/salinity` (retained) | `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}` |
| out | `data/salinity` | `{"t", "values", "unit", "seq"}` |
| out | `health/salinity` (retained, Last Will) | `online` / `offline` |

Schemas: [`contract/schemas/sensor.salinity.json`](../../contract/schemas/sensor.salinity.json),
[`status.salinity.json`](../../contract/schemas/status.salinity.json),
[`data.salinity.json`](../../contract/schemas/data.salinity.json).

`values`:

| key | unit |
|---|---|
| `salinity` | PSU |
| `conductivity` | mS/cm |
| `temperature` | degC |

`set-configuration` accepts `sample_interval` (s) plus device keys passed to the HAL.

## HAL

[`hal.py`](../../controller/salinity/hal.py): `SalinityHAL(SensorHAL)` with `open()`, `close()`, `read() -> dict`,
`calibrate(params)`, `get_configuration()`, `set_configuration(config)`.

- `MockSalinity`: drifting values + noise, used with `HAL=mock` (default).
- `RealSalinity`: stub, every call raises `NotImplementedError` (service publishes `status: error`).

## TODO

- [ ] choose the sensor and its interface (analog via ADC, RS-485/Modbus, serial)
- [ ] read: conductivity + temperature; derive salinity (PSS-78) or read it from the sensor
- [ ] calibrate: standard seawater / KCl calibration

## Run

```sh
# from src/controller, broker on localhost
MQTT_HOST=localhost HAL=mock AUTOSTART=1 uv run --no-default-groups python -m salinity.main
# or the whole stack: `just mock` at the repo root
```

Tests: `uv run --no-default-groups --group dev pytest salinity` (from `src/controller`).
