# Broker (Mosquitto)

The broker is the `eclipse-mosquitto:2` container in [`compose.yaml`](../compose.yaml). Its
config is [`mosquitto.conf`](./mosquitto.conf), mounted read-only.

| Port | Protocol | Used by |
|---|---|---|
| 1883 | MQTT (v3.1.1 and v5) | Python services, `mosquitto_sub` on the host |
| 9001 | MQTT over WebSockets | browser (`lib/mqtt.js` connects to `ws://<host>:9001/`) |

- **Persistence:** on, stored in the `mosquitto-data` volume. Retained `status/#` and `health/#` messages survive a broker restart.
- **`max_packet_size`:** 256 KiB. This backs up the bulk-data rule: raw spectra never go over MQTT.
- **Anonymous access:** allowed for now, while we develop on a closed network.

## Red Pitaya / FPGA data

The Red Pitaya STEMlab sends its acquisition stream over Ethernet to the Rock 5B
`spectrometer` service. That service—not the FPGA—connects to Mosquitto and
publishes the existing `data/spectrometer/chunk` metadata and bounded
`data/spectrometer/preview` messages. Raw spectra must be stored as files and
must not be sent through MQTT. No additional Mosquitto listener or topic is
needed for this integration; the receiver's Ethernet protocol and implementation
are still pending. If ACLs are enabled, grant the Rock 5B `spectrometer` service
the existing `spectrometer` account, rather than adding a broker identity for
the Red Pitaya.

Upstream PlanktoScope ran Mosquitto from apt with the same two listeners and anonymous access.
This repo had no upstream config file (`src/os/` only contains a README), so this file is new.

## Watching traffic

The host doesn't need mosquitto clients; use the ones inside the container:

```sh
docker compose exec mosquitto mosquitto_sub -v -t 'data/#' -t 'status/#' -t 'health/#'
docker compose exec mosquitto mosquitto_pub -t sensor/oxygen -m '{"action":"stop"}'
# MQTT v5 request/response (prints the reply):
docker compose exec mosquitto mosquitto_rr -V 5 -t actuator/pump -e reply/me -m '{"action":"get-configuration"}'
```

## Enabling users and ACLs (todo)

1. Create the password file, one user per service. User names match [`acl.example`](./acl.example).
   ```sh
   docker compose run --rm --entrypoint sh mosquitto -c '
     touch /mosquitto/config/passwd &&
     mosquitto_passwd -b /mosquitto/config/passwd pump    "<password>" &&
     mosquitto_passwd -b /mosquitto/config/passwd oxygen  "<password>"'
   ```
   For this to work, mount `broker/` read-write, or run `mosquitto_passwd` from a host install into `broker/passwd`. Never commit `passwd`: it's in `.gitignore`.
2. `cp broker/acl.example broker/acl` and adjust it.
3. In `mosquitto.conf`, set `allow_anonymous false` and uncomment `password_file` and `acl_file`. Mount the two files in compose next to the config.
4. Give each service its credentials. TODO: `planktosense_common.Service` and the legacy `controller/mqtt.py` don't read `MQTT_USERNAME`/`MQTT_PASSWORD` yet. Add that, plus TLS if it's ever needed, when we turn this on. Security hardening is out of scope for the skeleton.
