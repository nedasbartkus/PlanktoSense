# light

Upstream API and development notes: [`controller/light/README.md`](../../controller/light/README.md).

The light runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](../../controller/light/hal.py).

| Direction | Topic | Payload |
|---|---|---|
| in | `light` (**upstream, no prefix**: kept for `lib/scope.js` and the backend) | `on`, `off`, `save`, `status`, or `{"action":"set-rgb","red":0..1,"green":0..1,"blue":0..1}` |
| in | `actuator/light` (new alias that follows the `actuator/<name>` convention) | same |
| out | `status/light` (retained) | `{"status": "On" \| "Off", "value": 0..1, "rgb":[red,green,blue]}` |
| out | `led-operating-time` | `{"action": "increment", "seconds": n}`, sent on every off; the backend sums it |
| out | `health/light` (retained, Last Will) | `online` / `offline` |

`{"action": "status"}` now replies with the current status. Upstream ignored it, so `getLightStatus()` in `lib/scope.js` received `{}`.

Note: the upstream README says `status/light` contains `"action": "On"`. The code actually publishes `"status": "On"`, and the contract documents what the code does.

Scalar `on` keeps backward compatibility by setting all channels to the same intensity. `set-rgb` controls the three channels independently. Strobing is intentionally not exposed; Linux/Python timing is not synchronized to the camera.

**HAL** (`LightHAL`): `on()`, `off()`, `set_value(v)`, `set_rgb(r,g,b)`, `get_value()`, `get_rgb()`, `is_off()`, `close()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockLight` | `HAL=mock` | keeps the state in memory |
| `RealLight` | `HAL=real` | CAT4109 red/green/blue channels on configured Linux PWM outputs |

Set `LIGHT_PWM_FREQUENCY_HZ` and each `LED_{RED,GREEN,BLUE}_PWM_CHIP` / `_CHANNEL` from the target Rock 5B's enabled PWM overlays. The schematic's generic header labels do not provide PWM channel numbers.
