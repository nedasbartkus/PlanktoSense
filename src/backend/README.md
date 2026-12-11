# backend

APIs and service for the PlanktoScope frontend.

### Development

Install all dependencies including development tooling:

```sh
cd backend
just setup-dev
```

Start service for development:

```sh
just dev
```

### Host / mock profile

The backend normally runs on the Pi host with `/home/pi/...` defaults. On Rock 5B or a dev machine, override the paths and let the reverse proxy keep targeting host port 4000:

```sh
cd src/backend
just dev-mock
```

`PLANKTOSCOPE_MOCK=1` skips the D-Bus, NetworkManager, EEPROM/I²C and RAUC startup work, and serves `/api/capture` (a tiny generated JPEG), `/api/reset`, `/api/update/upload` and static `/api/files/` without hardware. Unset it on Rock 5B to use the real HALs; note that the Pi-specific GPIO/EEPROM helper scripts (`dtoverlay`, `eepflash.sh`, `gpiochip0`) still need adapting if you use the setup/factory nodes.

Environment variables (all optional; defaults are the upstream Pi paths):

| Variable | Default | Purpose |
| --- | --- | --- |
| `PLANKTOSCOPE_DATA_PATH` | `/home/pi/data` (OS temp dir in mock) | data root for captures and `/api/files/` |
| `PLANKTOSCOPE_CONFIG_DIR` | `/home/pi/PlanktoScope` (OS temp dir in mock) | `hardware.json`, `config.json`, `calibration.json` |
| `PLANKTOSCOPE_DEFAULT_CONFIGS_DIR` | `/opt/PlanktoScope/default-configs` | seed configs for factory reset |
| `PLANKTOSCOPE_UPLOAD_TMP` | `/data/tmp` (OS temp dir in mock) | multer upload directory |
| `PLANKTOSCOPE_API_PORT` | `80` | port in returned capture URLs (reverse proxy) |
| `PLANKTOSCOPE_BACKEND_PORT` | `4000` | listen port (must match the proxy) |
| `MQTT_HOST` | `localhost` | broker host for `lib/mqtt.js` |

Run the code auto-formatter on the project:

```sh
just format
```

Run all checks (including code formatting and linting):

```sh
just test
```

## Notes

See https://github.com/raspberrypi/utils/blob/master/eeptools

```sh
eepmake eeprom_settings.txt planktoscope-hat.eep

# write
sudo gpioset -m signal gpiochip0 26=0 # disable write protect
sudo eepflash.sh --yes --write --type=24c32 --address=50 --file=planktoscope-hat.eep
ee

# read
sudo eepflash.sh --yes --read --type=24c32 --address=50 --file=dump.eep
eepdump dump.eep dump.txt
```
