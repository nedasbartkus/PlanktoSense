# controller.pump

## PlanktoSense

The pump runs on `planktosense_common.Service` ([`main.py`](./main.py)), and its hardware sits behind [`hal.py`](./hal.py). Topics and payloads are the same as upstream: `lib/scope.js` and the imager's stop-flow `_PumpClient` depend on them.

| Direction | Topic | Payload |
|---|---|---|
| in | `actuator/pump` | `{"action": "move" \| "stop" \| "set-configuration" \| "get-configuration" \| "status", ...}` (see API below) |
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
| `RealPump` | `HAL=real` | stub for **2x TMC2209 over UART** (Rock 5B) |
| `Tmc5160Pump` | not selectable | the upstream TMC5160/SPI driver and its step math, moved here unchanged as reference |

Calibration (`pump_steps_per_ml`, `pump_max_speed`) is read from `hardware.json`. The path is `PLANKTOSCOPE_HARDWARE_CONFIG`; compose uses `/data/config/hardware.json` and seeds it from `src/default-configs/v3.0.hardware.json`.

TODO(pump):
- [ ] TMC2209 UART driver in `RealPump`: microstepping, UART address, the `INDEX`/`DIAG` pin instead of polling.
- [ ] The pump hardware isn't decided beyond the 2x TMC2209 steppers. A **DFRobot DFR0523 peristaltic pump** is on the order list. If we use it, it goes behind `PumpHAL` on the same `actuator/pump` topic, not in a second pump service.
- [ ] Re-check `pump_steps_per_ml` for the new pump head.

Tests: `cd src/controller && uv run --no-default-groups --group dev pytest pump`

---

*Upstream documentation follows. The API is still valid; the `just` / systemd instructions are upstream and need Rock 5B adaptation. Use Docker (root README) instead.*

The PlanktoScope's hardware controller for the pump.

## Usage

### Development

Install all dependencies including development tooling:

```sh
cd pump
just
```

Start controller for development:

```sh
cd pump
just dev
# make changes and restart
```

### API

### Start the pump:

**topic** `actuator/pump`

**payload:**
```json
{
  "action": "move",
  "direction": "FORWARD", // "FORWARD" or "BACKWARD"
  "volume": 0.5, // volume to pump in mL
  "flowrate": 0.5, // speed of pumping, in mL/min
}
```

### Stop the pump:

**topic** `actuator/pump`

**payload:**
```json
{
  "action": "stop",
}
```

### Set pump configuration

**topic** `actuator/pump`

**payload:**
```json
{
  "action": "set-configuration",
  "pump_steps_per_ml": 3408,
}
```

### Read pump configuration

**topic** `actuator/pump`

**payload:**
```json
{
  "action": "get-configuration",
}
```

**response**

```json
{
  "pump_steps_per_ml": 3408,
}
```

### status

**topic** `status/pump`

**payload when started:**
```json
{
  "status": "Started",
  "duration": 10, // duration in seconds
}
```

**payload when completed:**
```json
{
  "status": "Done",
}
```

**payload when stopped:**
```json
{
  "status": "Interrupted",
}
```

The status will be automatically published to new subscribers.
