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

export function startClassicSegmentation() {
  return publish(
    "segmenter/segment",
    { action: "segment", settings: { segmentationType: "classic" } },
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
