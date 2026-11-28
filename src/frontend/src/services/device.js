import { client, request, watch as watchTopic } from "../../../lib/mqtt.js"

export { client }

export function startLight(config) {
  return request("light", { action: "on", ...config })
}

export function startBubbler(config) {
  return request("actuator/bubbler", { action: "on", ...config })
}

export function watch(topic) {
  return watchTopic(topic)
}
