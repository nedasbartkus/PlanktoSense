# segmenter

The segmenter code is unchanged upstream code. It runs as the `segmenter` service in [`compose.yaml`](../../compose.yaml), built from [`docker/segmenter.Dockerfile`](../../docker/segmenter.Dockerfile).
- Compose sets `MQTT_HOSTNAME=mosquitto` and `PLANKTOSCOPE_DATA_PATH=/data`.
- Topics: `segmenter/#` in; `status/segmenter`, `status/segmenter/object_id` and `status/segmenter/metric` out (see `contract/`).
- TODO(segmenter): it has no `health/segmenter` Last Will yet, so there's no compose healthcheck.
- Deployment and development notes: [`segmenter/README.md`](../../segmenter/README.md) (upstream).
