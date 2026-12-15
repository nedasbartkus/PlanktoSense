# node-red

This directory is used as the [Node-RED](https://nodered.org/) [userDir](https://nodered.org/docs/user-guide/runtime/configuration).

Run it on the host (`just setup-host && just dev-host`); the reverse proxy forwards `/ps/node-red-v2/` and `/admin/ps/node-red-v2/` to port 1880. Host systemd/D-Bus/I²C access is required by the setup, network, timezone and hardware nodes. An optional container target remains in `src/docker/node.Dockerfile` for flows that do not need host hardware.

`flows.json` is the dashboard flow imported from the `fairscope/dashboard` submodule of https://github.com/fairscope/PlanktoScope (commit `fb2d7adc4abb7d33fdf500b6bc60d4bdd4e68e36`). It includes the Segmentation tab, its queue processor, and the real `/ps/node-red-v2/dashboard/setup` page. Some nodes hardcode Raspberry Pi paths (`/home/pi/data`, `/home/pi/PlanktoScope`) and need adapting for Rock 5B; the MQTT broker config uses port 1883 on localhost.

On non-Pi hosts set `PLANKTOSCOPE_DATA_PATH` (default `/home/pi/data`), `PLANKTOSCOPE_STORAGE_PATH` (default `/home/pi/`) and `PLANKTOSCOPE_MACHINE_NAME_FILE` (default `/run/machine-name`) to local equivalents. `getName()` and `getStorageInfo()` fall back to the hostname and the OS temp filesystem when those paths do not exist, so the dashboard preview works without Pi hardware.
