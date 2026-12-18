import { For, Show, createSignal, onCleanup, onMount } from "solid-js"
import {
  client,
  publish,
  request,
  subscribe,
  unsubscribe,
} from "../../../lib/mqtt.js"
import styles from "../pages/mechatronics/styles.module.css"

const services = [
  { id: "pump", title: "Stepper pump", topic: "actuator/pump" },
  { id: "env-pump", title: "Environmental pump", topic: "actuator/env-pump" },
  { id: "bubbler", title: "Bubbler", topic: "actuator/bubbler" },
  { id: "light", title: "Imaging light", topic: "actuator/light" },
  { id: "focus", title: "Focus motor", topic: "actuator/focus" },
]

const statusTopics = services.map(({ id }) => `status/${id}`)
const healthTopics = services.map(({ id }) => `health/${id}`)
const watchedTopics = [...statusTopics, ...healthTopics]

const emergencyStops = [
  ["pump", "actuator/pump", { action: "stop" }],
  ["env-pump", "actuator/env-pump", { action: "stop" }],
  ["bubbler", "actuator/bubbler", { action: "off" }],
  ["light", "actuator/light", { action: "off" }],
  ["focus", "actuator/focus", { action: "stop" }],
]

const tabs = [
  { id: "pump", label: "Pump" },
  { id: "env-pump", label: "Env. pump" },
  { id: "bubbler", label: "Bubbler" },
  { id: "light", label: "Light" },
  { id: "stemlab", label: "STEMlab" },
  { id: "focus", label: "Focus" },
]

// The LP5814 firmware drives one LED at a time: lighting one switches the others off.
const stemlabLightChannels = [
  { channel: 1, label: "LED 1", detail: "OUT0 · J13" },
  { channel: 2, label: "LED 2", detail: "OUT1 · J12" },
  { channel: 3, label: "LED 3", detail: "OUT2 · J11" },
  { channel: 4, label: "LED 4", detail: "OUT3 · J10" },
]

function messageText(error) {
  if (typeof error === "string") return error
  return error?.message || JSON.stringify(error) || "Unknown error"
}

function numberField(value, label, min, max) {
  if (String(value).trim() === "") throw new Error(`${label} is required`)
  const parsed = Number(value)
  if (!Number.isFinite(parsed)) throw new Error(`${label} must be a number`)
  if (min !== undefined && parsed < min) {
    throw new Error(`${label} must be at least ${min}`)
  }
  if (max !== undefined && parsed > max) {
    throw new Error(`${label} must be at most ${max}`)
  }
  return parsed
}

function DevicePanel(props) {
  return (
    <section class="panel" style={{ display: props.hidden ? "none" : undefined }}>
      <div class="panel-heading">
        <h2>{props.title}</h2>
        <span class="status-pill">{props.health() || "Waiting"}</span>
      </div>
      <p class={styles.topic}>{props.topic}</p>
      {props.children}
      <Show when={props.pending() > 0}>
        <p class={styles.pending} role="status">
          Command in progress…
        </p>
      </Show>
      <Show when={props.error()}>
        <p class={styles.error} role="alert">
          {props.error()}
        </p>
      </Show>
      <Show when={props.result() !== undefined}>
        <p class={styles.result}>Last reply: {JSON.stringify(props.result())}</p>
      </Show>
      <details class={styles.telemetry}>
        <summary>Latest controller status</summary>
        <Show
          when={props.status()}
          fallback={<p class="muted">Waiting for retained status…</p>}
        >
          <pre>{JSON.stringify(props.status(), null, 2)}</pre>
        </Show>
      </details>
    </section>
  )
}

