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

The Rock 5B HAL uses software PWM at 50 Hz on two GPIO direction inputs for the DRV8231A:
IN1=line 15 and IN2=line 16 on `/dev/gpiochip3` by default. The chip and line mappings may be
overridden with `ROCK5_GPIOCHIP`, `BUBBLER_IN1_GPIO_LINE`, and `BUBBLER_IN2_GPIO_LINE`.
