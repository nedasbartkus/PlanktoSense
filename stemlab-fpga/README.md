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

## Optional LP5814 LED control

The STEMlab app can also receive Rock commands for its LP5814 spectroscopy
driver. It subscribes to
`actuator/stemlab-fpga/<device_id>/light` and publishes a QoS 1 acknowledgement
to `status/stemlab-fpga/<device_id>/light`. The request uses logical channel
0–4: 0 is off and 1–4 map to LP5814 OUT0–OUT3 (schematic terminals J13, J12,
J11 and J10). Switching always turns all outputs off before enabling one
channel. Camera LEDs remain controlled independently by the Rock.

To enable it, first verify the Linux I2C device for STEMlab E1 pins 9/10, then
set `led_control.enabled`, that device path, and the LP5814 address in
`config.yaml`. `currents_ma` must contain safe, measured operating currents
for all four installed LEDs; the driver intentionally has no guessed current
defaults. Until configured, LED control is disabled. Configure the STEMlab
broker host to the Rock's MQTT address and make `publisher.device_id` match
`STEMLAB_FPGA_DEVICE_ID` on the Rock. The Rock waits for each acknowledgement
before acquisition settings are applied and fails the phase on a rejection or
timeout.

## Future measurement-session support

The desired behavior is for the Rock to request one measurement session, then
for the STEMlab to own the LED sequence and acquisition. The STEMlab would
publish the resulting data to the Rock; when the Rock requests the session to
stop, the STEMlab would finish publishing data captured up to that point,
turn all LEDs off, and report that the session is complete.

This is a high-level target only. MQTT topic names and message formats have not
been designed. Work still needed:

- Implement and verify the real STEMlab spectrometer/FPGA trigger and data
  interface; the current source is simulated.
- Design the session-control and data-transfer protocol, including data
  association with a measurement and LED/channel and delivery completion.
- Implement STEMlab sequence, stop/drain behavior and safe LED shutdown, plus
  the Rock-side session receiver and data storage.
- Test the complete workflow and failure cases with the actual hardware.

Until then, LED selection uses individual MQTT channel commands; the STEMlab
does not run an autonomous measurement session or acquire real spectra.

## Create the board-local configuration

`config.example.yaml` is tracked, but `config.yaml` is local and is not included
in Git pushes or deployments. On the STEMlab, create it from the example and
edit it:

```sh
# Git checkout:
cd /opt/PlanktoSense/stemlab-fpga/rp
# For an scp deployment instead, use: cd /opt/stemlab-fpga/rp
cp config.example.yaml config.yaml
nano config.yaml
```

In `config.yaml`, set `broker.host` to the Rock's address on the STEMlab link
(the reference setup uses `10.42.0.1`). Keep `publisher.device_id` and
`publisher.topic_prefix` consistent with the Rock configuration (the examples
use `demo` and `stemlab-fpga`). For an LED-only test, use
`source.type: simulated`; this sends simulated frames, not spectra from the
instrument.

For LP5814 control, configure `led_control.enabled: true`,
`led_control.i2c_device` to the verified bus for E1 pins 9/10, and
`led_control.address: 0x2C`. Set `led_control.currents_ma` to a numeric current
in mA for each logical channel 1–4, using the LED's recommended continuous
operating current and hardware validation. Values must be positive and no
greater than 51 mA. Do not guess currents or use an absolute-maximum or
pulsed-current rating as the operating value. The example configuration leaves
LED control disabled until these values are supplied. Keep `config.yaml` and
credentials out of commits.

## Folder map

- `docs/` — architecture, FPGA/electronics interface checklist and deployment.
- `rp/` — Python application, tests, configuration example and deployment
  references for the Red Pitaya.
- `rock/` — Mosquitto configuration example and frame subscriber for the Rock
  5B or any Python-capable broker host.

No FPGA bitstreams or build artifacts belong here. The systemd unit is a
reference only and is not installed automatically.

## Board setup from scratch (Rock 5B + Red Pitaya)

This rebuilds the simulated-frame MQTT smoke test. It does not set up real FPGA
acquisition. The Quick start above needs internet for `pip`, which the Red
Pitaya does not have on the direct cable, so use these steps on the board.

