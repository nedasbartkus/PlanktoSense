# node-red

This directory is used as the [Node-RED](https://nodered.org/) [userDir](https://nodered.org/docs/user-guide/runtime/configuration).

Run it on the host (`just setup-host && just dev-host`); the reverse proxy forwards `/ps/node-red-v2/` and `/admin/ps/node-red-v2/` to port 1880. Open the dashboard at <http://localhost/ps/node-red-v2/dashboard/>, through the proxy — opening it directly on `:1880` makes the flow's preview iframes (`src="/preview/node-red"`) resolve against Node-RED, which has no such route. Host systemd/D-Bus/I²C access is required by the setup, network, timezone and hardware nodes. An optional container target remains in `src/docker/node.Dockerfile` for flows that do not need host hardware.

`flows.json` is the dashboard flow imported from the `fairscope/dashboard` submodule of https://github.com/fairscope/PlanktoScope (commit `fb2d7adc4abb7d33fdf500b6bc60d4bdd4e68e36`). It includes the Segmentation tab, its queue processor, and the real `/ps/node-red-v2/dashboard/setup` page. Some nodes hardcode Raspberry Pi paths (`/home/pi/data`, `/home/pi/PlanktoScope`) and need adapting for Rock 5B; the MQTT broker config uses port 1883 on localhost.

`just dev-host` sets `PLANKTOSCOPE_DATA_PATH`, `PLANKTOSCOPE_CONFIG_DIR`, `PLANKTOSCOPE_DEFAULT_CONFIGS_DIR` and `PLANKTOSCOPE_STORAGE_PATH` to this checkout's `data/` and `default-configs/`, so `list acquisitions` and `list segmentations` find the images written by `just mock`. Override them if your data lives elsewhere. Missing machine-name/storage paths fall back to the hostname and the OS temp filesystem, so the dashboard preview works without Pi hardware.
