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
| `RealFocus` | `HAL=real` | timed VACTUAL moves through the addressed TMC2209 UART driver |
| `Tmc5160Focus` | not selectable | the upstream SPI driver, moved here unchanged as reference |

`focus_steps_per_mm` is full steps per millimetre. MRES=4 applies 16 microsteps per full step, so 40 full steps/mm gives 640 microsteps/mm. The driver uses IRUN=5 and IHOLD=2, matching the manual test. Requested distance is converted to VACTUAL using the calibrated steps/mm and the estimated duration `distance / speed`; this remains open-loop and does not measure actual travel.

Limits are kept from upstream: each requested distance is ≤ 45 mm, and speed is clamped to `focus_max_speed`. `FOCUS_TMC2209_ADDRESS` must identify the wired driver.

**Safety limitation:** the schematic has no STEP/DIR, home switch, or limit switch. Real focus therefore performs relative timed moves without knowing the stage's absolute position; mechanical homing and external travel stops are required, and software distance limits alone do not prevent a collision.