// All actuator test controls (pumps, bubbler, light, STEMlab LEDs, focus, stop-all).
// Shared by the Mechatronics and Preview pages.
export default function MechatronicsControls() {
  const [brokerState, setBrokerState] = createSignal("connecting")
  const [brokerError, setBrokerError] = createSignal("")
  const [statuses, setStatuses] = createSignal({})
  const [health, setHealth] = createSignal({})
  const [pending, setPending] = createSignal({})
  const [errors, setErrors] = createSignal({})
  const [results, setResults] = createSignal({})
  const [globalMessage, setGlobalMessage] = createSignal("")
  const [stemlabDeviceId, setStemlabDeviceId] = createSignal("demo")
  // Lit LED channel as last acknowledged by the STEMlab; null = unknown.
  const [stemlabActiveChannel, setStemlabActiveChannel] = createSignal(null)
  const [tab, setTab] = createSignal("pump")

  const [pumpDirection, setPumpDirection] = createSignal("FORWARD")
  const [pumpVolume, setPumpVolume] = createSignal("0.1")
  const [pumpFlowrate, setPumpFlowrate] = createSignal("5")
  const [pumpStepsPerMl, setPumpStepsPerMl] = createSignal("")

  const [envDirection, setEnvDirection] = createSignal("cw")
  const [envSpeed, setEnvSpeed] = createSignal("1")
  const [envDuration, setEnvDuration] = createSignal("")

  const [bubblerDirection, setBubblerDirection] = createSignal("FORWARD")
  const [bubblerValue, setBubblerValue] = createSignal("0.5")

  const [red, setRed] = createSignal("100")
  const [green, setGreen] = createSignal("100")
  const [blue, setBlue] = createSignal("100")
  const [flashDuration, setFlashDuration] = createSignal("0.1")
  const [strobeOnSec, setStrobeOnSec] = createSignal("0.1")
  const [strobeOffSec, setStrobeOffSec] = createSignal("0.1")
  const [strobeCycles, setStrobeCycles] = createSignal("")
  const [strobeDuration, setStrobeDuration] = createSignal("")

  const [focusDirection, setFocusDirection] = createSignal("UP")
  const [focusDistance, setFocusDistance] = createSignal("1")
  const [focusSpeed, setFocusSpeed] = createSignal("1")

  let mounted = true
  const listeners = []

  function onConnect() {
    setBrokerState("connecting")
    setBrokerError("")
    Promise.all(watchedTopics.map((topic) => subscribe(topic)))
      .then(() => {
        if (mounted) setBrokerState(client.connected ? "connected" : "disconnected")
      })
      .catch((error) => {
        console.error("Could not subscribe to actuator status", error)
        if (mounted) {
          setBrokerState("error")
          setBrokerError(messageText(error))
        }
      })
  }

  function onDisconnect() {
    setBrokerState("disconnected")
  }

  function onError(error) {
    setBrokerError(messageText(error))
    if (!client.connected) setBrokerState("error")
  }

  onMount(() => {
    for (const topic of statusTopics) {
      const id = topic.slice("status/".length)
      const handler = (message) =>
        setStatuses((current) => ({ ...current, [id]: message }))
      client.on(`message:${topic}`, handler)
      listeners.push([topic, handler])
    }
    for (const topic of healthTopics) {
      const id = topic.slice("health/".length)
      const handler = (message) =>
        setHealth((current) => ({
          ...current,
          [id]: typeof message === "string" ? message : String(message),
        }))
      client.on(`message:${topic}`, handler)
      listeners.push([topic, handler])
    }

    client.on("connect", onConnect)
    client.on("offline", onDisconnect)
    client.on("close", onDisconnect)
    client.on("error", onError)
    if (client.connected) onConnect()

    onCleanup(() => {
      mounted = false
      client.removeListener("connect", onConnect)
      client.removeListener("offline", onDisconnect)
      client.removeListener("close", onDisconnect)
      client.removeListener("error", onError)
      for (const [topic, handler] of listeners) {
        client.removeListener(`message:${topic}`, handler)
      }
      if (client.connected) {
        Promise.all(watchedTopics.map((topic) => unsubscribe(topic))).catch((error) => {
          console.error("Could not unsubscribe from actuator status", error)
        })
      }
    })
  })

  function isConnected() {
    return brokerState() === "connected" && client.connected
  }

  function isPending(id) {
    return (pending()[id] || 0) > 0
  }

  async function sendCommand(id, topic, payload) {
    if (!client.connected) {
      const error = "MQTT broker is disconnected"
      setErrors((current) => ({ ...current, [id]: error }))
      return { ok: false, error }
    }

    setErrors((current) => ({ ...current, [id]: "" }))
    setPending((current) => ({ ...current, [id]: (current[id] || 0) + 1 }))
    try {
      const result = await request(topic, payload)
      setResults((current) => ({ ...current, [id]: result }))
      return { ok: true, result }
    } catch (error) {
      const text = messageText(error)
      setErrors((current) => ({ ...current, [id]: text }))
      return { ok: false, error: text }
    } finally {
      setPending((current) => ({
        ...current,
        [id]: Math.max(0, (current[id] || 1) - 1),
      }))
    }
  }

  async function sendStemlabLight(channel) {
    const id = "stemlab-light"
    const deviceId = stemlabDeviceId().trim()
    if (!deviceId || /[\/+#]/.test(deviceId)) {
      const error = "STEMlab device ID must be one MQTT topic segment"
      setErrors((current) => ({ ...current, [id]: error }))
      return { ok: false, error }
    }
    if (!client.connected) {
      const error = "MQTT broker is disconnected"
      setErrors((current) => ({ ...current, [id]: error }))
      return { ok: false, error }
    }
    if (isPending(id)) {
      const error = "A STEMlab LED command is already in progress"
      setErrors((current) => ({ ...current, [id]: error }))
      return { ok: false, error }
    }

    const commandTopic = `actuator/stemlab-fpga/${deviceId}/light`
    const ackTopic = `status/stemlab-fpga/${deviceId}/light`
    const requestId = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
    let ackHandler
    let timeout

    setErrors((current) => ({ ...current, [id]: "" }))
    setPending((current) => ({ ...current, [id]: (current[id] || 0) + 1 }))
    try {
      const acknowledgement = await new Promise((resolve, reject) => {
        let settled = false
        const finish = (error, response) => {
          if (settled) return
          settled = true
          if (timeout !== undefined) clearTimeout(timeout)
          if (ackHandler) client.removeListener(`message:${ackTopic}`, ackHandler)
          if (error) reject(error)
          else resolve(response)
        }

        ackHandler = (message) => {
          if (message?.request_id !== requestId) return
          if (message.ok !== true) {
            finish(new Error(message.error || "STEMlab rejected the LED command"))
          } else if (message.light_channel !== channel) {
            finish(new Error("STEMlab acknowledged a different LED channel"))
          } else {
            finish(undefined, message)
          }
        }
        client.on(`message:${ackTopic}`, ackHandler)
        timeout = setTimeout(
          () => finish(new Error(`No STEMlab acknowledgement for channel ${channel}`)),
          5000,
        )

        subscribe(ackTopic)
          .then(() =>
            publish(
              commandTopic,
              { request_id: requestId, light_channel: channel },
              {},
              { qos: 1, retain: false },
            ),
          )
          .catch(finish)
      })
      setResults((current) => ({ ...current, [id]: acknowledgement }))
      setStemlabActiveChannel(acknowledgement.light_channel)
      return { ok: true, result: acknowledgement }
    } catch (error) {
      const text = messageText(error)
      setErrors((current) => ({ ...current, [id]: text }))
      // The STEMlab may have switched before the failure: state is no longer known.
      setStemlabActiveChannel(null)
      return { ok: false, error: text }
    } finally {
      if (timeout !== undefined) clearTimeout(timeout)
      if (ackHandler) client.removeListener(`message:${ackTopic}`, ackHandler)
      if (client.connected) {
        try {
          await unsubscribe(ackTopic)
        } catch (error) {
          console.error("Could not unsubscribe from STEMlab LED acknowledgement", error)
        }
      }
      setPending((current) => ({
        ...current,
        [id]: Math.max(0, (current[id] || 1) - 1),
      }))
    }
  }

  function submit(id, topic, createPayload) {
    try {
      return sendCommand(id, topic, createPayload())
    } catch (error) {
      const text = messageText(error)
      setErrors((current) => ({ ...current, [id]: text }))
      return Promise.resolve({ ok: false, error: text })
    }
  }

  function rgbPayload() {
    const redValue = numberField(red(), "Red", 0, 100) / 100
    const greenValue = numberField(green(), "Green", 0, 100) / 100
    const blueValue = numberField(blue(), "Blue", 0, 100) / 100

    // Swap red/blue to match the physical outputs shown on this test page.
    return {
      red: blueValue,
      green: greenValue,
      blue: redValue,
    }
  }

  async function readPumpConfiguration() {
    const response = await sendCommand("pump", "actuator/pump", {
      action: "get-configuration",
    })
    if (response.ok && response.result?.pump_steps_per_ml !== undefined) {
      setPumpStepsPerMl(String(response.result.pump_steps_per_ml))
    }
  }

  async function stopAll() {
    if (!client.connected) {
      setGlobalMessage("Cannot stop actuators while disconnected from MQTT.")
      return
    }
    setGlobalMessage("Sending stop commands…")
    const results = await Promise.all([
      ...emergencyStops.map(([id, topic, payload]) =>
        sendCommand(id, topic, payload),
      ),
      sendStemlabLight(0),
    ])
    const failed = results.filter((result) => !result.ok).length
    setGlobalMessage(
      failed === 0
        ? "Stop commands sent to all actuators and STEMlab LEDs."
        : `Stop commands sent; ${failed} command${failed === 1 ? "" : "s"} failed.`,
    )
  }

  const panelProps = (id) => ({
    health: () => health()[id],
    status: () => statuses()[id],
    pending: () => pending()[id] || 0,
    error: () => errors()[id],
    result: () => results()[id],
  })

  return (
    <>
      <p class="muted">
        Test the pumps, bubbler, imaging light, STEMlab spectroscopy LEDs, and focus motor.
        Confirm the instrument is safely set up before running actuators.
      </p>
      <p
        class={brokerState() === "connected" ? styles.connected : styles.disconnected}
        role={brokerState() === "error" ? "alert" : "status"}
      >
        MQTT: {brokerState()}
        <Show when={brokerError()}> · {brokerError()}</Show>
      </p>

      <div class="emergency-bar">
        <p>
          <strong>Stop all actuators</strong>
          <br />
          <span class="muted">
            Sends stop/off to both pumps, bubbler, imaging light, and focus motor.
          </span>
        </p>
        <button
          type="button"
          class="contrast"
          disabled={!isConnected()}
          onClick={stopAll}
        >
          Stop all
        </button>
      </div>
      <Show when={globalMessage()}>
        <p class={styles.globalMessage} role="status">
          {globalMessage()}
        </p>
      </Show>

      <div class={styles.tabs} role="tablist" aria-label="Actuators">
        <For each={tabs}>
          {({ id, label }) => (
            <button
              type="button"
              role="tab"
              classList={{ [styles.tabActive]: tab() === id }}
              aria-selected={tab() === id}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          )}
        </For>
      </div>

      <div class={styles.deviceGrid}>
        <DevicePanel
                  title="Stepper pump"
                  topic="actuator/pump"
                  hidden={tab() !== "pump"}
                  {...panelProps("pump")}
                >
          <label>
            Direction
            <select
              value={pumpDirection()}
              onChange={(event) => setPumpDirection(event.currentTarget.value)}
            >
              <option value="FORWARD">Forward</option>
              <option value="BACKWARD">Backward</option>
            </select>
          </label>
          <div class={styles.fieldGrid}>
            <label>
              Volume (mL)
              <input
                type="number"
                min="0.001"
                step="0.01"
                value={pumpVolume()}
                onInput={(event) => setPumpVolume(event.currentTarget.value)}
              />
            </label>
            <label>
              Flow rate (mL/min)
              <input
                type="number"
                min="0.001"
                step="0.1"
                value={pumpFlowrate()}
                onInput={(event) => setPumpFlowrate(event.currentTarget.value)}
              />
            </label>
          </div>
          <div class="control-row">
            <button
              type="button"
              disabled={!isConnected() || isPending("pump")}
              onClick={() =>
                submit("pump", "actuator/pump", () => ({
                  action: "move",
                  direction: pumpDirection(),
                  volume: numberField(pumpVolume(), "Volume", Number.MIN_VALUE),
                  flowrate: numberField(pumpFlowrate(), "Flow rate", Number.MIN_VALUE),
                }))
              }
            >
              Move pump
            </button>
            <button
              type="button"
              class="secondary"
              disabled={!isConnected()}
              onClick={() => sendCommand("pump", "actuator/pump", { action: "stop" })}
            >
              Stop
            </button>
          </div>
          <details class={styles.advanced}>
            <summary>Pump calibration</summary>
            <div class="control-row">
              <button
                type="button"
                class="outline"
                disabled={!isConnected() || isPending("pump")}
                onClick={readPumpConfiguration}
              >
                Read steps/mL
              </button>
            </div>
            <label>
              Steps per mL
              <input
                type="number"
                min="0.001"
                step="1"
                value={pumpStepsPerMl()}
                onInput={(event) => setPumpStepsPerMl(event.currentTarget.value)}
              />
            </label>
            <button
              type="button"
              class="outline"
              disabled={!isConnected() || isPending("pump")}
              onClick={() =>
                submit("pump", "actuator/pump", () => ({
                  action: "set-configuration",
                  pump_steps_per_ml: numberField(
                    pumpStepsPerMl(),
                    "Steps per mL",
                    Number.MIN_VALUE,
                  ),
                }))
              }
            >
              Save calibration
            </button>
          </details>
        </DevicePanel>

        <DevicePanel
          title="Environmental pump"
          topic="actuator/env-pump"
          hidden={tab() !== "env-pump"}
          {...panelProps("env-pump")}
        >
          <label>
            Direction
            <select
              value={envDirection()}
              onChange={(event) => setEnvDirection(event.currentTarget.value)}
            >
              <option value="cw">Clockwise</option>
              <option value="ccw">Counter-clockwise</option>
            </select>
          </label>
          <label>
            Speed (0–1)
            <input
              type="number"
              min="0"
              max="1"
              step="0.01"
              value={envSpeed()}
              onInput={(event) => setEnvSpeed(event.currentTarget.value)}
            />
          </label>
          <label>
            Duration in seconds (optional)
            <input
              type="number"
              min="0.001"
              step="0.1"
              placeholder="Until stopped"
              value={envDuration()}
              onInput={(event) => setEnvDuration(event.currentTarget.value)}
            />
          </label>
          <p class="muted">Leave duration blank to run continuously.</p>
          <div class="control-row">
            <button
              type="button"
              disabled={!isConnected() || isPending("env-pump")}
              onClick={() =>
                submit("env-pump", "actuator/env-pump", () => ({
                  action: "run",
                  direction: envDirection(),
                  speed: numberField(envSpeed(), "Speed", 0, 1),
                  ...(envDuration().trim()
                    ? {
                        duration: numberField(
                          envDuration(),
                          "Duration",
                          Number.MIN_VALUE,
                        ),
                      }
                    : {}),
                }))
              }
            >
              Run pump
            </button>
            <button
              type="button"
              class="secondary"
              disabled={!isConnected()}
              onClick={() =>
                sendCommand("env-pump", "actuator/env-pump", { action: "stop" })
              }
            >
              Stop
            </button>
          </div>
        </DevicePanel>

        <DevicePanel
                  title="Bubbler"
                  topic="actuator/bubbler"
                  hidden={tab() !== "bubbler"}
                  {...panelProps("bubbler")}
                >
          <label>
            Direction
            <select
              value={bubblerDirection()}
              onChange={(event) => setBubblerDirection(event.currentTarget.value)}
            >
              <option value="FORWARD">Forward</option>
              <option value="BACKWARD">Backward</option>
            </select>
          </label>
          <label>
            Intensity ({bubblerValue()})
            <input
              type="range"
              min="0"
              max="1"
              step="0.01"
              value={bubblerValue()}
              onInput={(event) => setBubblerValue(event.currentTarget.value)}
            />
          </label>
          <div class="control-row">
            <button
              type="button"
              disabled={!isConnected() || isPending("bubbler")}
              onClick={() =>
                submit("bubbler", "actuator/bubbler", () => ({
                  action: "on",
                  direction: bubblerDirection(),
                  value: numberField(bubblerValue(), "Intensity", 0, 1),
                }))
              }
            >
              Set bubbler
            </button>
            <button
              type="button"
              class="secondary"
              disabled={!isConnected()}
              onClick={() =>
                sendCommand("bubbler", "actuator/bubbler", { action: "off" })
              }
            >
              Off
            </button>
          </div>
        </DevicePanel>

        <DevicePanel
                  title="Imaging light"
                  topic="actuator/light"
                  hidden={tab() !== "light"}
                  {...panelProps("light")}
                >
          <div class={styles.rgbFields}>
            <label>
              Blue (%)
              <input
                type="number"
                min="0"
                max="100"
                step="1"
                value={blue()}
                onInput={(event) => setBlue(event.currentTarget.value)}
              />
            </label>
            <label>
              Green (%)
              <input
                type="number"
                min="0"
                max="100"
                step="1"
                value={green()}
                onInput={(event) => setGreen(event.currentTarget.value)}
              />
            </label>
            <label>
              Red (%)
              <input
                type="number"
                min="0"
                max="100"
                step="1"
                value={red()}
                onInput={(event) => setRed(event.currentTarget.value)}
              />
            </label>
          </div>
          <div class="control-row">
            <button
              type="button"
              disabled={!isConnected() || isPending("light")}
              onClick={() =>
                submit("light", "actuator/light", () => ({
                  action: "set-rgb",
                  ...rgbPayload(),
                }))
              }
            >
              Set constant RGB
            </button>
            <button
              type="button"
              class="secondary"
              disabled={!isConnected()}
              onClick={() => sendCommand("light", "actuator/light", { action: "off" })}
            >
              Off
            </button>
          </div>
          <div class={styles.fieldGrid}>
            <label>
              Flash duration (seconds)
              <input
                type="number"
                min="0.001"
                step="0.01"
                value={flashDuration()}
                onInput={(event) => setFlashDuration(event.currentTarget.value)}
              />
            </label>
            <button
              type="button"
              disabled={!isConnected() || isPending("light")}
              onClick={() =>
                submit("light", "actuator/light", () => ({
                  action: "flash",
                  ...rgbPayload(),
                  duration: numberField(
                    flashDuration(),
                    "Flash duration",
                    Number.MIN_VALUE,
                  ),
                }))
              }
            >
              Flash once
            </button>
          </div>
          <div class={styles.fieldGrid}>
            <label>
              On time (seconds)
              <input
                type="number"
                min="0.001"
                step="0.01"
                value={strobeOnSec()}
                onInput={(event) => setStrobeOnSec(event.currentTarget.value)}
              />
            </label>
            <label>
              Off time (seconds)
              <input
                type="number"
                min="0.001"
                step="0.01"
                value={strobeOffSec()}
                onInput={(event) => setStrobeOffSec(event.currentTarget.value)}
              />
            </label>
          </div>
          <div class={styles.fieldGrid}>
            <label>
              Stop after cycles (optional)
              <input
                type="number"
                min="1"
                step="1"
                value={strobeCycles()}
                onInput={(event) => setStrobeCycles(event.currentTarget.value)}
              />
            </label>
            <label>
              Stop after seconds (optional)
              <input
                type="number"
                min="0.001"
                step="0.1"
                value={strobeDuration()}
                onInput={(event) => setStrobeDuration(event.currentTarget.value)}
              />
            </label>
          </div>
          <div class="control-row">
            <button
              type="button"
              disabled={!isConnected() || isPending("light")}
              onClick={() =>
                submit("light", "actuator/light", () => {
                  if (strobeCycles().trim() && strobeDuration().trim()) {
                    throw new Error("Choose either a cycle count or duration")
                  }
                  const cycles = strobeCycles().trim()
                    ? numberField(strobeCycles(), "Cycles", 1)
                    : undefined
                  if (cycles !== undefined && !Number.isInteger(cycles)) {
                    throw new Error("Cycles must be a whole number")
                  }
                  return {
                    action: "strobe",
                    ...rgbPayload(),
                    on_sec: numberField(strobeOnSec(), "On time", Number.MIN_VALUE),
                    off_sec: numberField(strobeOffSec(), "Off time", Number.MIN_VALUE),
                    ...(cycles !== undefined ? { cycles } : {}),
                    ...(strobeDuration().trim()
                      ? {
                          duration: numberField(
                            strobeDuration(),
                            "Strobe duration",
                            Number.MIN_VALUE,
                          ),
                        }
                      : {}),
                  }
                })
              }
            >
              Start strobe
            </button>
          </div>
          <p class="muted">Leave both stop fields blank to strobe until stopped.</p>
        </DevicePanel>

        <section class="panel" style={{ display: tab() !== "stemlab" ? "none" : undefined }}>
          <div class="panel-heading">
            <h2>STEMlab spectroscopy LEDs</h2>
          </div>
          <p class={styles.topic}>
            actuator/stemlab-fpga/{stemlabDeviceId().trim() || "<device_id>"}/light
          </p>
          <label>
            STEMlab device ID
            <input
              value={stemlabDeviceId()}
              onInput={(event) => {
                setStemlabDeviceId(event.currentTarget.value)
                setStemlabActiveChannel(null)
              }}
              disabled={isPending("stemlab-light")}
            />
          </label>
          <p class="muted">
            Must match the STEMlab publisher device ID. Click an LED to switch it on,
            click it again to switch it off. Only one LED can be lit at a time.
          </p>
          <div class={styles.ledGrid} role="group" aria-label="STEMlab spectroscopy LEDs">
            <For each={stemlabLightChannels}>
              {({ channel, label, detail }) => {
                const isOn = () => stemlabActiveChannel() === channel
                return (
                  <button
                    type="button"
                    class={`${styles.ledToggle} ${isOn() ? styles.ledOn : ""}`}
                    aria-pressed={isOn()}
                    disabled={!isConnected() || isPending("stemlab-light")}
                    onClick={() => sendStemlabLight(isOn() ? 0 : channel)}
                  >
                    <span class={styles.ledDot} aria-hidden="true" />
                    <span class={styles.ledLabel}>{label}</span>
                    <span class={styles.ledDetail}>{detail}</span>
                    <span class={styles.ledState}>{isOn() ? "On" : "Off"}</span>
                  </button>
                )
              }}
            </For>
          </div>
          <p class={styles.ledSummary} role="status">
            <Show
              when={!isPending("stemlab-light")}
              fallback={<span class={styles.pending}>Waiting for STEMlab acknowledgement…</span>}
            >
              {stemlabActiveChannel() === null
                ? "LED state unknown until the first command."
                : stemlabActiveChannel() === 0
                  ? "All LEDs off."
                  : `LED ${stemlabActiveChannel()} is on.`}
            </Show>
          </p>
          <Show when={errors()["stemlab-light"]}>
            <p class={styles.error} role="alert">
              {errors()["stemlab-light"]}
            </p>
          </Show>
          <Show when={results()["stemlab-light"]}>
            <p class={styles.result}>
              Last acknowledgement: {JSON.stringify(results()["stemlab-light"])}
            </p>
          </Show>
        </section>

        <DevicePanel
                  title="Focus motor"
                  topic="actuator/focus"
                  hidden={tab() !== "focus"}
                  {...panelProps("focus")}
                >
          <label>
            Direction
            <select
              value={focusDirection()}
              onChange={(event) => setFocusDirection(event.currentTarget.value)}
            >
              <option value="UP">Up</option>
              <option value="DOWN">Down</option>
            </select>
          </label>
          <div class={styles.fieldGrid}>
            <label>
              Distance (mm, max 45)
              <input
                type="number"
                min="0.001"
                max="45"
                step="0.1"
                value={focusDistance()}
                onInput={(event) => setFocusDistance(event.currentTarget.value)}
              />
            </label>
            <label>
              Speed (mm/s)
              <input
                type="number"
                min="0.001"
                step="0.1"
                value={focusSpeed()}
                onInput={(event) => setFocusSpeed(event.currentTarget.value)}
              />
            </label>
          </div>
          <div class="control-row">
            <button
              type="button"
              disabled={!isConnected() || isPending("focus")}
              onClick={() =>
                submit("focus", "actuator/focus", () => ({
                  action: "move",
                  direction: focusDirection(),
                  distance: numberField(focusDistance(), "Distance", Number.MIN_VALUE, 45),
                  speed: numberField(focusSpeed(), "Speed", Number.MIN_VALUE),
                }))
              }
            >
              Move focus
            </button>
            <button
              type="button"
              class="secondary"
              disabled={!isConnected()}
              onClick={() => sendCommand("focus", "actuator/focus", { action: "stop" })}
            >
              Stop
            </button>
          </div>
          <p class="muted">
            Focus movement is relative and open-loop; check stage clearance before moving.
          </p>
        </DevicePanel>
      </div>


    </>
  )
}
