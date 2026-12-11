# node-red

This directory is used as the [Node-RED](https://nodered.org/) [userDir](https://nodered.org/docs/user-guide/runtime/configuration).

Run it on the host (`just setup-host && just dev-host`); the reverse proxy forwards `/ps/node-red-v2/` and `/admin/ps/node-red-v2/` to port 1880. Host systemd/D-Bus/I²C access is required by the setup, network, timezone and hardware nodes. An optional container target remains in `src/docker/node.Dockerfile` for flows that do not need host hardware.
