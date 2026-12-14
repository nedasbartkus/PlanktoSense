import { For, Show, createSignal, onCleanup, onMount } from "solid-js"
import PageLayout from "../../components/PageLayout.jsx"
import {
  client,
  subscribe,
  unsubscribe,
} from "../../../../lib/mqtt.js"

const sensors = [
  { id: "ph", label: "pH" },
  { id: "salinity", label: "Salinity" },
  { id: "oxygen", label: "Dissolved oxygen" },
]

const metrics = [
  { id: "ph", label: "pH", sensor: "ph", key: "ph" },
  { id: "salinity", label: "Salinity", sensor: "salinity", key: "salinity" },
  { id: "oxygen", label: "Dissolved oxygen", sensor: "oxygen", key: "o2" },
  {
    id: "temperature",
    label: "Temperature",
    sensor: "oxygen",
    key: "temperature",
  },
]

const topics = sensors.flatMap(({ id }) => [
  `data/${id}`,
  `status/${id}`,
  `health/${id}`,
])

// VITE_GRAFANA_PORT is injected by the frontend image build from GRAFANA_PORT in compose.yaml.
const GRAFANA_PORT = import.meta.env.VITE_GRAFANA_PORT || "3001"
const GRAFANA_DASHBOARD_PATH =
  "/d/planktosense-live/live-sensors?kiosk=tv&refresh=5s&theme=dark"

function grafanaDashboardUrl() {
  if (typeof window === "undefined") return ""
  return `${window.location.protocol}//${window.location.hostname}:${GRAFANA_PORT}${GRAFANA_DASHBOARD_PATH}`
}

function formatTimestamp(timestamp) {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime())
    ? "Timestamp unavailable"
    : date.toLocaleString()
}

function displayValue(value) {
  return typeof value === "number" && Number.isFinite(value)
    ? new Intl.NumberFormat(undefined, {
        maximumSignificantDigits: 6,
      }).format(value)
    : "—"
}

