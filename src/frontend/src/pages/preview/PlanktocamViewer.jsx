import { createSignal, For, onCleanup, onMount } from "solid-js"
import { makeUrl } from "../../helpers.js"
import styles from "./PlanktocamViewer.module.css"

const zoomLevels = [1, 2, 4]

const motorDefaults = {
  addr: "0x02",
  mm: 0.5,
  direction: "fwd",
  speed: 4000,
  duration: 0.4,
  irun: 1,
  ihold: 1,
  lead_mm: 0.5,
  steps_per_rev: 20,
  mres: 4,
  vactual_scale: 1.4,
}

async function api(path, body) {
  const response = await fetch(makeUrl(path), {
    method: body === undefined ? "GET" : "POST",
    headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  let result = {}
  try {
    result = await response.json()
  } catch {
    // Some endpoints may return an empty body; the status is still useful.
  }
  if (!response.ok && !result.ok) {
    throw new Error(result.error || `Request failed (${response.status})`)
  }
  return result
}

function metric(label, value) {
  return (
    <div class={styles.metric}>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  )
}

export default function PlanktocamViewer(props) {
  const [camera, setCamera] = createSignal({})
  const [recording, setRecording] = createSignal({
    recording: false,
    file: "",
    elapsed: 0,
  })
  const [zoom, setZoom] = createSignal(1)
  const [message, setMessage] = createSignal("")
  const [busy, setBusy] = createSignal(false)
  const [motor, setMotor] = createSignal({ ...motorDefaults })
  const [motorOutput, setMotorOutput] = createSignal("")

  let stage

  function setField(name, value) {
    setMotor((current) => ({ ...current, [name]: value }))
  }

  async function refresh() {
    try {
      const [status, recordStatus] = await Promise.all([
        api("/api/cam/status"),
        api("/api/record/status"),
      ])
      setCamera(status)
      setRecording(recordStatus)
      if (typeof status.zoom === "number") setZoom(status.zoom)
    } catch (error) {
      setMessage(`Camera status unavailable: ${error.message}`)
    }
  }

  onMount(() => {
    void refresh()
    const timer = window.setInterval(() => void refresh(), 400)
    onCleanup(() => window.clearInterval(timer))
  })

  async function run(action, label) {
    setBusy(true)
    setMessage(`${label}…`)
    try {
      const result = await action()
      setMessage(`${label} complete`)
      await refresh()
      return result
    } catch (error) {
      setMessage(`${label} failed: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  function changeZoom(value) {
    setZoom(value)
    void run(
      () => api("/api/cam/view", { zoom: value, fx: 0.5, fy: 0.5 }),
      `Zoom ${value}x`,
    )
  }

  function onImageClick(event) {
    const rect = event.currentTarget.getBoundingClientRect()
    const fx = Math.min(
      1,
      Math.max(0, (event.clientX - rect.left) / rect.width),
    )
    const fy = Math.min(
      1,
      Math.max(0, (event.clientY - rect.top) / rect.height),
    )
    void run(
      () => api("/api/cam/view", { zoom: zoom(), fx, fy }),
      "Move camera view",
    )
  }

  function motorBody(direction) {
    const value = motor()
    return {
      addr: value.addr,
      mm: Number(value.mm),
      direction: direction ?? value.direction,
      speed: Number(value.speed),
      duration: Number(value.duration),
      irun: Number(value.irun),
      ihold: Number(value.ihold),
      lead_mm: Number(value.lead_mm),
      steps_per_rev: Number(value.steps_per_rev),
      mres: Number(value.mres),
      vactual_scale: Number(value.vactual_scale),
    }
  }

  async function motorCommand(command, withMotion) {
    const result = await run(async () => {
      const body = withMotion ? motorBody() : { addr: motor().addr }
      const response = await api(`/api/motor/${command}`, body)
      setMotorOutput(
        typeof response.output === "string"
          ? response.output
          : JSON.stringify(response),
      )
      return response
    }, `Motor ${command}`)
    return result
  }

  function snapshotName(file) {
    if (!file) return ""
    return String(file).split(/[\\/]/).at(-1)
  }

  return (
    <div class={`stage ${styles.stage} ${props.class ?? ""}`} ref={stage}>
      <img
        class={styles.image}
        src={makeUrl("/stream.mjpg").toString()}
        alt="Live PlanktoCam stream"
        onClick={onImageClick}
      />

      <div class={styles.overlayTop}>
        <span class={styles.source}>{camera().source || "PlanktoCam"}</span>
        <div class={styles.metrics}>
          {metric("Sharpness", camera().sharpness ?? "—")}
          {metric("Peak", camera().peak ?? "—")}
          {metric("Clipped", `${camera().clipped_pct ?? "—"}%`)}
          {metric("Exposure", `${camera().exposure_us ?? "—"} µs`)}
          {metric("Gain", camera().gain ?? "—")}
          {metric("EV", camera().ev ?? "—")}
        </div>
      </div>

      <div class={styles.zoomBar} aria-label="Camera zoom">
        <For each={zoomLevels}>
          {(value) => (
            <button
              type="button"
              classList={{ [styles.selected]: zoom() === value }}
              aria-pressed={zoom() === value}
              disabled={busy()}
              onClick={() => changeZoom(value)}
            >
              {value}x
            </button>
          )}
        </For>
      </div>

      <div class={styles.controls}>
        <div class={styles.controlRow}>
          <button
            type="button"
            disabled={busy()}
            onClick={() => void run(() => api("/api/cam/auto-ev", {}), "Auto EV")}
          >
            Auto EV
          </button>
          <button
            type="button"
            disabled={busy()}
            onClick={async () => {
              const result = await run(
                () => api("/save-frame", {}),
                "Save snapshot",
              )
              if (result?.file) setMessage(`Saved ${snapshotName(result.file)}`)
            }}
          >
            Save snapshot
          </button>
          <button
            type="button"
            disabled={busy() || recording().recording}
            onClick={() =>
              void run(() => api("/api/record/start", {}), "Start recording")
            }
          >
            Record
          </button>
          <button
            type="button"
            disabled={busy() || !recording().recording}
            onClick={() =>
              void run(() => api("/api/record/stop", {}), "Stop recording")
            }
          >
            Stop
          </button>
        </div>

        <details class={styles.motorPanel}>
          <summary>TMC2209 motor</summary>
          <div class={styles.motorGrid}>
            <label>
              Address
              <input
                value={motor().addr}
                onInput={(event) => setField("addr", event.currentTarget.value)}
              />
            </label>
            <label>
              Distance (mm)
              <input
                type="number"
                step="0.1"
                value={motor().mm}
                onInput={(event) =>
                  setField("mm", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Direction
              <select
                value={motor().direction}
                onChange={(event) =>
                  setField("direction", event.currentTarget.value)
                }
              >
                <option value="fwd">Forward</option>
                <option value="rev">Reverse</option>
              </select>
            </label>
            <label>
              Speed
              <input
                type="number"
                value={motor().speed}
                onInput={(event) =>
                  setField("speed", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Duration (s)
              <input
                type="number"
                step="0.1"
                value={motor().duration}
                onInput={(event) =>
                  setField("duration", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Irun
              <input
                type="number"
                value={motor().irun}
                onInput={(event) =>
                  setField("irun", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Ihold
              <input
                type="number"
                value={motor().ihold}
                onInput={(event) =>
                  setField("ihold", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Lead (mm)
              <input
                type="number"
                step="0.1"
                value={motor().lead_mm}
                onInput={(event) =>
                  setField("lead_mm", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Steps/rev
              <input
                type="number"
                value={motor().steps_per_rev}
                onInput={(event) =>
                  setField("steps_per_rev", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Microsteps
              <input
                type="number"
                value={motor().mres}
                onInput={(event) =>
                  setField("mres", Number(event.currentTarget.value))
                }
              />
            </label>
            <label>
              Vactual scale
              <input
                type="number"
                step="0.1"
                value={motor().vactual_scale}
                onInput={(event) =>
                  setField("vactual_scale", Number(event.currentTarget.value))
                }
              />
            </label>
          </div>
          <div class={styles.controlRow}>
            <button
              type="button"
              disabled={busy()}
              onClick={() => void motorCommand("status", false)}
            >
              Status
            </button>
            <button
              type="button"
              disabled={busy()}
              onClick={() => void motorCommand("stop", false)}
            >
              Stop
            </button>
            <button
              type="button"
              disabled={busy()}
              onClick={() => void motorCommand("nudge", true)}
            >
              Nudge
            </button>
            <button
              type="button"
              disabled={busy()}
              onClick={() => void motorCommand("run", true)}
            >
              Run
            </button>
          </div>
          <pre class={styles.motorOutput}>{motorOutput()}</pre>
        </details>
      </div>

      <div class={styles.statusRow}>
        <span role="status">{message()}</span>
        <span>
          {recording().recording
            ? `Recording ${recording().file} · ${recording().elapsed}s`
            : "Idle"}
        </span>
      </div>
    </div>
  )
}
