# Red Pitaya deployment

The deployment helper copies the Python application only. It does not install
systemd units, configure the operating system, load FPGA files or alter the
board. The unit file is a reference that must be reviewed before use.

## Copy the application

SSH access and `rsync` are required on the development machine. Set the board
address and account in the local shell; neither is hard-coded:

```sh
export RP_HOST=10.42.0.104
export RP_USER=root
sh rp/deploy/deploy.sh          # dry-run (default)
sh rp/deploy/deploy.sh --apply  # copy to /opt/stemlab-fpga/rp
```

`10.42.0.104` is the Red Pitaya address reserved for its MAC address on this
setup. `RP_HOST` is only the deployment target. At runtime, set
`STEMLAB_FPGA_BROKER_HOST` to the Rock 5B's IPv4 address on the direct Ethernet
link instead; find that address on the Rock with `ip -4 addr show dev
enP4p65s0`. Do not use the Red Pitaya's `10.42.0.104` as its own broker host.

The helper excludes local `config.yaml`, `.env` and virtual environments.
Create the board's `config.yaml` locally on the board, or configure the
`STEMLAB_FPGA_*` environment variables in a protected environment file.
Never put credentials in the tracked example configuration.

## Install Python dependencies

The STEMlab 125-14 V1.1 uses 32-bit ARM Linux. SSH into the board and check its
Python and package availability before installing:

```sh
ssh "$RP_USER@$RP_HOST"
cd /opt/stemlab-fpga/rp
python3 --version
```

The application pins `paho-mqtt==1.6.1` and supports the Paho 2.x callback
API compatibility mode as well. `smbus2` is used only when LP5814 LED control
is enabled. NumPy and PyYAML have compatibility ranges,
not board-verified binary wheels. On 32-bit ARM, a suitable NumPy wheel may not
be available from PyPI. Prefer a compatible distribution package such as
`python3-numpy` when available, and create the venv with system packages
visible; otherwise building NumPy may require a compiler and development
libraries:

```sh
sudo apt install python3-venv python3-numpy
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
cp config.example.yaml config.yaml
```

Set the broker host, credentials (if required), device ID and publish settings
in the ignored `config.yaml` or through `STEMLAB_FPGA_*` variables. Check that
the selected NumPy version imports inside the venv before starting the service.
No install or wheel compatibility has been verified on a STEMlab board in this
repository.

For LP5814 control, also set `led_control.enabled: true`, the verified I2C
device path, address `0x2C`, and safe operating currents for all four LEDs in
`config.yaml`. E1 pins 9/10 identify the I2C signals, but the Linux `/dev/i2c-*`
mapping still needs to be verified on the board. Ensure the service account
has permission to open that device. Point `broker.host` at the Rock's MQTT
address, and use the same device ID as `STEMLAB_FPGA_DEVICE_ID` in the Rock
spectrometer container. Do not enable the driver with guessed LED currents.

Environment overrides are `STEMLAB_FPGA_BROKER_HOST`, `BROKER_PORT`,
`BROKER_USERNAME`, `BROKER_PASSWORD`, `CLIENT_ID`, `DEVICE_ID`, `TOPIC_PREFIX`,
`PUBLISH_RATE_HZ`, `AVERAGING_COUNT`, and `QOS`, each with the common
`STEMLAB_FPGA_` prefix. Optional source and preprocessing overrides are
`SOURCE`, `N_PIXELS`, `LINE_RATE_HZ`, `DARK_FRAME_PATH` and `PIXEL_BIN`, also
with that prefix.

Run manually first:

```sh
. .venv/bin/activate
python -m stemlab_fpga.main --config config.yaml
```

## Start at boot (manual setup)

The reference unit at `rp/deploy/stemlab-fpga.service` is not installed by the
deployment helper. Review its paths and choose a least-privilege service user
and device permissions once the hardware interface is known. Then, on the
board:

```sh
sudo cp deploy/stemlab-fpga.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now stemlab-fpga.service
sudo systemctl status stemlab-fpga.service
journalctl -u stemlab-fpga.service -f
```

Red Pitaya's developer documentation covers software autostart and systemd:
<https://redpitaya.readthedocs.io/en/latest/developerGuide/software/software.html>.

The original-generation STEMlab 125-14 expects a 5 V / 2 A power supply.
Undervoltage can cause reboots and network drops that interrupt MQTT publishing.
