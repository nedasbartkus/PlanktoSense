# controller.imager

## PlanktoSense

The imager keeps its **upstream code**: the threaded paho client in `controller/mqtt.py`, the stop-flow routine, and camera capture. Only plumbing changed:

- **HAL boundary:** [`hal.py`](./hal.py) `make_camera()` returns `camera.hardware.PiCamera` when `HAL=real`, or `MockCamera` when `HAL=mock`. `MockCamera` has the same API (`open`, `close`, `settings`, `stream_config`, `capture_file`) and writes synthetic JPEGs.
- **Import guard:** `camera/hardware.py` now guards the picamera2/libcamera imports, so the settings types import without a Pi. The capture code is unchanged.
- **Broker host:** read from `MQTT_HOST`, falling back to `MQTT_HOSTNAME` and then `localhost`.
- **Health:** the imager publishes `health/imager` online/offline, with a Last Will.
- **Paths:** `PLANKTOSCOPE_DATA_PATH` (images in `<data>/img`, captures in `<data>/captures`) and `PLANKTOSCOPE_HARDWARE_CONFIG` replace the hard-coded `/home/pi/...` paths. The defaults are unchanged.

| Direction | Topic | Payload |
|---|---|---|
| in | `imager/image` (it subscribes to `imager/#`) | `{"action": "image", "sleep", "volume", "nb_frame", "pump_direction"}`, `stop`, `pause`, `resume`, `settings`, `capture` |
| in | `imager/image/update_config` | `{"action": "update_config", "config": {...metadata}}` |
| out | `status/imager` (not retained, as upstream) | free-text status (`Ready`, `Started`, `Image 1/3 saved to …`, `Done`…), `{"type": "progress", …}`, `{"action": "capture", "jpeg", "dng"}` |
| out | `actuator/pump`, and in: `status/pump` | stop-flow drives the pump and waits for `Done` / `Interrupted` |
| out | `health/imager` (retained, Last Will) | `online` / `offline` |

In mock mode a full stop-flow acquisition works end to end (imager → pump → JPEGs + `metadata.json` under `/data/img/...`). The `capture` action doesn't work in mock: it uses picamera2 directly.

Hardware: the **Raspberry Pi HQ Camera (IMX477)** is reused.

TODO(imager):
- [ ] **picamera2 is Pi-only.** Bring up the IMX477 on the RK3588 (Rockchip ISP / V4L2 or libcamera rkisp1). Add a `RealRockCamera` with the `PiCamera` API and return it from `make_camera()`.
- [ ] Replace the H.264 → RTSP preview to mediamtx (`PiCamera.open`), and the direct-picamera2 DNG `capture` in `camera/mqtt.py`.
- [ ] Migrate to `planktosense_common.Service`. The threads and polling loops would then go away.
- [ ] HAT EEPROM serial (`/proc/device-tree/hat`) doesn't exist on the Rock.

---

*Upstream documentation follows (systemd / `just` instructions need Rock 5B adaptation).*

The PlanktoScope's imager

This is both:

* hardware controller for the camera
* pump/picture scheduler (see [`stopflow.py`](./stopflow.py))

## Usage

### Development

Install all dependencies including development tooling:

```sh
cd imager
just
```

Start controller for development:

```sh
cd imager
just dev
# make changes and restart
```
