# controller.light

## PlanktoSense

The light runs on `planktosense_common.Service`, with its hardware behind [`hal.py`](./hal.py).

| Direction | Topic | Payload |
|---|---|---|
| in | `light` (**upstream, no prefix**: kept for `lib/scope.js` and the backend) | `{"action": "on", "value"?: 0..1}`, `off`, `save`, `status` |
| in | `actuator/light` (new alias that follows the `actuator/<name>` convention) | same |
| out | `status/light` (retained) | `{"status": "On" \| "Off", "value": 0..1}` |
| out | `led-operating-time` | `{"action": "increment", "seconds": n}`, sent on every off; the backend sums it |
| out | `health/light` (retained, Last Will) | `online` / `offline` |

`{"action": "status"}` now replies with the current status. Upstream ignored it, so `getLightStatus()` in `lib/scope.js` received `{}`.

Note: the upstream API text below says `status/light` contains `"action": "On"`. The code actually publishes `"status": "On"`, and the contract documents what the code does.

**HAL** (`LightHAL`): `on()`, `off()`, `set_value(v)`, `get_value()`, `is_off()`, `save()`, `close()`.

| Class | Selected by | What it is |
|---|---|---|
| `MockLight` | `HAL=mock` | keeps the state in memory |
| `RealLight` | `HAL=real` | the upstream I²C drivers, picked by `hat_version` in `hardware.json`: LM36011 (HAT v1.2) or MCP4725 (HAT v3.3) |

TODO(light):
- [ ] Which LED driver does the PlanktoSense board use? Its I²C bus and address on the Rock 5B? `LM36011.py` still reads `/home/pi/PlanktoScope/hardware.json`.

---

*Upstream documentation follows. The API is still valid; the `just` / systemd instructions need Rock 5B adaptation.*

The PlanktoScope's hardware controller for the led.

## Usage

### Development

Install all dependencies including development tooling:

```sh
cd light
just
```

Start controller for development:

```sh
cd light
just dev
# make changes and restart
```

### API

### Turn the led on:

**topic** `light`

**payload:**
```json
{
  "action": "on",
  "value": 0.5,
}
```

`value` is a float >= `0` <= `1` that will adjust the led intensity. The default is `1`.

### Turn the led off:

**topic** `light`

**payload:**
```json
{
  "action": "off",
}
```

Turning the led off will trigger incrementing the operating time of the LED in EEPROM.

### status

**topic** `status/light`

**payload when on:**
```json
{
  "action": "On",
  "value": 0.5,
}
```

**payload when off:**
```json
{
  "action": "Off",
}
```

The status will be automatically published to new subscribers.

### status operating time

For now this is implemented in `../../backend/src/led-operating-time.js`.

**topic** `status/led-operating-time`

**payload when on:**
```json
{
  "seconds": 60,
}
```

`seconds` is an integer representing the number of seconds the LED was on.

The led-operating-time will be automatically published to new subscribers.

It is updated when the light turns off.

### reset operating time

For now this is implemented in `../../backend/src/led-operating-time.js`.

**topic** `led-operating-time`

**payload:**
```json
{
  "action": "reset",
}
```

This will reset the operating time of the LED to 0 seconds. Useful when changing the LED.
