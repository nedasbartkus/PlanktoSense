# controller.optical

Optical absorbance (3 photodiodes + 620 nm LEDs). **Skeleton**: the mock HAL produces fake data, the real HAL is a stub.

- Hardware: 3 photodiodes with 620 nm LEDs (ADC and LED driver TBD)
- Interface: TBD (ADC on I2C/SPI, LED via GPIO/PWM)

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/optical` | `{"action": "start" \| "stop" \| "calibrate" \| "get-configuration" \| "set-configuration" \| "status", ...}`, with MQTT v5 reply |
| out | `status/optical` (retained) | `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}` |
| out | `data/optical` | `{"t", "values", "unit", "seq"}` |
| out | `health/optical` (retained, Last Will) | `online` / `offline` |

Schemas: [`contract/schemas/sensor.optical.json`](../../contract/schemas/sensor.optical.json),
[`status.optical.json`](../../contract/schemas/status.optical.json),
[`data.optical.json`](../../contract/schemas/data.optical.json).

`values`:

| key | unit |
|---|---|
| `pd1` | V |
| `pd2` | V |
| `pd3` | V |
| `led_on` | bool |

`set-configuration` accepts `sample_interval` (s) plus device keys passed to the HAL.

Mock configuration keys (set with `set-configuration`): `led_on`, `led_current_ma`.

## HAL

[`hal.py`](../../controller/optical/hal.py): `OpticalHAL(SensorHAL)` with `open()`, `close()`, `read() -> dict`,
`calibrate(params)`, `get_configuration()`, `set_configuration(config)`.

- `MockOptical`: drifting values + noise, used with `HAL=mock` (default).
- `RealOptical`: stub, every call raises `NotImplementedError` (service publishes `status: error`).

## TODO

- [ ] choose the ADC and LED driver; read the 3 photodiodes
- [ ] set_configuration: switch the 620 nm LEDs / set the current
- [ ] calibrate: dark and blank (reference) readings

## Run

```sh
# from src/controller, broker on localhost
MQTT_HOST=localhost HAL=mock AUTOSTART=1 uv run --no-default-groups python -m optical.main
# or the whole stack: `just mock` at the repo root
```

Tests: `uv run --no-default-groups --group dev pytest optical` (from `src/controller`).