Status on 2026-12-13: the simulated MQTT test passed. The Rock received a
16-byte status message and a 4112-byte frame from the Red Pitaya.

### Reference values

| Item | Value |
| --- | --- |
| Rock Ethernet interface | `enP4p65s0` |
| Rock Ethernet IP (MQTT broker host) | `10.42.0.1` |
| Rock Wi-Fi IP (may change) | `192.168.137.98` |
| Red Pitaya IP | `10.42.0.104` |
| Red Pitaya MAC | `00:26:32:f0:f5:dd` |
| Red Pitaya mDNS name (from a laptop) | `rp-f0f5dd.local` |

### 1. Flash the Red Pitaya SD card

Download the OS image for the STEMlab 125-14 (original generation, V1.1) from
the [Red Pitaya documentation](https://redpitaya.readthedocs.io), write it to
the SD card, insert it and power on. Connect the board's Ethernet port directly
to the Rock.

### 2. Rock Ethernet and DHCP

Skip this if the Rock has not been wiped. Wi-Fi is configured with netplan and
stays unchanged. NetworkManager (`nmcli`) is not used.

```sh
# Rock
systemctl is-active systemd-networkd   # must print: active

cat > /etc/systemd/network/05-redpitaya.network <<'EOF'
[Match]
Name=enP4p65s0

[Network]
Address=10.42.0.1/24
DHCPServer=yes
LinkLocalAddressing=yes

[DHCPServer]
EmitDNS=no
EmitRouter=no

[DHCPServerStaticLease]
MACAddress=00:26:32:f0:f5:dd
Address=10.42.0.104

[Link]
RequiredForOnline=no
EOF

chmod 644 /etc/systemd/network/05-redpitaya.network
networkctl reload
networkctl reconfigure enP4p65s0
```

Replug the cable, wait about 30 seconds, then check:

```sh
# Rock
networkctl status enP4p65s0   # shows 10.42.0.1 and the offered lease
ssh root@10.42.0.104
root
```

After reflashing, SSH may report a changed host key. Remove the old one with
`ssh-keygen -R 10.42.0.104`. The stock Red Pitaya login is usually `root` /
`root`; change the password.

### 3. Copy the application

Run from the repository root on the development machine:

```sh
ssh -J root@192.168.137.98 root@10.42.0.104 'mkdir -p /opt/stemlab-fpga'
scp -r -o ProxyJump=root@192.168.137.98 stemlab-fpga/rp root@10.42.0.104:/opt/stemlab-fpga/
```

Do not copy a local `.venv` along with it.

### 4. Get Paho MQTT onto the Red Pitaya

Build the pinned version as a wheel on the Rock. The `--add-host` entry works
around slow connections to `pypi.org` (see Troubleshooting).

```sh
# Rock
docker run --rm --network host --add-host pypi.org:151.101.128.223 \
  -v /tmp/wheels:/w ghcr.io/astral-sh/uv:python3.13-bookworm-slim \
  pip wheel --no-deps -w /w paho-mqtt==1.6.1 smbus2==0.5.0

scp /tmp/wheels/paho_mqtt-1.6.1-*.whl /tmp/wheels/smbus2-0.5.0-*.whl root@10.42.0.104:/root/
```

```sh
# Red Pitaya
cd /opt/stemlab-fpga/rp
python3 -m venv --system-site-packages .venv
. .venv/bin/activate
pip install --no-index /root/paho_mqtt-1.6.1-*.whl /root/smbus2-0.5.0-*.whl
```

`smbus2` is only used when LP5814 control is enabled. If the app reports another
missing module, check `requirements.txt` and copy that package over too.
Compiled packages such as NumPy must match the board's Python version and ARM
architecture (`python3 --version; uname -m`).

### 5. Subscribe on the Rock

The existing Mosquitto broker runs in Docker Compose on port 1883. It currently
allows anonymous access, which is for development only. Run this from the
Compose project folder (check the service name with `docker compose ps`):

```sh
# Rock
docker compose exec mosquitto mosquitto_sub -t 'stemlab-fpga/demo/#' -F '%I %t %l bytes'
```

### 6. Run the simulated publisher

```sh
# Red Pitaya
timeout 5 bash -c '</dev/tcp/10.42.0.1/1883' && echo "MQTT port OK" || echo FAILED

cd /opt/stemlab-fpga/rp
. .venv/bin/activate
export STEMLAB_FPGA_BROKER_HOST=10.42.0.1
export STEMLAB_FPGA_SOURCE=simulated
export STEMLAB_FPGA_PUBLISH_RATE_HZ=1
python -m stemlab_fpga.main
```

Expected result:

- `stemlab-fpga/demo/status` reports online (retained).
- `stemlab-fpga/demo/frame` receives 4112 bytes about once per second
  (16-byte header plus 2048 `uint16` pixels).

Stop with Ctrl+C. To check the header, this should print `5350454301`
(`SPEC`, version 1) while the publisher runs:

```sh
# Rock
docker compose exec mosquitto mosquitto_sub -t stemlab-fpga/demo/frame -C 1 -F '%x' | head -c 10; echo
```

The Rock's spectrometer service does not consume `stemlab-fpga/demo/...`. The
planned production path is FPGA → Red Pitaya Linux → Ethernet receiver on the
Rock → chunk files and preview → `data/spectrometer/...`. The receiver is not
implemented yet.

### Optional: sync code with git

This replaces the `scp` copy in step 3. The Red Pitaya needs no internet or
GitHub credentials: the laptop pushes to it and pulls from it over SSH, through
the Rock.

Your **checkout** is the folder on your laptop where you cloned the PlanktoSense
repository. To find it, open a terminal inside the project and run
`git rev-parse --show-toplevel`. Run the laptop commands below from there.

Create the repository on the board (check space with `df -h /` and that git is
installed with `git --version`):

```sh
# Red Pitaya
git init /opt/PlanktoSense
git -C /opt/PlanktoSense config receive.denyCurrentBranch updateInstead
```

Add this to `~/.ssh/config` on the laptop:

```
Host stemlab
    HostName 10.42.0.104
    User root
    ProxyJump root@192.168.137.98
```

Push the branch, then switch to it on the board once:

```sh
# laptop
git remote add stemlab stemlab:/opt/PlanktoSense
git push stemlab stemlab-fpga-setup
```

```sh
# Red Pitaya
git -C /opt/PlanktoSense switch stemlab-fpga-setup

# when changes are made on the Red Pitaya
cd /opt/PlanktoSense
git status
git add stemlab-fpga/
git commit -m "Describe your change"
```

Later pushes update the files on the board, provided it has no uncommitted
changes. To bring back work done on the board, commit it there, then run this on
the laptop:

```sh
# laptop
git pull stemlab stemlab-fpga-setup
```

With this layout the app is in `/opt/PlanktoSense/stemlab-fpga/rp`. Use that
path in steps 4 and 6, and create the `.venv` there.

### Optional: edit files with VS Code

The board's 512 MB RAM is below what VS Code Remote - SSH requires. Mount its
files on the Rock instead, connect VS Code to the Rock and open
`/mnt/redpitaya`. Run the code in an SSH session on the Red Pitaya.

```sh
# Rock
apt install sshfs
mkdir -p /mnt/redpitaya
sshfs root@10.42.0.104:/opt/stemlab-fpga /mnt/redpitaya
```

### Troubleshooting

**No SSH to the Red Pitaya.** `ip -br addr` on the Rock shows the Rock's own
addresses, not the board's. Check the offered lease with
`networkctl status enP4p65s0`, then replug the cable.

**`No module named 'paho'`.** Activate `.venv` and repeat step 4.

**Docker build on the Rock times out fetching from `pypi.org`.** uv's default
connect timeout is 10 s; connections of 15 to 20 s were observed. Add
`--add-host pypi.org:151.101.128.223` to `docker build`. The IP can change.
Alternatively, with uv 0.10.0 or newer, add this before `uv sync` in the
Dockerfile:

```dockerfile
ENV UV_HTTP_CONNECT_TIMEOUT=60 \
    UV_HTTP_TIMEOUT=120 \
    UV_HTTP_RETRIES=8
```