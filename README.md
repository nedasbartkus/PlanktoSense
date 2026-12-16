# PlanktoSense

PlanktoSense is the 5th-semester *Expert in Teams* project at SDU, part of the Interreg
**RECOVER** project. It extends the open-source [PlanktoScope](https://github.com/fairscope/PlanktoScope)
(FairScope, GPL-3.0) from a plankton imager into a multi-sensor water-monitoring instrument.

How it differs from upstream PlanktoScope:

| | PlanktoScope (upstream) | PlanktoSense |
|---|---|---|
| Computer | Raspberry Pi 4/5 | **Radxa Rock 5B** (RK3588, ARM64, Radxa Debian) |
| Deployment | systemd units, `just setup` | **Docker Compose**, one container per service |
| Sensors | camera only | camera, plus **O₂/temperature, pH, salinity, pressure, optical absorbance, spectrometer** |
| Processing | segmenter | segmenter, plus **classifier on the RK3588 NPU** (placeholder) |
| Storage | files | files, plus a **SQLite** database (single writer) on NVMe |
| Motors | TMC5160 (SPI) | **TMC2209 (UART)** |
| MQTT | conventions in the code | the same conventions, extended and written down in [`contract/`](./src/contract) |

## Topics

Full contract: [`contract/asyncapi.yaml`](./src/contract/asyncapi.yaml) and the conventions in [`contract/README.md`](./src/contract/README.md).

| Topic | Purpose | QoS | Retain |
|---|---|---|---|
| `actuator/<name>` | commands to things that move or emit, `{"action": ...}`, with MQTT v5 request/response | 1 | no |
| `sensor/<name>` | commands to measuring devices: start, stop, calibrate, get/set-configuration | 1 | no |
| `status/<name>` | current state; new services use `idle\|starting\|running\|stopping\|error` + `detail` | 1 | yes |
| `data/<name>` | measurements `{"t", "values", "unit", "seq"}` | 0 | no |
| `health/<name>` | `online` / `offline` (MQTT Last Will) | 1 | yes |

| Service | Commands in | Out |
|---|---|---|
| pump | `actuator/pump` (upstream) | `status/pump`, `health/pump` |
| focus | `actuator/focus` (upstream) | `status/focus`, `health/focus` |
| light | `light` (upstream), `actuator/light` | `status/light`, `led-operating-time`, `health/light` |
| bubbler | `actuator/bubbler` (upstream) | `status/bubbler`, `health/bubbler` |
| imager | `imager/image`, `imager/image/update_config` (upstream) | `status/imager`, `actuator/pump`, `health/imager` |
| segmenter | `segmenter/segment` (upstream) | `status/segmenter`, `status/segmenter/object_id`, `status/segmenter/metric` |
| oxygen, ph, salinity, pressure, optical, classifier | `sensor/<name>` | `status/<name>`, `data/<name>`, `health/<name>` |
| spectrometer | `sensor/spectrometer` | `status/…`, `data/spectrometer/chunk`, `data/spectrometer/preview`, `health/…` |
| recorder | `sensor/recorder`, plus it subscribes to `data/#` and `status/#` | `status/recorder`, `health/recorder` |
| metrics | `sensor/metrics`, plus it subscribes to `data/#` and `status/#` and `health/#` | `status/metrics`, `health/metrics`, Prometheus exposed on internal port 8000 |
| backend / frontend (upstream Node, not containerised yet) | `factory/*`, `config/wifis*`, `software-updater*`, `led-operating-time` | — |

## Running it

Everything that runs on the board lives in [`src/`](./src). **Run all `just` and `docker compose` commands below from `src/`.**

### On a laptop (mock hardware)

Requirements: Docker with the compose plugin, and [`just`](https://github.com/casey/just) (optional).

```sh
just mock                 # = docker compose up --build   (Ctrl-C to stop)
# in another terminal: watch the mock data
just sub 'data/#'         # = docker compose exec mosquitto mosquitto_sub -v -t 'data/#'
docker compose ps         # every service should be "healthy"
```

- Every service starts with `HAL=mock`. Most sensors start acquiring right away (`AUTOSTART=1`); the spectrometer is on demand. Send `{"action":"measure"}` to `sensor/spectrometer` for one spectrum, or send `{"action":"start"}` to enable periodic measurements.
- Data goes to `src/data`; set `PLANKTOSENSE_DATA` to change that. The containers run as root, so the files in `src/data` are owned by root.
- The broker is on `localhost:1883` (MQTT) and `localhost:9001` (WebSockets).

Try a command with a reply (MQTT v5 request/response):

```sh
docker compose exec mosquitto mosquitto_rr -V 5 -t actuator/pump -e reply/me -m '{"action":"get-configuration"}'
# {"result": {"pump_steps_per_ml": 3220}}
docker compose exec mosquitto mosquitto_pub -t imager/image -m '{"action":"image","sleep":0.2,"volume":0.005,"nb_frame":3,"pump_direction":"FORWARD"}'
# stop-flow in mock mode: imager -> pump -> JPEGs in src/data/img/...
```

Stop with `just down`. Follow logs with `just logs [service]`. Run tests with `just test`; they need only `uv`, no broker and no hardware.

### On the Rock 5B (real hardware)

1. Run `./provisioning/setup.sh`.
   - It switches iptables to legacy *before* installing Docker, then installs Docker from Docker's apt repo with the compose and buildx plugins.
   - **Log out and back in afterwards** so the docker group membership applies.
2. Point the data at the NVMe: `echo PLANKTOSENSE_DATA=/mnt/nvme/planktosense >> src/.env`.
3. Configure the Rock-specific mappings in `src/.env` before using `compose.hardware.yaml`:
   - The controller defaults match the tested wiring: the pump controller uses U1/J8 (TMC2209 address 1) and the focus motor uses U2/J9 (address 2). Override `PUMP_TMC2209_ADDRESS` or `FOCUS_TMC2209_ADDRESS` only if verified wiring differs.
   - UART is `/dev/ttyS2` at 115200 baud on header pins 8/10. Disable the Rock 5B serial console on UART2 and verify the single-wire TX/RX resistor connection before enabling the motors.
   - Verify each TMC2209 module's motor-current limit, enable state, and microstep configuration against the connected motor before issuing motion commands.
   - The CAT4109 RGB PWM inputs use software PWM on the tested GPIO mapping: red `/dev/gpiochip1` line 31 (J3 pin 29), green `/dev/gpiochip1` line 15 (J3 pin 31), and blue `/dev/gpiochip3` line 7 (J3 pin 33). The bubbler uses `/dev/gpiochip3` line 15 for IN1 (GPIO3_B7) and line 16 for IN2 (GPIO3_C0); verify mappings with `gpioinfo`.
   - The environmental pump uses `/dev/gpiochip3` line 17 (GPIO 113 / header pin 11). Override `ENV_PUMP_GPIOCHIP` or `ENV_PUMP_GPIO_LINE` if `gpioinfo` shows a different mapping.
   - Override the LED mapping with `LED_GPIOCHIP_1`, `LED_GPIOCHIP_3`, and `LED_{RED,GREEN,BLUE}_GPIO_LINE` in `src/.env`. The LED software PWM defaults to 100 Hz; the bubbler uses 50 Hz software PWM.
4. Run `just up`, which is `docker compose -f compose.yaml -f compose.hardware.yaml up -d --build`.

The motor controllers use the existing independent MQTT services; the TMC2209 UART is shared using a lock file under `/data`. TMC2209 moves are open-loop and time-based. In particular, focus has no STEP/DIR feedback or home/limit switches in the schematic, so timed travel is not a substitute for homing or mechanical safety stops. Python shutdown sends stop commands, but cannot guarantee a stop after a power loss or forced kill; use appropriate hardware safeguards.

Verify that CAT4109 VDD and PWM logic thresholds are compatible: if VDD is 5 V, 3.3 V Rock GPIO may not meet the stated input high threshold without level shifting. Verify the bubbler motor supply is within the H34475 4–7 V range and the DRV8231A is rated for the pump current. No camera strobe is implemented: use the existing stop-flow capture sequence and let flow settle before capture. The real GPIO/PWM HALs fail clearly at startup if their required board mappings are missing. The upstream Raspberry Pi camera implementation remains unsupported on the Rock 5B and is not included in the Rock hardware dependency group.

Cross-build arm64 images on a laptop with `just build-arm64` (needs docker buildx).

### Device frontend, Node-RED and the reverse proxy

`just mock` / `just up` also builds and starts:

- the SolidJS frontend at <http://localhost:3000> (`FRONTEND_PORT` overrides the host port). It is a static Vite build served by nginx, with an SPA fallback for client-side routes. The browser connects to the MQTT WebSocket broker on port 9001.

- an nginx reverse proxy at <http://localhost/> (`PROXY_PORT` overrides host port 80). The upstream frontend hardcodes API calls to port 80, so the proxy routes `/api/`, `/stream.mjpg` and `/save-frame` to the backend on the host (:4000), `/ps/node-red-v2/` and `/admin/ps/node-red-v2/` to Node-RED on the host (:1880), and everything else to the frontend. The frontend remains directly reachable on port 3000.

Node-RED is not containerised, because its setup/factory/network/timezone/reboot nodes use host systemd, D-Bus, I²C and Pi-specific scripts, which a container cannot provide by default. Start it on the host with `cd src/node-red && just setup-host && just dev-host` (editor at <http://localhost:1880/admin/ps/node-red-v2>). `just dev-host` points the upstream nodes at this checkout's `src/data` and `src/default-configs` via `PLANKTOSCOPE_DATA_PATH`, `PLANKTOSCOPE_CONFIG_DIR`, `PLANKTOSCOPE_DEFAULT_CONFIGS_DIR` and `PLANKTOSCOPE_STORAGE_PATH`, so the Segmentation tab sees acquisitions made by `just mock`. Open the dashboard through the proxy at <http://localhost/ps/node-red-v2/dashboard/>; opening it directly on `:1880` makes the preview iframe's `src="/preview/node-red"` resolve against Node-RED, which has no such route. `just setup-host` installs the pinned `lib/` and `node-red/` dependencies and seeds the global context. [`flows.json`](./src/node-red/flows.json) is the upstream PlanktoScope dashboard flow (from the `fairscope/dashboard` submodule in https://github.com/fairscope/PlanktoScope), includes the Segmentation tab and `segmenter/segment` queue. Its setup/segmentation pages are at `/ps/node-red-v2/dashboard/setup` and `/ps/node-red-v2/dashboard/segmentation`. Some flow nodes still contain Raspberry Pi paths (`/home/pi/data`, `/home/pi/PlanktoScope`); those need Rock 5B adaptation. Missing machine-name/storage paths fall back to the hostname and OS temp filesystem so the dashboard preview works. On the Rock 5B, use `just setup` / `just dev`.

The backend stays on the host (proxy routes `/api/` to `localhost:4000`). Its defaults still match the upstream Raspberry Pi layout, but data/config/upload paths and ports are overridable with `PLANKTOSCOPE_*` variables. With `PLANKTOSCOPE_MOCK=1`, `just -f src/backend/justfile dev-mock` starts a hardware-free backend that serves capture/reset/upload without D-Bus, I²C or a Pi camera; see [`src/backend/README.md`](./src/backend/README.md). On the Rock 5B, leave `PLANKTOSCOPE_MOCK` unset for the real HALs. Live sensor data and Grafana do not need the backend because they flow directly through MQTT.

The camera preview at `/preview` and `/preview/node-red` (also embedded in the upstream Node-RED dashboard) is the full PlanktoCam viewer page. Its MJPEG stream, zoom/pan, camera metrics, auto-EV, snapshots, MP4 recording and TMC2209 motor controls all go through the backend endpoints (`/stream.mjpg`, `/save-frame` and `/api/cam/*`, `/api/record/*`, `/api/motor/*`), which proxy or emulate the standalone `server.py` test script. In mock mode the stream and controls are simulated, so the whole viewer works without a Pi camera or motor; real hardware uses the `PLANKTOCAM_*` variables documented in the backend README.

### Monitoring with Grafana

`just mock` / `just up` also starts Prometheus and Grafana:

- Grafana: <http://localhost:3001> (default `admin` / `admin`. Set `GRAFANA_ADMIN_USER` and `GRAFANA_ADMIN_PASSWORD` in `src/.env` to change). Host port 3000 is reserved for the frontend. The "Live sensors" dashboard is already provisioned and embedded on the frontend dashboard page. Grafana is configured for anonymous viewers and iframe embedding, and the frontend build gets its port from `GRAFANA_PORT`.
- Prometheus: <http://localhost:9090>. `just monitoring` prints both URLs.

The `metrics` container bridges MQTT to Prometheus. Every numeric scalar in a `data/<name>` envelope becomes a `planktosense_value` gauge labelled `service`, `metric` and `unit`. String fields (currently the classifier's `label`) become extra labels. Retained health and status drive `planktosense_service_up` and `planktosense_service_error`. Spectrometer previews are reduced to `planktosense_spectrum_peak_wavelength`, `planktosense_spectrum_peak_counts` and `planktosense_spectrum_total_counts` plus generic array summaries; raw images, raw spectra and classifier's string label are intentionally not metrics.

The bridge only subscribes to MQTT topics, so the same setup uses mock data on a laptop and real sensors on the Rock 5B. On the Rock, `AUTOSTART=0`; request a spectrometer measurement with `{"action":"measure"}` on `sensor/spectrometer`, or send `{"action":"start"}` to enable periodic measurements. Stub real HALs publish `status/<name>: {"status": "error"}` until their drivers exist. Measurement samples expire after `METRICS_TTL` seconds (default 300) so stopped sensors do not leave a frozen value. Prometheus keeps history for `PROMETHEUS_RETENTION` (30d). Ports and credentials are overridable through `src/.env`.

## Adding a new sensor service

Example: a `turbidity` sensor.

1. **Create the service folder** `src/controller/turbidity/`. The easiest start is a copy of `oxygen/`: `cp -r src/controller/oxygen src/controller/turbidity`.
2. **`hal.py`:** define the interface and both implementations.
   ```python
   from planktosense_common import SensorHAL

   class TurbidityHAL(SensorHAL):
       """read() returns {"turbidity": NTU}."""

   class MockTurbidity(TurbidityHAL):
       def read(self):
           return {"turbidity": 1.3}

   class RealTurbidity(TurbidityHAL):
       def open(self):
           import serial  # lazy import: mock mode must not need driver libraries
           ...

       def read(self):
           raise NotImplementedError("RealTurbidity.read")  # TODO(turbidity): driver
   ```
   Optional overrides: `calibrate(params)`, `get_configuration()`, `set_configuration(config)`, `close()`.
3. **`main.py`:** declare the service. Topics come from `name`.
   ```python
   from planktosense_common import SensorService, select_hal
   from .hal import MockTurbidity, RealTurbidity

   class TurbidityService(SensorService):
       name = "turbidity"            # sensor/turbidity, status/turbidity, data/turbidity, health/turbidity
       units = {"turbidity": "NTU"}
       default_sample_interval = 1.0

   def main():
       TurbidityService(select_hal(MockTurbidity, RealTurbidity)).run()

   if __name__ == "__main__":
       main()
   ```
   - To add an action, write `async def handle_<action>(self, payload)`. A dash in the action becomes an underscore: `zero-offset` → `handle_zero_offset`.
   - Its return value becomes the reply's `result`. A `ValueError` it raises becomes `{"error": ...}`.
4. **Contract:**
   - Add the `sensor/turbidity`, `status/turbidity`, `data/turbidity` and `health/turbidity` channels, messages (with examples) and operations to [`contract/asyncapi.yaml`](./src/contract/asyncapi.yaml). Copy the oxygen entries.
   - Add the schemas `src/contract/schemas/sensor.turbidity.json`, `status.turbidity.json` and `data.turbidity.json`. Copy the oxygen ones and change `values`.
5. **Tests:** adapt `tests/test_turbidity.py`, then run `just test`. The contract test fails if a topic in the code is missing from the contract.
6. **Compose:**
   - Add a service to [`compose.yaml`](./src/compose.yaml), copying `oxygen`: `command: ["python", "-m", "turbidity.main"]` plus the healthcheck line.
   - Add it to `src/compose.hardware.yaml`, with its `devices:`.
7. **Docs:** add `src/docs/services/turbidity.md` (purpose, topics, HAL, TODO, hardware notes), link it from [`docs/services/README.md`](./src/docs/services/README.md), and update the topic table above.

Actuators work the same way: subclass `Service` with `command_family = "actuator"` and implement `handle_<action>` methods. See [`pump/`](./src/controller/pump).

## Repository map

| Path | What |
|---|---|
| [`src/compose.yaml`](./src/compose.yaml), [`src/compose.hardware.yaml`](./src/compose.hardware.yaml) | the stack (mock default) and the Rock 5B override |
| [`src/justfile`](./src/justfile) | `just mock / up / down / logs / sub / monitoring / test / lint / build-arm64` |
| [`src/broker/`](./src/broker) | Mosquitto config, ACL example, and how to enable auth |
| [`src/contract/`](./src/contract) | the MQTT spec: AsyncAPI 3.0 and JSON Schemas |
| [`src/docs/`](./src/docs) | [`common.md`](./src/docs/common.md) (base library) and [`services/`](./src/docs/services) (one page per service) |
| [`src/monitoring/`](./src/monitoring) | Prometheus scrape config and Grafana provisioning (datasource, dashboard) |
| [`src/docker/`](./src/docker) | the shared Python service image, the segmenter image, the frontend Node image (plus an optional, unused Node-RED stage), and the nginx configs |
| [`provisioning/setup.sh`](./provisioning/setup.sh) | Rock 5B host setup (iptables-legacy, Docker CE) |
| [`src/common/`](./src/common) | `planktosense_common`: the `Service` / `SensorService` base, HAL selection, validation, healthcheck |
| [`src/controller/`](./src/controller) | one folder per service: `main.py`, `hal.py`, `tests/` |
| [`src/tests/contract/`](./src/tests/contract) | contract tests |
| [`src/segmenter/`](./src/segmenter) | upstream segmenter (unchanged, containerised) |
| `src/backend/`, `src/frontend/`, `src/node-red/`, `src/lib/` | upstream Node code (`lib/mqtt.js`, `lib/scope.js`); only the frontend is containerised, backend and Node-RED stay on the host |
| `src/os/`, the top of `src/justfile`, `src/**/*.service` | upstream Raspberry Pi / systemd setup, marked "TODO Adjust to Rock 5B" |
| `src/default-configs/` | upstream `hardware.json` / `config.json` defaults (seeds `/data/config/hardware.json`) |
| `hardware/`, `Spec.kicad_*` | PCB (KiCad) |

## Credits and license

PlanktoSense is built on the [PlanktoScope](https://www.planktoscope.org) software by FairScope and the PlanktoScope community. See Pollina et al. 2022, [*PlanktoScope: Affordable Modular Quantitative Imaging Platform for Citizen Oceanography*](https://doi.org/10.3389/fmars.2022.949428). The upstream code under `src/` keeps its copyright and license headers.

The software is released under **GPL-3.0-or-later**, as upstream is. See [`src/README.md`](./src/README.md#license-information) for the hardware (CERN-OHL-S-2.0) and documentation (CC-BY-SA 4.0) licenses inherited from upstream.
