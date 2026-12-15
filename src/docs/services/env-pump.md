# Environmental peristaltic pump

The DFR0523 environmental pump is controlled by `env_pump.main` on the Rock 5B GPIO 113
(header pin 11). The controller generates 50 Hz pulses using the pulse widths verified by
[`manual_tests/env_pump.py`](../../controller/env-pump/manual_tests/env_pump.py).

## MQTT API

Topic: `actuator/env-pump`

Run continuously until stopped:

```json
{"action": "run", "direction": "cw", "speed": 1.0}
```

Run for a fixed number of seconds:

```json
{"action": "run", "direction": "ccw", "speed": 0.5, "duration": 2.0}
```

`direction` is `cw` or `ccw`; `speed` is between 0 and 1 (default 1). The pulse width follows
the manual-test calibration: CW maps from 1400 to 500 µs and CCW from 1600 to 2500 µs. A speed
of zero sends the neutral 1500 µs stop pulse. `duration`, when supplied, must be positive.

Stop the pump with `{"action": "stop"}`. Status is published on `status/env-pump`; active
operations publish `Started`, timed operations finish with `Done`, and explicit stops publish
`Interrupted`.

The mock HAL is selected by default. On Rock hardware, use `HAL=real`; hardware Compose exposes
`/dev/gpiochip3` and configures line 17 by default (the character-device equivalent of GPIO 113 /
header pin 11). Override `ENV_PUMP_GPIOCHIP` or `ENV_PUMP_GPIO_LINE` if the board mapping differs.
The GPIO character device is used because container sysfs mounts are read-only.
