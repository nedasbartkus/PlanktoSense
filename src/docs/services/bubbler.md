# bubbler

Upstream API and development notes: [`controller/bubbler/README.md`](../../controller/bubbler/README.md).

The bubbler runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](../../controller/bubbler/hal.py). Topics, payloads and the DAC calibration are unchanged.

| Direction | Topic | Payload |
|---|---|---|
| in | `actuator/bubbler` | `{"action": "on", "value"?: 0..1}`, `off`, `save`, `status` |
| out | `status/bubbler` (retained) | `{"status": "On" \| "Off", "value": 0..1}` |
| out | `health/bubbler` (retained, Last Will) | `online` / `offline` |

**HAL** (`BubblerHAL`): `get_raw_value()`, `set_raw_value(dac)`, `off()`, `is_off()`, `save()`, `close()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockBubbler` | `HAL=mock` | keeps the raw value in memory |
| `RealBubbler` | `HAL=real` | the upstream MCP4725 DAC on I²C 0x60 (only on HAT v3.3) |

TODO(bubbler):
- [ ] **Confirm the bubbler is still needed in PlanktoSense.** It is kept as-is until then.
- [ ] If it stays, find the I²C bus on the Rock 5B.
