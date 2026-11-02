# focus

Upstream API and development notes: [`controller/focus/README.md`](../../controller/focus/README.md).

The focus stage runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](../../controller/focus/hal.py). Topics and payloads are the same as upstream.

| Direction | Topic | Payload |
|---|---|---|
| in | `actuator/focus` | `{"action": "move", "direction": "UP" \| "DOWN", "distance": mm, "speed"?: mm/s}`, `{"action": "stop"}` |
| out | `status/focus` (retained) | `Started` (with `duration`), `Done`, `Interrupted` |
| out | `health/focus` (retained, Last Will) | `online` / `offline` |

**HAL** (`FocusHAL`): `configure(steps_per_mm, max_speed)`, `move(direction, distance_mm, speed_mm_s) -> duration_s`, `at_goal()`, `release()`, `stop()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockFocus` | `HAL=mock` | simulates the move duration |
| `RealFocus` | `HAL=real` | stub for a TMC2209 over UART |
| `Tmc5160Focus` | not selectable | the upstream SPI driver, moved here unchanged as reference |

Limits are kept from upstream: distance ≤ 45 mm, and speed is clamped to `focus_max_speed`.

TODO(focus):
- [ ] TMC2209 UART driver. Can it share the UART with the pump through TMC2209 address pins?
- [ ] Confirm the PlanktoSense optics still use a motorised focus stage.
