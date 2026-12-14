# Spectrometer TCP protocol (PSF0, version 0)

This is the binary protocol between the **Red Pitaya STEMlab 125-14** (server) and the
**Rock 5B** (client). It carries raw frames from the Hamamatsu S11639-01 one way, and commands
(integration time, spectrometer LED channel, start/stop) the other way.

The reference implementation is [`controller/spectrometer/protocol.py`](../../controller/spectrometer/protocol.py).
Three programs use it:
- the Rock client, [`sources/redpitaya.py`](../../controller/spectrometer/sources/redpitaya.py);
- the fake server, [`fake_redpitaya.py`](../../controller/spectrometer/fake_redpitaya.py);
- later, the Red Pitaya ARM program, which can import the module directly.

If this document and `protocol.py` disagree, `protocol.py` wins and this document is a bug.

## Connection

- **One TCP connection.** The Red Pitaya listens and the Rock connects to it.
  - Host: `REDPITAYA_HOST`, default `redpitaya.local`.
  - Port: `REDPITAYA_PORT`, default **5555**.
- **One client at a time.** A second connection may be refused, or it may replace the first one.
- **Keepalive.** Both sides enable `SO_KEEPALIVE`. The Rock also sets a large receive buffer (4 MiB).
- **Data rate.** At most about 4672 frames/s × (48 + 4096) B ≈ **19.4 MB/s**. That's well within Gigabit Ethernet.

## Message envelope

All integers are **little-endian**.

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0 | 4 | `magic` | ASCII `PSF0` |
| 4 | 1 | `version` | protocol version, **0** |
| 5 | 1 | `msg_type` | see below |
| 6 | 2 | `reserved` | 0 |
| 8 | 4 | `payload_len` | bytes of payload (excluding header and CRC) |
| 12 | n | `payload` | |
| 12+n | 4 | `crc32` | zlib / IEEE 802.3 CRC-32 over bytes `0 .. 12+n-1` (header + payload) |

**This envelope layout is frozen for every future version.** Only payload layouts may change
with `version`. That's why a receiver can always check the CRC before it looks at the version.

### Length limits

A receiver rejects a header whose `payload_len` is larger than the limit for its type. It does
this immediately, without waiting for the bytes to arrive.

| `msg_type` | Name | Direction | Max payload |
|---|---|---|---|
| 1 | `FRAME` | server → client | 32 + 2 × 8192 B |
| 2 | `COMMAND` | client → server | 64 KiB (JSON) |
| 3 | `REPLY` | server → client | 64 KiB (JSON) |
| 4 | `INFO` | server → client | 64 KiB (JSON) |
| 5 | `HEARTBEAT` | both | 64 B (v0 sends 0 B) |
| 6 | `FRAME_BATCH` | server → client | reserved, not used in v0 |
| other | unknown | | 256 KiB |

## FRAME payload

One sensor line. The header is 32 bytes, so the pixels start at byte 44 of the message, which is
4-byte aligned.

| Offset | Size | Field | Notes |
|---|---|---|---|
| 0 | 4 | `frame_counter` u32 | +1 per frame produced by the FPGA; wraps at 2³². Advances even when the server drops a frame |
| 4 | 8 | `timestamp_ns` u64 | Red Pitaya clock at the end of integration |
| 12 | 4 | `integration_time_us` u32 | integration time actually used for this frame |
| 16 | 4 | `aux_monitor` u32 | excitation monitor reading (e.g. mean of ADC channel 2). **0 = not available.** No monitor photodiode is planned; the field is reserved |
| 20 | 2 | `settings_id` u16 | id of the settings this frame was taken with; see `set` |
| 22 | 2 | `n_pixels` u16 | 2048 for the S11639-01 |
| 24 | 1 | `light_channel` u8 | spectrometer LED that was on; 0 = all off |
| 25 | 1 | `flags` u8 | bit 0 `SATURATED` (a pixel hit ADC full scale), bit 1 `OVERRUN` (the server dropped frames before this one), bit 2 `SETTINGS_CHANGING` (integration straddled a settings change; the client discards the frame) |
| 26 | 1 | `pixel_format` u8 | 0 = `uint16` little-endian |
| 27 | 5 | reserved | 0 |
| 32 | 2·n | pixels | one value per pixel (the FPGA combines the ~12 ADC samples per pixel) |

A FRAME whose `payload_len` isn't `32 + 2·n_pixels` is malformed. The client counts it and drops it.

## JSON messages

`COMMAND`, `REPLY` and `INFO` carry one UTF-8 JSON object each.

### INFO (server → client)

The server sends INFO **first on every connection**, and again in reply to `get_info`.

```json
{
  "protocol_version": 0,
  "device": "redpitaya-stemlab-125-14",
  "firmware": "1.0.0",
  "sensor": "S11639-01",
  "n_pixels": 2048,
  "pixel_format": 0,
  "full_scale": 16383,
  "max_lines_per_s": 4672,
  "integration_time_us": {"min": 10, "max": 1000000},
  "light_channels": {"1": {"name": "excitation_450", "wavelength_nm": 450},
                     "2": {"name": "led_620", "wavelength_nm": 620}},
  "wavelength_calibration": null
}
```

`wavelength_calibration` is optional. It's `null`, or it's the same object as the wavelength
calibration file (`coefficients`, `n_pixels`, `version`, …). A calibration file configured on the
Rock takes precedence.

