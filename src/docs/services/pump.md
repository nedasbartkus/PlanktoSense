# pump

Upstream API and development notes: [`controller/pump/README.md`](../../controller/pump/README.md).

The pump runs on `planktosense_common.Service` ([`main.py`](../../controller/pump/main.py)), and its hardware sits behind [`hal.py`](../../controller/pump/hal.py). Topics and payloads are the same as upstream: `lib/scope.js` and the imager's stop-flow `_PumpClient` depend on them.

| Direction | Topic | Payload |
|---|---|---|
| in | `actuator/pump` | `{"action": "move" \| "stop" \| "set-configuration" \| "get-configuration" \| "status", ...}` (see the [upstream README](../../controller/pump/README.md)) |
| out | `status/pump` (retained) | `{"status": "Started", "duration": s}`, `{"status": "Done"}`, `{"status": "Interrupted"}` |
| out | `health/pump` (retained, Last Will) | `online` / `offline` |
| reply | MQTT v5 ResponseTopic | `{"result": ...}` / `{"error": {"message"}}` |

Changes from upstream:
- Invalid commands get an error reply instead of being silently ignored.
- `stop` still publishes `Interrupted` followed by `Done`, as upstream does.

**HAL** (`PumpHAL`): `configure(steps_per_ml, max_speed)`, `move(direction, volume_ml, flowrate_ml_min) -> duration_s`, `at_goal()`, `release()`, `stop()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockPump` | `HAL=mock` | simulates the move duration |
| `RealPump` | `HAL=real` | timed VACTUAL moves through the addressed TMC2209 UART driver |
| `Tmc5160Pump` | not selectable | the upstream TMC5160/SPI driver and its step math, moved here unchanged as reference |

Calibration (`pump_steps_per_ml`, `pump_max_speed`) is read from `hardware.json`. The path is `PLANKTOSCOPE_HARDWARE_CONFIG`; compose uses `/data/config/hardware.json` and seeds it from `src/default-configs/v3.0.hardware.json`.

`RealPump` requires `PUMP_TMC2209_ADDRESS` (`1` or `2`) and uses `/dev/ttyS2` at 115200 baud by default. It configures MRES=4, IRUN=5, and IHOLD=2 to match the manual TMC2209 test. `pump_steps_per_ml` is full steps per millilitre; the driver applies 16 microsteps per full step when converting flowrate to VACTUAL. Moves stop after the estimated duration `volume / flowrate`; this is open-loop and does not measure actual travel. Pump and focus UART transactions are serialized through `/data/.tmc2209-uart.lock`.

Verify the module's current limit, enable state, and microstep setup for the attached motor before use. The DFR0523 is a distinct continuous-rotation servo pump and lives in [`sample_pump`](./sample_pump.md), not behind the volume-calibrated main-pump API. Recalibrate `pump_steps_per_ml` on the actual pump head before using real mode.

Tests: `cd src/controller && uv run --no-default-groups --group dev pytest pump`