export default function Dashboard() {
  const [samples, setSamples] = createSignal({})
  const [serviceStatuses, setServiceStatuses] = createSignal({})
  const [health, setHealth] = createSignal({})
  const [mqttState, setMqttState] = createSignal(
    client.connected ? "connected" : "connecting",
  )
  const [mqttError, setMqttError] = createSignal("")
  const [runState, setRunState] = createSignal("No active run")
  const [runName, setRunName] = createSignal("Demo run")
  const listeners = []
  let mounted = true

  function onMessage(sensor, kind, message) {
    if (kind === "data") {
      if (
        !message ||
        typeof message !== "object" ||
        typeof message.t !== "string" ||
        !message.values ||
        typeof message.values !== "object" ||
        !message.unit ||
        typeof message.unit !== "object"
      ) {
        console.error(`Invalid sensor data received for ${sensor}`, message)
        return
      }
      setSamples((current) => ({ ...current, [sensor]: message }))
    } else if (kind === "status") {
      setServiceStatuses((current) => ({ ...current, [sensor]: message }))
    } else {
      const state =
        typeof message === "string"
          ? message
          : message?.toString?.() ?? String(message)
      setHealth((current) => ({ ...current, [sensor]: state }))
    }
  }

  function handleConnect() {
    setMqttState("connecting")
    setMqttError("")
    Promise.all(topics.map((topic) => subscribe(topic)))
      .then(() => {
        if (mounted) {
          setMqttState(client.connected ? "connected" : "disconnected")
        }
      })
      .catch((error) => {
        console.error("Could not subscribe to sensor readings", error)
        if (mounted) {
          setMqttState("error")
          setMqttError(error instanceof Error ? error.message : String(error))
        }
      })
  }

  function handleDisconnect() {
    setMqttState("disconnected")
  }

  onMount(() => {
    for (const { id } of sensors) {
      for (const kind of ["data", "status", "health"]) {
        const topic = `${kind}/${id}`
        const handler = (message) => onMessage(id, kind, message)
        client.on(`message:${topic}`, handler)
        listeners.push([topic, handler])
      }
    }

    client.on("connect", handleConnect)
    client.on("offline", handleDisconnect)
    client.on("close", handleDisconnect)
    if (client.connected) handleConnect()

    onCleanup(() => {
      mounted = false
      client.removeListener("connect", handleConnect)
      client.removeListener("offline", handleDisconnect)
      client.removeListener("close", handleDisconnect)
      for (const [topic, handler] of listeners) {
        client.removeListener(`message:${topic}`, handler)
      }
      if (client.connected) {
        Promise.all(topics.map((topic) => unsubscribe(topic))).catch((error) => {
          console.error("Could not unsubscribe from sensor readings", error)
        })
      }
    })
  })

  function sensorState(id) {
    const status = serviceStatuses()[id]
    if (health()[id] === "offline") return "Offline"
    if (status?.status === "error") return "Error"
    if (status?.status) return status.status
    if (health()[id] === "online") return "Online"
    return "Waiting"
  }

  function startRun() {
    setRunState("Running")
  }

  function stopRun() {
    setRunState("Stopped")
  }

  return (
    <PageLayout title="Dashboard">
      <a class="action-card" href="/preview" style={{ "margin-bottom": "1rem" }}>
        <h2>Live camera preview</h2>
        <p>
          Open the existing camera stream with zoom, fullscreen, image capture,
          light intensity, and bubbler controls.
        </p>
        <span>Open Preview →</span>
      </a>

      <section class="panel grafana-panel" aria-labelledby="grafana-heading">
        <div class="panel-heading">
          <h2 id="grafana-heading">Live sensor history</h2>
          <a
            class="outline"
            href={grafanaDashboardUrl()}
            target="_blank"
            rel="noopener noreferrer"
          >
            Open in Grafana →
          </a>
        </div>
        <iframe
          class="grafana-frame"
          src={grafanaDashboardUrl()}
          title="Live sensors Grafana dashboard"
          loading="lazy"
          allow="fullscreen"
        />
        <p class="muted">
          Historical charts from Prometheus. If the panel is blank, check that
          Grafana is running on port {GRAFANA_PORT} and allows embedding.
        </p>
      </section>

      <section class="metric-grid" aria-label="Live sensor readings">
        <For each={metrics}>
          {(metric) => {
            const sample = () => samples()[metric.sensor]
            const value = () => sample()?.values?.[metric.key]
            const unit = () => sample()?.unit?.[metric.key]

            return (
              <article class="metric-card">
                <span class="metric-label">{metric.label}</span>
                <strong class="metric-value">{displayValue(value())}</strong>
                <span class="metric-note">{unit() || "Unit unavailable"}</span>
                <Show
                  when={sample()?.t}
                  fallback={
                    <span class="metric-note">
                      Waiting for first sample · {sensorState(metric.sensor)}
                    </span>
                  }
                >
                  <time class="metric-note" dateTime={sample().t}>
                    {formatTimestamp(sample().t)}
                  </time>
                </Show>
              </article>
            )
          }}
        </For>
      </section>

      <Show when={mqttState() !== "connected"}>
        <p class="muted" role={mqttState() === "error" ? "alert" : "status"}>
          {mqttState() === "error"
            ? `Sensor connection error: ${mqttError()}`
            : mqttState() === "disconnected"
              ? "Disconnected from the sensor broker."
              : "Connecting to the sensor broker…"}
        </p>
      </Show>

      <div class="panel-grid">
        <section class="panel">
          <div class="panel-heading">
            <h2>Run control</h2>
            <span class="status-pill">{runState()}</span>
          </div>
          <label for="run-name">Run name</label>
          <input
            id="run-name"
            value={runName()}
            onInput={(event) => setRunName(event.currentTarget.value)}
          />
          <p class="muted">Controls update this demo page only.</p>
          <div class="control-row">
            <button onClick={startRun} disabled={runState() === "Running"}>
              Start run
            </button>
            <button
              class="secondary"
              onClick={() => setRunState("Paused")}
              disabled={runState() !== "Running"}
            >
              Pause
            </button>
            <button class="outline" onClick={stopRun}>
              Stop
            </button>
          </div>
        </section>

        <section class="panel">
          <div class="panel-heading">
            <h2>Sensor services</h2>
          </div>
          <ul class="sensor-list">
            <For each={sensors}>
              {({ id, label }) => (
                <li>
                  <span>{label}</span>
                  <span class="status-pill">{sensorState(id)}</span>
                </li>
              )}
            </For>
          </ul>
          <p class="muted">
            Readings are displayed without starting sensor acquisition.
          </p>
        </section>
      </div>

      <div class="emergency-bar" role="group" aria-label="Emergency controls">
        <p>
          <strong>Emergency stop</strong>
          <br />
          <span class="muted">
            Stops the demo run state; no hardware is controlled.
          </span>
        </p>
        <button class="contrast" onClick={stopRun}>
          Emergency stop
        </button>
      </div>
      <Show when={runState() === "Running"}>
        <p role="status">
          “{runName() || "Unnamed run"}” is running in demo mode.
        </p>
      </Show>
    </PageLayout>
  )
}
