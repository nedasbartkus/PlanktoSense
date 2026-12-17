import {
  client,
  publish,
  request,
  watch as watchTopic,
} from "../../../lib/mqtt.js"

export { client }

export function startLight(config) {
  return request("light", { action: "on", ...config })
}

export function startBubbler(config) {
  return request("actuator/bubbler", { action: "on", ...config })
}

export function listSegmenterImages() {
  return publish("segmenter/segment", { action: "list_images" }, {}, { qos: 1 })
}

// segmentationType: "classic" | "ML-segmentation" | "both"
export function startSegmentation(imageIds, segmentationType, classify = false) {
  return publish(
    "segmenter/segment",
    {
      action: "segment",
      image_ids: imageIds,
      settings: { segmentationType, classify },
    },
    {},
    { qos: 1 },
  )
}

export function stopSegmentation() {
  return publish("segmenter/segment", { action: "stop" }, {}, { qos: 1 })
}

export function watch(topic) {
  return watchTopic(topic)
}
