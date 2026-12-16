# bubbler

Upstream API and development notes: [`controller/bubbler/README.md`](../../controller/bubbler/README.md).

The bubbler runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](../../controller/bubbler/hal.py). The real HAL drives the DRV8231A with 50 Hz software PWM through two GPIO direction inputs.

| Direction | Topic | Payload |
|---|---|---|
| in | `actuator/bubbler` | `{"action": "on", "value"?: 0..1, "direction"?: "FORWARD" \| "BACKWARD"}`, `off`, `save`, `status` |
| out | `status/bubbler` (retained) | `{"status": "On" \| "Off", "value": 0..1, "direction": ...}` |
| out | `health/bubbler` (retained, Last Will) | `online` / `offline` |

**HAL** (`BubblerHAL`): `get_value()`, `set_value(value, direction)`, `off()`, `is_off()`, `close()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockBubbler` | `HAL=mock` | keeps speed in memory |
| `RealBubbler` | `HAL=real` | DRV8231A using 50 Hz software PWM and GPIO lines |

Configure `ROCK5_GPIOCHIP`, `BUBBLER_IN1_GPIO_LINE`, and `BUBBLER_IN2_GPIO_LINE` from the target system. The default working setup is `/dev/gpiochip3`, line 15 for IN1, and line 16 for IN2. Both inputs are set low at shutdown.
