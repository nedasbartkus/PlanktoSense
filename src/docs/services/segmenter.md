# segmenter

The segmenter code is unchanged upstream code. It runs as the `segmenter` service in [`compose.yaml`](../../compose.yaml), built from [`docker/segmenter.Dockerfile`](../../docker/segmenter.Dockerfile).
- Compose sets `MQTT_HOSTNAME=mosquitto` and `PLANKTOSCOPE_DATA_PATH=/data`.
- Topics: `segmenter/#` in; `status/segmenter`, `status/segmenter/object_id` and `status/segmenter/metric` out (see `contract/`).
- Images come from the SQLite database `<data>/plankto.db` (override with `PLANKTOSENSE_DB`). `{"action":"list_images"}` on `segmenter/segment` is answered on `status/segmenter/images`. `{"action":"segment","image_ids":[1,2],"settings":{"segmentationType":"classic"}}` segments those `image.image_id` rows; without `image_ids` it falls back to the upstream directory mode. `segmentationType` is `classic`, `ML-segmentation` or `both`.
- TODO(segmenter): it has no `health/segmenter` Last Will yet, so there's no compose healthcheck.
- Deployment and development notes: [`segmenter/README.md`](../../segmenter/README.md) (upstream).
