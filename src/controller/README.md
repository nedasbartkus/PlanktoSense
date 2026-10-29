# Controller

The PlanktoScope's hardware controller.

## Architecture

Each feature of the hardware is controlled by a separate process. Processes communicate between each other and with external clients using MQTT.

PlanktoSense runs each process in its own container: one shared image, `docker/python.Dockerfile`, with `python -m <service>.main` (see [`compose.yaml`](../../compose.yaml)).
- Services subclass `planktosense_common.Service` or `SensorService` (see [`common/`](../../common)).
- Hardware access sits behind each service's `hal.py`, picked with `HAL=mock|real`.
- The MQTT contract lives in [`contract/`](../../contract).

| Service | Topics | Status |
|---|---|---|
| [pump](./pump) | `actuator/pump` | upstream API, on the base class; TMC2209 HAL is TODO |
| [focus](./focus) | `actuator/focus` | upstream API, on the base class; TMC2209 HAL is TODO |
| [light](./light) | `light`, `actuator/light` | upstream API, on the base class |
| [bubbler](./bubbler) | `actuator/bubbler` | upstream API, on the base class; TODO: still needed? |
| [imager](./imager) | `imager/#` | upstream code (paho), camera HAL boundary; Rock camera is TODO |
| [oxygen](./oxygen) | `sensor/oxygen` | new skeleton (PyroScience TOFTC2) |
| [ph](./ph) | `sensor/ph` | new skeleton (PyroScience pH) |
| [salinity](./salinity) | `sensor/salinity` | new skeleton |
| [pressure](./pressure) | `sensor/pressure` | new skeleton (2 sensors) |
| [optical](./optical) | `sensor/optical` | new skeleton (3 photodiodes, 620 nm LEDs) |
| [spectrometer](./spectrometer) | `sensor/spectrometer` | placeholder (hardware undecided) |
| [classifier](./classifier) | `sensor/classifier` | placeholder (RKNN on the NPU) |
| [recorder](./recorder) | `sensor/recorder`, `data/#`, `status/#` | stub (SQLite single writer) |

- **display:** the e-paper display isn't used in PlanktoSense. It was removed in commit 19654a4 and isn't part of the stack. `lib/scope.js` still publishes to the `display` topic, with no subscriber.
- **[`sensors/main.py`](./sensors/main.py):** an empty placeholder from earlier planning. Each sensor is now its own service (above). TODO: delete it once the team agrees.
- **[`motor/`](./motor):** the upstream TMC5160/SPI driver. The `Tmc5160*` classes in `pump/hal.py` and `focus/hal.py` still use it as reference.
- `mqtt.py` is the upstream threaded paho client, still used by the imager. `helpers.py` holds the hardware.json helpers and the legacy `mqtt_reply`.

Hardware-only Python libraries are in the `hardware` dependency group of `pyproject.toml`, so mock mode installs without them:

```sh
uv run --no-default-groups --group dev pytest       # all service tests, mock HAL
```

## Usage

*Upstream instructions (Raspberry Pi, systemd). They need Rock 5B adaptation; use Docker, see the root README.*

### Development

Install all dependencies including development tooling:

```sh
cd controller
just setup setup-dev
```

Run the code auto-formatter on the project:

```sh
just format
```

Run all checks (including code formatting and linting):

```sh
just test
```

## Licensing

Except where otherwise indicated, source code provided here is covered by the following information:

Copyright PlanktoScope project contributors

SPDX-License-Identifier: GPL-3.0-or-later

You can use the source code provided here under the [GPL 3.0 License](https://www.gnu.org/licenses/gpl-3.0.en.html).
