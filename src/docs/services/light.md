# light

Upstream API and development notes: [`controller/light/README.md`](../../controller/light/README.md).

The light runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](../../controller/light/hal.py).

| Direction | Topic | Payload |
|---|---|---|
| in | `light` (**upstream, no prefix**: kept for `lib/scope.js` and the backend) | `on`, `off`, `save`, `status`, `set-rgb`, `flash`, or `strobe` |
| in | `actuator/light` (new alias that follows the `actuator/<name>` convention) | same |
| out | `status/light` (retained) | `{"status":"On"\|"Off","value":0..1,"rgb":[red,green,blue],"mode":"off"\|"constant"\|"flash"\|"strobe"}` |
| out | `led-operating-time` | `{"action": "increment", "seconds": n}`, sent on every off; the backend sums it |
| out | `health/light` (retained, Last Will) | `online` / `offline` |

`{"action": "status"}` now replies with the current status. Upstream ignored it, so `getLightStatus()` in `lib/scope.js` received `{}`.

Note: the upstream README says `status/light` contains `"action": "On"`. The code actually publishes `"status": "On"`, and the contract documents what the code does.

Scalar `on` keeps backward compatibility by setting all channels to the same intensity. `set-rgb` controls the three channels independently and leaves them on continuously.

`flash` emits one pulse, then turns the channels off. It accepts an optional `duration` in seconds (default `0.1`) and optional `red`, `green`, and `blue` values; when omitted it uses the last selected RGB value (white at startup). `strobe` repeats on/off pulses until `off` or another command is received. It accepts `on_sec`/`off_sec` (both default `0.1`) and optional `duration` or `cycles` to stop automatically; `duration` and `cycles` cannot be combined. Both actions may also set the RGB values. Any new light command cancels the active pattern. Pattern timing uses software timers and is not synchronized to camera exposure.

| Class | Selected by | What it is |
|---|---|---|
| `MockLight` | `HAL=mock` | keeps the state in memory |
| `RealLight` | `HAL=real` | CAT4109 red/green/blue inputs on software-PWM GPIO outputs |

The verified Rock 5B mapping is red: `/dev/gpiochip1` line 31 (J3 pin 29), green: `/dev/gpiochip1` line 15 (J3 pin 31), and blue: `/dev/gpiochip3` line 7 (J3 pin 33). The hardware Compose override exposes those GPIO chips. Override them with `LED_GPIOCHIP_1`, `LED_GPIOCHIP_3`, and `LED_{RED,GREEN,BLUE}_GPIO_LINE`; software PWM frequency defaults to 100 Hz and can be set with `LIGHT_SOFTWARE_PWM_HZ` (10–500 Hz).
