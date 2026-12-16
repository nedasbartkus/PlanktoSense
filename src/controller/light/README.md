# controller.light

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

To set the RGB channels separately:

**payload:**
```json
{
  "action": "set-rgb",
  "red": 1,
  "green": 0.5,
  "blue": 0
}
```

Each channel is between `0` and `1`. The scalar `on` action remains supported and applies the same
brightness to all channels.

### Flash and strobe

The `flash` action turns on the selected RGB color for one pulse, then turns it off. It accepts an
optional `duration` in seconds (default `0.1`) and optional `red`, `green`, and `blue` values. If
the color is omitted, the most recently selected color is used (white at startup).

The `strobe` action repeats on/off pulses until `off` or another light action is received. It
accepts `on_sec` and `off_sec` (both default `0.1`) and optional `duration` or `cycles` to stop
automatically. `duration` and `cycles` cannot be combined. Both actions may also set the RGB
values. Strobe timing uses software timers and is not synchronized to camera exposure.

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
