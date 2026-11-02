# light

Upstream API and development notes: [`controller/light/README.md`](../../controller/light/README.md).

The light runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](../../controller/light/hal.py).

| Direction | Topic | Payload |
|---|---|---|
| in | `light` (**upstream, no prefix**: kept for `lib/scope.js` and the backend) | `{"action": "on", "value"?: 0..1}`, `off`, `save`, `status` |
| in | `actuator/light` (new alias that follows the `actuator/<name>` convention) | same |
| out | `status/light` (retained) | `{"status": "On" \| "Off", "value": 0..1}` |
| out | `led-operating-time` | `{"action": "increment", "seconds": n}`, sent on every off; the backend sums it |
| out | `health/light` (retained, Last Will) | `online` / `offline` |

`{"action": "status"}` now replies with the current status. Upstream ignored it, so `getLightStatus()` in `lib/scope.js` received `{}`.

Note: the upstream README says `status/light` contains `"action": "On"`. The code actually publishes `"status": "On"`, and the contract documents what the code does.

**HAL** (`LightHAL`): `on()`, `off()`, `set_value(v)`, `get_value()`, `is_off()`, `save()`, `close()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockLight` | `HAL=mock` | keeps the state in memory |
| `RealLight` | `HAL=real` | the upstream I²C drivers, picked by `hat_version` in `hardware.json`: LM36011 (HAT v1.2) or MCP4725 (HAT v3.3) |

TODO(light):
- [ ] Which LED driver does the PlanktoSense board use? Its I²C bus and address on the Rock 5B? `LM36011.py` still reads `/home/pi/PlanktoScope/hardware.json`.
