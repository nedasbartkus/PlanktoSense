# controller.bubbler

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
  "direction": "FORWARD"
}
```

`value` is a float >= `0` <= `1` that will adjust the bubbler intensity. The default is `1`.
`direction` may be `FORWARD` or `BACKWARD` and defaults to `FORWARD`.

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
  "direction": "FORWARD",
}
```

**payload when off:**
```json
{
  "status": "Off",
}
```

The status will be automatically published to new subscribers.

The Rock 5B HAL uses a 25 kHz PWM output and two GPIO direction inputs for the DRV8231A. Their
kernel chip/line mappings must be configured from the target system; the schematic only gives
header pin numbers.
