# controller.oxygen

Dissolved oxygen + temperature. **Skeleton**: the mock HAL produces fake data, the real HAL is a stub.

- Hardware: PyroScience TOFTC2 (optical O2 + temperature)
- Interface: TBD: PyroScience modules usually talk a UART/USB-serial ASCII protocol (e.g. /dev/ttyUSB*); confirm with the TOFTC2 manual

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/oxygen` | `{"action": "start" \| "stop" \| "calibrate" \| "get-configuration" \| "set-configuration" \| "status", ...}`, with MQTT v5 reply |
| out | `status/oxygen` (retained) | `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}` |
| out | `data/oxygen` | `{"t", "values", "unit", "seq"}` |
| out | `health/oxygen` (retained, Last Will) | `online` / `offline` |

Schemas: [`contract/schemas/sensor.oxygen.json`](../../contract/schemas/sensor.oxygen.json),
[`status.oxygen.json`](../../contract/schemas/status.oxygen.json),
[`data.oxygen.json`](../../contract/schemas/data.oxygen.json).

`values`:

| key | unit |
|---|---|
| `o2` | %air_sat |
| `temperature` | degC |

`set-configuration` accepts `sample_interval` (s) plus device keys passed to the HAL.

## HAL

[`hal.py`](../../controller/oxygen/hal.py): `OxygenHAL(SensorHAL)` with `open()`, `close()`, `read() -> dict`,
`calibrate(params)`, `get_configuration()`, `set_configuration(config)`.

- `MockOxygen`: drifting values + noise, used with `HAL=mock` (default).
- `RealOxygen`: stub, every call raises `NotImplementedError` (service publishes `status: error`).

## TODO

- [ ] open the serial port and configure the TOFTC2 (baud rate, channel)
- [ ] read: trigger a measurement and parse O2 + temperature
- [ ] calibrate: 0% / 100% air saturation calibration procedure
- [ ] decide the O2 unit to publish (%air_sat, hPa, umol/L) and update units + schema

## Run

```sh
# from src/controller, broker on localhost
MQTT_HOST=localhost HAL=mock AUTOSTART=1 uv run --no-default-groups python -m oxygen.main
# or the whole stack: `just mock` at the repo root
```

Tests: `uv run --no-default-groups --group dev pytest oxygen` (from `src/controller`).
