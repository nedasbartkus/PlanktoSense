# controller.classifier

**PLACEHOLDER.** Plankton classification on the **RK3588 NPU** using RKNN (`rknn-toolkit-lite2` / `rknnlite`, ARM64 only). The mock HAL publishes random labels.

## Topics

| Direction | Topic | Payload |
|---|---|---|
| in | `sensor/classifier` | `start`, `stop`, `get-configuration`, `set-configuration`, `status` |
| out | `status/classifier` (retained) | `{"status": "idle" \| "starting" \| "running" \| "stopping" \| "error", "detail"?}` |
| out | `data/classifier` | data envelope, `values: {"label": str, "confidence": 0..1}` |
| out | `health/classifier` (retained, Last Will) | `online` / `offline` |

## HAL

[`hal.py`](../../controller/classifier/hal.py):
- `ClassifierHAL(SensorHAL)`, whose `read()` returns `{label, confidence}`.
- `MockClassifier`: random labels.
- `RealClassifier`: RKNN stub.

## TODO(classifier)

- [ ] Choose the model; convert it to `.rknn` (on a PC with rknn-toolkit2); store it under `/data/models/`.
- [ ] Change the input from a timer to segmenter output: `status/segmenter/object_id` and the object crops on `/data`. The classifier should then subscribe to the segmenter instead of using the `SensorService` sample loop. Also add the object id to the data payload and schema.
- [ ] Add a `devices:` entry for the NPU (`/dev/dri/renderD129` or `/dev/rknpu`), and the `rknnlite` wheel, in the hardware image.
