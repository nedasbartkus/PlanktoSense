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
pip install -r requirements.txt
cp config.example.yaml config.yaml
python -m stemlab_fpga.main --config config.yaml
```

The program uses `SimulatedSource` by default. Start a local Mosquitto broker
separately, then use an MQTT client configured for the same broker to subscribe
to `stemlab-fpga/demo/#`. Frame messages are binary; see
[`docs/architecture.md`](docs/architecture.md) for the header and payload
format. Tests run offline with `pytest`.

## Folder map

- `docs/` — architecture, FPGA/electronics interface checklist and deployment.
- `rp/` — Python application, tests, configuration example and deployment
  references for the Red Pitaya.
- `examples/` — example MQTT frame subscriber for any Python-capable host.

No FPGA bitstreams or build artifacts belong here. The systemd unit is a
reference only and is not installed automatically.
