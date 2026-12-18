# Services

PlanktoSense runs each process in its own container: one shared image, `docker/python.Dockerfile`, with `python -m <service>.main` (see [`compose.yaml`](../../compose.yaml)).
- Services subclass `planktosense_common.Service` or `SensorService` (see [`docs/common.md`](../common.md)).
- Hardware access sits behind each service's `hal.py`, picked with `HAL=mock|real`.
- The MQTT contract lives in [`contract/`](../../contract).

| Service | Topics | Status |
|---|---|---|
| [pump](./pump.md) | `actuator/pump` | upstream API; timed TMC2209 UART HAL |
| [focus](./focus.md) | `actuator/focus` | upstream API; timed TMC2209 UART HAL (open-loop) |
| [light](./light.md) | `light`, `actuator/light` | CAT4109 RGB, flash and software-timed strobe |
| [bubbler](./bubbler.md) | `actuator/bubbler` | upstream API; DRV8231A PWM and direction GPIO |
| [env-pump](./env-pump.md) | `actuator/env-pump` | DFR0523 50 Hz pulse control on GPIO 113 |
| [imager](./imager.md) | `imager/#` | upstream code (paho), camera HAL boundary; Rock camera is TODO |
| [oxygen](./oxygen.md) | `sensor/oxygen` | new skeleton (PyroScience TOFTC2) |
| [ph](./ph.md) | `sensor/ph` | new skeleton (PyroScience pH) |
| [salinity](./salinity.md) | `sensor/salinity` | new skeleton |
| [pressure](./pressure.md) | `sensor/pressure` | new skeleton (2 sensors) |
| [optical](./optical.md) | `sensor/optical` | new skeleton (3 photodiodes, 620 nm LEDs) |
| [spectrometer](./spectrometer.md) | `sensor/spectrometer`, `data/spectrometer/*` | S11639-01 via Red Pitaya (TCP, [protocol](./spectrometer-protocol.md)); full pipeline + chlorophyll on simulator / fake server; real Red Pitaya program is TODO |
| [classifier](./classifier.md) | `sensor/classifier` | placeholder (RKNN on the NPU) |
| [session](./session.md) | HTTP `/sessions/`, `sensor/session` | records camera frames + spectrometer CSV into one session; snapshots; zip download, delete, disk space |
| [recorder](./recorder.md) | `sensor/recorder`, `data/#`, `status/#` | stub (SQLite single writer) |
| [esp32-bridge](./esp32-bridge.md) | `lab/esp32s3/*` | ESP32-S3 UART <-> MQTT bridge (not a `Service`); `compose.esp32.yaml`, added by `just up` when the board is plugged in |

- **display:** the e-paper display isn't used in PlanktoSense. It was removed in commit 19654a4 and isn't part of the stack. `lib/scope.js` still publishes to the `display` topic, with no subscriber.
- **[`sensors/main.py`](../../controller/sensors/main.py):** an empty placeholder from earlier planning. Each sensor is now its own service (above). TODO: delete it once the team agrees.
- **[`motor/motor.py`](../../controller/motor/motor.py):** upstream TMC5160/SPI reference. [`motor/tmc2209.py`](../../controller/motor/tmc2209.py) implements the addressed UART transport for the Rock board.
- `mqtt.py` is the upstream threaded paho client, still used by the imager. `helpers.py` holds the hardware.json helpers and the legacy `mqtt_reply`.

Hardware-only Python libraries are in the `hardware` dependency group of `pyproject.toml`, so mock mode installs without them:

```sh
uv run --no-default-groups --group dev pytest       # all service tests, mock HAL
```

## Notes on upstream directories

- [`segmenter/`](../../segmenter): see [segmenter.md](./segmenter.md).
- [`controller/motor/motor.py`](../../controller/motor/motor.py) is the upstream **TMC5160 over SPI** reference used only by the retained `Tmc5160Pump`/`Tmc5160Focus` classes. Real Rock 5B motors use [`controller/motor/tmc2209.py`](../../controller/motor/tmc2209.py) over UART.
- [`os/`](../../os) is upstream, Raspberry Pi OS specific. It doesn't contain upstream's `setup.sh` or the Mosquitto config. On the Rock 5B use [`provisioning/setup.sh`](../../../provisioning/setup.sh); the broker config is in [`broker/`](../../broker).
- `src/README.md` and the READMEs inside `src/` are the upstream ones. Their Raspberry Pi and systemd instructions need Rock 5B adaptation.
