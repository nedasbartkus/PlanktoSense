# stemlab-fpga

Software skeleton for acquiring spectra from the Red Pitaya STEMlab 125-14 and
publishing frames over MQTT. The default source is simulated, so development
and tests do not require the board or the unfinished FPGA interface.

## Architecture

```text
Hamamatsu S11639-01 -> FPGA acquisition/preprocessing -> FrameSource
                                                     -> optional software preprocessing
                                                     -> MQTT publisher
                                                     -> broker -> consumers
                                     SimulatedSource -^
```

Only the Red Pitaya ARM/Linux application is in scope. FPGA logic, register
access, DMA setup and operating-system configuration are not implemented.
Unknown hardware details are tracked in [`docs/interface-todo.md`](docs/interface-todo.md).

## Quick start

From `stemlab-fpga/rp/`, install the Python requirements, copy
`config.example.yaml` to the ignored `config.yaml`, and set the broker address
in that local file or with `STEMLAB_FPGA_BROKER_HOST`:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-test.txt
cp config.example.yaml config.yaml
python -m stemlab_fpga.main --config config.yaml
```

While still in `rp/`, run the hardware-free tests with:

```sh
python -m pytest tests
```

The program uses `SimulatedSource` by default. In separate terminals, start a
local Mosquitto broker (`mosquitto -p 1883`), run the application, and from
`stemlab-fpga/rock/` run `python subscriber_example.py`. The subscriber decodes
frames and logs the peak pixel and sequence. Frame messages
are binary; see
[`docs/architecture.md`](docs/architecture.md) for the header and payload
format.

Paho MQTT 1.6.1 is pinned; the publisher and example subscriber select Paho's
version-1 callback API when running on Paho 2.x.

## Folder map

- `docs/` — architecture, FPGA/electronics interface checklist and deployment.
- `rp/` — Python application, tests, configuration example and deployment
  references for the Red Pitaya.
- `rock/` — Mosquitto configuration example and frame subscriber for the Rock
  5B or any Python-capable broker host.

No FPGA bitstreams or build artifacts belong here. The systemd unit is a
reference only and is not installed automatically.
