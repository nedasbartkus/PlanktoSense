# esp32-bridge

UART <-> MQTT bridge for the ESP32-S3 controller board (LED waveforms, 4 analog inputs, two pressure ICs, salinity). Code: [`controller/esp32_bridge/`](../../controller/esp32_bridge). It is standalone, not a `planktosense_common.Service`: plain `lab/esp32s3/*` topics and plain-text commands, using aiomqtt + pyserial. Nothing is stored; the recorder doesn't subscribe to it yet.

## Serial protocol (115200 8N1, `\n`-terminated)

- **ESP32 -> Rock:** one JSON object per line: `{"led_ch","mode","hz","ain":[4],"p_ic2":{ok,psi,pa,c},"p_ic3":{...},"sal":{ok,ec,temp,sal,tds}}`.
- **Rock -> ESP32:** `STOP`, `POLL`, `LED_V <ch 0..2> <volts>`, `WAVE <ch 0..2> <off|blink|square|sine> <freqHz> <minV> <maxV>`.

## Topics (prefix `ESP32_TOPIC_PREFIX`, default `lab/esp32s3`)

| Topic | Direction | Payload |
|---|---|---|
| `<prefix>/telemetry` | out | the telemetry object + `ts` (receive time, UTC). NaN/inf (any spelling) become `null`. |
| `<prefix>/cmd` | in | plain text, one command per line, case-insensitive (`led_v 1 0.8`). |
| `<prefix>/cmd_result` | out | `{"ts","cmd","sent","ok","error"}`. Invalid commands are rejected here and never reach the UART. |
| `<prefix>/log` | out | `{"ts","line","error"}` for every line that isn't valid telemetry (boot banner, replies, garbage). |
| `<prefix>/status` | out, retained | `{"online","serial":"open/closed","port","ts"}`; the Last Will sets `online: false`. |

The bridge reopens the serial port (1 s to 30 s backoff) and reconnects to the broker on its own. While the broker is down it keeps the newest `ESP32_BUFFER` (200) messages. The port is opened exclusively (`flock`), so a second reader fails loudly instead of splitting the lines with the bridge.

## Running on the Rock

```sh
cd src
ls -l /dev/serial/by-id/                       # find the ESP32
echo 'ESP32_SERIAL_DEVICE=/dev/serial/by-id/usb-...' >> .env
just up                                        # adds compose.esp32.yaml if the device exists
docker compose -f compose.yaml -f compose.hardware.yaml -f compose.esp32.yaml logs -f esp32-bridge
```

The bridge lives in its own file, `compose.esp32.yaml`, because Docker refuses to create a container whose device doesn't exist: with the board unplugged it would stop the whole stack. `just up` adds the file only when `ESP32_SERIAL_DEVICE` (default `/dev/ttyACM0`) exists and prints which; `ESP32=0` skips it. Plug the board in and run `just up` again to start it. The device has to exist when the container is created. If the ESP32 is unplugged and gets a different device number when it comes back, restart the container.

## Looking at the data

```sh
docker compose exec esp32-bridge python -m esp32_bridge.view          # live panel
docker compose exec esp32-bridge python -m esp32_bridge.view --log    # one line per message
uv run python -m esp32_bridge.view --host rock-5b.local               # from a laptop (src/controller)
python -m esp32_bridge.view --serial /dev/ttyACM0                     # direct, bridge stopped
docker compose exec mosquitto mosquitto_sub -t 'lab/esp32s3/#' -v     # raw
docker compose exec mosquitto mosquitto_pub -t lab/esp32s3/cmd -m 'WAVE 0 sine 1 0 2.5'
```

## Configuration

`ESP32_SERIAL_PORT` (/dev/ttyACM0; compose sets /dev/esp32), `ESP32_BAUDRATE` (115200), `MQTT_HOST`, `MQTT_PORT`, `ESP32_TOPIC_PREFIX`, the per-topic overrides `ESP32_TELEMETRY_TOPIC`, `ESP32_CMD_TOPIC`, `ESP32_CMD_RESULT_TOPIC`, `ESP32_LOG_TOPIC`, `ESP32_STATUS_TOPIC`, and `ESP32_BUFFER`. Compose-level: `ESP32_SERIAL_DEVICE` (host device).
