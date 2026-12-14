# bubbler

Upstream API and development notes: [`controller/bubbler/README.md`](../../controller/bubbler/README.md).

The bubbler runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](../../controller/bubbler/hal.py). The real HAL drives the DRV8231A with a 25 kHz PWM signal and two direction inputs.

| Direction | Topic | Payload |
|---|---|---|
| in | `actuator/bubbler` | `{"action": "on", "value"?: 0..1, "direction"?: "FORWARD" \| "BACKWARD"}`, `off`, `save`, `status` |
| out | `status/bubbler` (retained) | `{"status": "On" \| "Off", "value": 0..1, "direction": ...}` |
| out | `health/bubbler` (retained, Last Will) | `online` / `offline` |

**HAL** (`BubblerHAL`): `get_value()`, `set_value(value, direction)`, `off()`, `is_off()`, `close()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockBubbler` | `HAL=mock` | keeps speed in memory |
| `RealBubbler` | `HAL=real` | DRV8231A using configured PWM channel and GPIO lines |

Configure `BUBBLER_PWM_CHIP`, `BUBBLER_PWM_CHANNEL`, `ROCK5_GPIOCHIP`, and the two GPIO line numbers from the target system. PWM is set to zero at shutdown.
