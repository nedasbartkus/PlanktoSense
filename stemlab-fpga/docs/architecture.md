# Architecture and data contract

## Data flow

```text
S11639-01 analog video -> FPGA (ADC/acquisition, details TBD)
                       -> Red Pitaya ARM/Linux FrameSource
                       -> optional averaging, dark subtraction, pixel binning
                       -> rate-limited MQTT publisher over Ethernet
                       -> MQTT broker -> frame consumers
```

The application targets Python 3 on the Red Pitaya's 32-bit ARM Linux. Its
`HardwareSource` deliberately has no register, memory or trigger assumptions;
the FPGA/electronics interface must be agreed before hardware acquisition can
be implemented. `SimulatedSource` is the default.

## MQTT topics

With the default prefix `stemlab-fpga` and device ID `demo`:

| Topic | Payload | QoS / retain |
|---|---|---|
| `stemlab-fpga/demo/frame` | Binary frame described below | Configurable QoS / no |
| `stemlab-fpga/demo/status` | UTF-8 JSON, online state and optional details | Configurable QoS / yes |

The publisher sets a retained Last Will of `{"online": false}` on the status
topic. On connect it publishes retained `{"online": true, ...}`. Broker
credentials and addresses are supplied locally through configuration or
environment variables, never committed.

The `rock/` folder provides a minimal Mosquitto configuration and a standalone
Python subscriber. The Mosquitto example disables anonymous access and points
at a local password file; it contains no credentials.

## Binary frame payload

All multibyte header values and pixel samples are little-endian. The fixed
16-byte header uses Python `struct` format `<4sBBHII`:

| Offset | Size | Type | Meaning |
|---:|---:|---|---|
| 0 | 4 | bytes | Magic `SPEC` |
| 4 | 1 | uint8 | Protocol version, currently `1` |
| 5 | 1 | uint8 | Flags, currently `0` (reserved) |
| 6 | 2 | uint16 | Number of pixel samples in this payload |
| 8 | 4 | uint32 | Sequence number, wraps modulo 2^32 |
| 12 | 4 | uint32 | Unix timestamp in whole seconds |
| 16 | `2 * n_pixels` | uint16[] | Pixel values, little-endian |

The header totals exactly 16 bytes; it has no additional/reserved field.
Decoders reject a wrong magic, unsupported version, or inconsistent payload
length. The payload does not encode physical units; those must be agreed with
the electronics person.

## Rate budget

One raw 2048-pixel frame at 16 bits per pixel is 4096 bytes (about 4 KB).
At 4672 lines/s, the raw payload alone is about 19.1 MB/s, before MQTT and
network overhead. That is too much for MQTT at full sensor rate. Software
averaging is configurable and the publisher is rate-limited; for example,
averaging 16 frames and publishing 10 messages/s reduces the payload rate to
about 40 KB/s. Actual achievable rates depend on the board, broker, network
and consumer. FPGA-side preprocessing, if any, remains an interface TODO.
