# Services

PlanktoSense runs each process in its own container: one shared image, `docker/python.Dockerfile`, with `python -m <service>.main` (see [`compose.yaml`](../../compose.yaml)).
- Services subclass `planktosense_common.Service` or `SensorService` (see [`docs/common.md`](../common.md)).
- Hardware access sits behind each service's `hal.py`, picked with `HAL=mock|real`.
- The MQTT contract lives in [`contract/`](../../contract).

| Service | Topics | Status |
|---|---|---|
| [pump](./pump.md) | `actuator/pump` | upstream API, on the base class; TMC2209 HAL is TODO |
| [focus](./focus.md) | `actuator/focus` | upstream API, on the base class; TMC2209 HAL is TODO |
| [light](./light.md) | `light`, `actuator/light` | upstream API, on the base class |
| [bubbler](./bubbler.md) | `actuator/bubbler` | upstream API, on the base class; TODO: still needed? |
| [imager](./imager.md) | `imager/#` | upstream code (paho), camera HAL boundary; Rock camera is TODO |
| [oxygen](./oxygen.md) | `sensor/oxygen` | new skeleton (PyroScience TOFTC2) |
| [ph](./ph.md) | `sensor/ph` | new skeleton (PyroScience pH) |
| [salinity](./salinity.md) | `sensor/salinity` | new skeleton |
| [pressure](./pressure.md) | `sensor/pressure` | new skeleton (2 sensors) |
| [optical](./optical.md) | `sensor/optical` | new skeleton (3 photodiodes, 620 nm LEDs) |
| [spectrometer](./spectrometer.md) | `sensor/spectrometer`, `data/spectrometer/*` | S11639-01 via Red Pitaya (TCP, [protocol](./spectrometer-protocol.md)); full pipeline + chlorophyll on simulator / fake server; real Red Pitaya program is TODO |
| [classifier](./classifier.md) | `sensor/classifier` | placeholder (RKNN on the NPU) |
| [recorder](./recorder.md) | `sensor/recorder`, `data/#`, `status/#` | stub (SQLite single writer) |

- **display:** the e-paper display isn't used in PlanktoSense. It was removed in commit 19654a4 and isn't part of the stack. `lib/scope.js` still publishes to the `display` topic, with no subscriber.
- **[`sensors/main.py`](../../controller/sensors/main.py):** an empty placeholder from earlier planning. Each sensor is now its own service (above). TODO: delete it once the team agrees.
- **[`motor/`](../../controller/motor):** the upstream TMC5160/SPI driver. The `Tmc5160*` classes in `pump/hal.py` and `focus/hal.py` still use it as reference.
- `mqtt.py` is the upstream threaded paho client, still used by the imager. `helpers.py` holds the hardware.json helpers and the legacy `mqtt_reply`.

Hardware-only Python libraries are in the `hardware` dependency group of `pyproject.toml`, so mock mode installs without them:

```sh
uv run --no-default-groups --group dev pytest       # all service tests, mock HAL
```

## Notes on upstream directories

- [`segmenter/`](../../segmenter): see [segmenter.md](./segmenter.md).
- [`controller/motor/`](../../controller/motor) is upstream code for the **TMC5160 over SPI**. PlanktoSense uses **TMC2209 over UART**, so it isn't used; it stays as reference for `Tmc5160Pump` and `Tmc5160Focus`. TODO: remove it once the TMC2209 driver works.
- [`os/`](../../os) is upstream, Raspberry Pi OS specific. It doesn't contain upstream's `setup.sh` or the Mosquitto config. On the Rock 5B use [`provisioning/setup.sh`](../../../provisioning/setup.sh); the broker config is in [`broker/`](../../broker).
- `src/README.md` and the READMEs inside `src/` are the upstream ones. Their Raspberry Pi and systemd instructions need Rock 5B adaptation.
