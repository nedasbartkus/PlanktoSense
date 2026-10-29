# controller.bubbler

## PlanktoSense

The bubbler runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](./hal.py). Topics, payloads and the DAC calibration are unchanged.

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

---

*Upstream documentation follows. The API is still valid; the `just` / systemd instructions need Rock 5B adaptation.*

The PlanktoScope's hardware controller for the bubbler.

## Usage

### Development

Install all dependencies including development tooling:

```sh
cd bubbler
just
```

Start controller for development:

```sh
cd bubbler
just dev
# make changes and restart
```

### API

### Start the bubbler:

**topic** `actuator/bubbler`

**payload:**
```json
{
  "action": "on",
  "value": 0.5,
}
```

`value` is a float >= `0` <= `1` that will adjust the bubbler intensity. The default is `1`.

### Stop the bubbler:

**topic** `actuator/bubbler`

**payload:**
```json
{
  "action": "off",
}
```

### status

**topic** `status/bubbler`

**payload when on:**
```json
{
  "status": "On",
  "value": 0.5,
}
```

**payload when off:**
```json
{
  "status": "Off",
}
```

The status will be automatically published to new subscribers.
