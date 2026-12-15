# MQTT contract

The single source of truth for every topic and payload in PlanktoSense.

- [`asyncapi.yaml`](./asyncapi.yaml): AsyncAPI 3.0.
  - One channel per topic, with who publishes and who subscribes (`x-publishers` / `x-subscribers`), QoS/retain bindings and example payloads.
  - Channels inherited from PlanktoScope are tagged `upstream` and documented as they are; **they must not change**, because the frontend, Node-RED (`lib/scope.js`) and the segmenter depend on them.
  - New channels are tagged `planktosense`.
- [`schemas/`](./schemas): one JSON Schema (draft 2020-12) per topic.
  - The file name is the topic with `/` replaced by `.`: `data/spectrometer/chunk` → `data.spectrometer.chunk.json`.
  - Every `health/<name>` shares `health.json`.
  - Shared pieces are in `_defs.json`.
- [`tests/contract/test_contract.py`](../tests/contract/test_contract.py):
  - every example validates against its schema;
  - every schema is used and every channel has a schema;
  - **every topic used in the Python code exists in the contract**.

The runtime uses the same schemas. `planktosense_common.Service` validates every incoming command before dispatching it, and with `VALIDATE_OUTGOING=1` it also checks what it publishes.

## Conventions

| Topic | Purpose | Payload | QoS | Retain |
|---|---|---|---|---|
| `actuator/<name>` | commands to things that move or emit (upstream) | `{"action": ..., ...}` | 1 | no |
| `sensor/<name>` | commands to measuring devices | `{"action": "start" \| "stop" \| "calibrate" \| "get-configuration" \| "set-configuration" \| "status", ...}` | 1 | no |
| `status/<name>` | current state | new services: `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}`; upstream services keep their own shapes | 1 | yes |
| `data/<name>[/sub]` | measurements | `{"t": ISO 8601 UTC, "values": {...}, "unit": {...}, "seq": int}` | 0 | no |
| `health/<name>` | liveness | plain string `online` / `offline`, set as the MQTT Last Will | 1 | yes |

**Request/response (MQTT v5).**
1. A command can carry a `ResponseTopic` and `CorrelationData`.
2. The service replies on that topic with `{"result": ...}` or `{"error": {"message": ...}}`, echoing CorrelationData.
3. `lib/mqtt.js` `request()` sets `ResponseTopic=<topic>/<random>/response`. It resolves with `result` or rejects with `error`.

Upstream Python controllers replied with the bare object; `request()` accepts both shapes. Upstream silently ignored invalid commands; the base class now replies with an error.

**Upstream quirks we keep:**
- `light` has no `actuator/` prefix. `actuator/light` is added as an alias.
- `status/imager` and `status/segmenter` are free-text and not retained.
- `display` still has publishers but no subscriber.
- The Node-side topics (`factory/*`, `config/wifis*`, `software-updater*`, `setup/*`) are listed, but their payloads aren't formalised yet.

## Bulk data

The spectrometer produces about **19 MB/s. That must never go over MQTT.**
- Frames are averaged on the Rock. Averaged spectra go to files under `/data/spectra/` and are announced on `data/spectrometer/spectrum` (metadata and paths only). Chlorophyll results go on `data/spectrometer/chlorophyll`.
- Raw frames are optional (`SPECTRUM_STORE=...,raw`). Each raw chunk file is announced on `data/spectrometer/chunk` (`{"path", "t_start", "t_end", "n_spectra"}`).
- It also publishes a downsampled `data/spectrometer/preview` (≤ 256 points) at low rate, plus link and storage health on `data/spectrometer/stats`.
- Images (imager), objects (segmenter) and the database (recorder) also live on `/data`. MQTT only carries paths.
- The broker rejects packets over 256 KiB.

## Adding or changing a topic

1. Add a channel, a message with `examples`, and an operation to `asyncapi.yaml`. Copy a neighbouring `planktosense` entry.
2. Add `schemas/<topic with dots>.json`. Reuse `_defs.json` (`dataEnvelope`, `serviceStatus`, `sensorCommand`).
3. Run `just test`: `uv run --project common pytest tests/contract`.

You can browse the spec at <https://studio.asyncapi.com> by pasting the file. The `$ref`s point to `./schemas/`, so for full rendering use the AsyncAPI CLI locally: `npx @asyncapi/cli validate src/contract/asyncapi.yaml`.
