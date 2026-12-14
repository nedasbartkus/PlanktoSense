# node-red

This directory is used as the [Node-RED](https://nodered.org/) [userDir](https://nodered.org/docs/user-guide/runtime/configuration).

Run it on the host (`just setup-host && just dev-host`); the reverse proxy forwards `/ps/node-red-v2/` and `/admin/ps/node-red-v2/` to port 1880. Host systemd/D-Bus/I²C access is required by the setup, network, timezone and hardware nodes. An optional container target remains in `src/docker/node.Dockerfile` for flows that do not need host hardware.

`flows.json` is a minimal placeholder: it serves `/ps/node-red-v2/dashboard/setup` and redirects `/ps/node-red-v2/dashboard` to the dashboard UI. Import the real device flows in the editor at `/admin/ps/node-red-v2` to replace it; those flows are not committed here.