### COMMAND (client → server) and REPLY (server → client)

Every command has an integer `id` that's unique per connection. The server answers each command
with exactly one REPLY carrying the same `id`:
`{"id": 1, "ok": true, ...}` or `{"id": 1, "ok": false, "error": "..."}`.

| `cmd` | Parameters | REPLY extras | Meaning |
|---|---|---|---|
| `set` | `integration_time_us` (int), `light_channel` (int, 0 = off) | `settings_id` | Apply at the next frame boundary. The server increments `settings_id` and replies **once the new settings are live**. Frames whose integration straddled the change carry `SETTINGS_CHANGING`. |
| `start` | | | Start streaming FRAMEs |
| `stop` | | | Stop streaming; LEDs off |
| `get_info` | | the INFO fields | Also triggers an INFO message |
| `ping` | | | Liveness / round-trip check |

An unknown `cmd`, or an invalid parameter, gets `ok: false` with an `error` text. The server
keeps running.

### HEARTBEAT (both directions)

The payload is empty. Each side sends a HEARTBEAT when it hasn't sent anything for
**1 s**. Each side considers the peer dead after **5 s** without receiving anything (FRAMEs
count as traffic).

## Required behaviour

**Resynchronisation (receiver).**
1. Scan for `PSF0`.
2. If `payload_len` exceeds the limit for the type, or the CRC doesn't match, resume scanning
   **one byte after that magic**, not after the claimed length. That way a corrupted header, or
   a `PSF0` that happens to appear in pixel data, can't swallow the real messages that follow.
3. Discard and count bytes before a magic.

**Unknown `msg_type`.** If the CRC is valid, skip the message and count it. Don't disconnect.
This gives forward compatibility.

**Version mismatch.** A valid message (CRC OK) with `version` ≠ 0, or an INFO with a different
`protocol_version`:
- The Rock logs an error, sets the link state to `version_mismatch` (visible in
  `status/spectrometer` and `data/spectrometer/stats`), closes the connection, and retries only
  every 60 s.
- The server answers a COMMAND of an unsupported version with a REPLY of its own version, then
  closes.

**Dropped connection.**
- *Server:* stop streaming, discard its send queue, turn the spectrometer LEDs **off** (safe
  state), and wait for a new client.
- *Client (Rock):*
  1. Reconnect with exponential backoff, 0.5 s up to 10 s.
  2. After INFO, re-apply the last `set` and, if it was streaming, `start`.
  3. Fail any pending commands with "connection lost".
  4. Mark a measurement that was running with `FRAMES_DROPPED`.

**Server buffer full.**
- Never block the FPGA DMA. Drop whole frames, never partial ones.
- Keep incrementing `frame_counter`, so the client sees the gap.
- Set `OVERRUN` on the next frame that is sent.

**Client buffer full.**
- The Rock's socket reader thread never waits for the consumer.
- When its bounded queue is full, it drops the incoming frame, counts `queue_overflows` and
  records a gap.

**Gap detection (client).**
- `missing = (counter - previous - 1) mod 2³²`.
- The previous counter is forgotten on reconnect, since the counter may restart.

**Timestamps.**
- `timestamp_ns` is the Red Pitaya clock. The Rock stores it unchanged in the raw sidecars.
- For UTC (MQTT, file names) the Rock uses its own receive time.
- TODO(spectrometer-hw): run chrony on the Red Pitaya against the Rock, so the two clocks can be
  compared.

## Example session

```
client connects
S→C  INFO     {"protocol_version":0, "n_pixels":2048, ...}
C→S  COMMAND  {"id":1, "cmd":"set", "integration_time_us":10000, "light_channel":0}
S→C  REPLY    {"id":1, "ok":true, "settings_id":1}
C→S  COMMAND  {"id":2, "cmd":"start"}
S→C  REPLY    {"id":2, "ok":true}
S→C  FRAME    counter=0 settings_id=1 light_channel=0 ...     (dark frames)
C→S  COMMAND  {"id":3, "cmd":"set", "integration_time_us":10000, "light_channel":1}
S→C  FRAME    counter=57 settings_id=2 flags=SETTINGS_CHANGING ...
S→C  REPLY    {"id":3, "ok":true, "settings_id":2}
S→C  FRAME    counter=58 settings_id=2 light_channel=1 ...    (sample frames)
C→S  COMMAND  {"id":4, "cmd":"stop"}
S→C  REPLY    {"id":4, "ok":true}
```

## Why these choices

- **TCP, not UDP.** Ordered and lossless while the link is up, and simple on both sides. Loss
  can only happen at the endpoints' buffers, and the counter plus the `OVERRUN` flag make that
  visible.
- **One CRC over header + payload, plus strict per-type length limits.** That's as good as a
  separate header CRC for resync speed, without a second checksum.
- **`settings_id` in every frame.** The client tags frames by the exact settings generation that
  produced them, instead of comparing values or guessing settle times.
- **32-byte frame header.** Aligned pixel data for `numpy.frombuffer`, and reserved bytes for
  future fields without a version bump.
- **`FRAME_BATCH` reserved.** If per-message overhead on the Rock ever becomes the bottleneck
  (see the benchmark in [spectrometer.md](spectrometer.md#benchmark)), several frames can share
  one envelope.
