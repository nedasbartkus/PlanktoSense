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

`PLANKTOSCOPE_MOCK=1` skips the D-Bus, NetworkManager, EEPROM/I²C and RAUC startup work, and serves `/api/capture` (a tiny generated JPEG), `/api/reset`, `/api/update/upload` and static `/api/files/` without hardware. It also enables the full PlanktoCam viewer API below in hardware-free mode: no camera network calls, no `ffmpeg`, and no serial/UART access. Unset it on Rock 5B to use the real HALs; note that the Pi-specific GPIO/EEPROM helper scripts (`dtoverlay`, `eepflash.sh`, `gpiochip0`) still need adapting if you use the setup/factory nodes.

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

### PlanktoCam viewer API

The backend also serves the endpoints used by `planktocam_viewer.html` (proxied to port 4000):

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/stream.mjpg` | `multipart/x-mixed-replace` MJPEG stream (mock mode emits SVG frames with "Mock PlanktoCam" and a timestamp) |
| GET | `/api/cam/status` | camera metrics (`zoom`, `sharpness`, `peak`, `clipped_pct`, `exposure_us`, `gain`, `ev`, `source`) |
| POST | `/api/cam/view` | JSON `{zoom?, fx?, fy?}` → updated status |
| POST | `/api/cam/auto-ev` | run the clipping/exposure EV loop → `{ok, ev, clipped_pct, steps_taken, status}` |
| GET | `/api/record/status` | `{recording, file, elapsed}` |
| POST | `/api/record/start` | start `ffmpeg` recording (mock: placeholder `.mp4`) → `{ok, recording, file}` |
| POST | `/api/record/stop` | finalize recording → `{ok, recording, file}` |
| POST | `/save-frame` | save a JPEG snapshot into the save directory → `{file}` |
| POST | `/api/motor/status` | JSON `{addr}` → TMC2209 status → `{ok, output}` |
| POST | `/api/motor/stop` | JSON `{addr}` → stop/disable motor → `{ok, output}` |
| POST | `/api/motor/nudge` | JSON `{addr, mm, direction, speed, duration, irun, ihold, lead_mm, steps_per_rev, mres, vactual_scale}` → `{ok, output}` |
| POST | `/api/motor/run` | same JSON fields as nudge → fwd/pause/rev cycle → `{ok, output}` |

Additional environment variables for the PlanktoCam API (all optional; real mode only needs hardware/network when unsetting `PLANKTOSCOPE_MOCK`):

| Variable | Default | Purpose |
| --- | --- | --- |
| `PLANKTOCAM_BASE_URL` | `http://10.55.0.2` | Pi camera HTTP base for `/status`, `/view`, `/ev` |
| `PLANKTOCAM_STREAM_URL` | `${PLANKTOCAM_BASE_URL}/stream.mjpg` | upstream MJPEG stream URL |
| `PLANKTOCAM_SAVE_DIR` | `~/planktocam_files` | directory for snapshots and recordings |
| `PLANKTOCAM_STEPPER_SCRIPT` | `~/planktocam_viewer/stepper.py` | TMC2209 stepper Python script |
| `PLANKTOCAM_SERIAL_PORT` | `/dev/ttyS2` | UART port passed to `stepper.py` |
| `PLANKTOCAM_PYTHON` | `python3` | interpreter used to run `stepper.py` |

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
