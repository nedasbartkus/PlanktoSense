import { createSignal, onCleanup, onMount } from "solid-js"
import { makeUrl } from "../../helpers.js"
import styles from "./PlanktocamViewer.module.css"

function exposureLabel(us) {
  if (!us) return "Auto"
  const seconds = us / 1e6
  return seconds >= 0.1
    ? `${seconds.toFixed(2)} s`
    : `1/${Math.round(1 / seconds)} s`
}

export default function PlanktocamViewer() {
  const [camera, setCamera] = createSignal(null)
  const [connection, setConnection] = createSignal("connecting")
  const [streamUrl, setStreamUrl] = createSignal(
    makeUrl("/stream.mjpg").toString(),
  )
  const [streamStamp, setStreamStamp] = createSignal(Date.now())
  const [zoom, setZoom] = createSignal(1)
  const [message, setMessage] = createSignal("Ready.")
  const [busy, setBusy] = createSignal(false)
  const [recording, setRecording] = createSignal({
    recording: false,
    file: "",
    elapsed: 0,
  })
  const [motor, setMotor] = createSignal({
    addr: "0x02",
    mm: "",
    speed: "4000",
    duration: "0.4",
    irun: "1",
    ihold: "1",
    lead_mm: "0.5",
    steps_per_rev: "20",
    mres: "4",
    vactual_scale: "1.4",
  })
  const [motorLog, setMotorLog] = createSignal("Motor idle.")
  const [motorBusy, setMotorBusy] = createSignal(false)

  let stageRef
  let pollTimer
  let recTimer
  let recStartTs = 0

  async function api(path, body) {
    const response = await fetch(makeUrl(path), {
      method: body === undefined ? "GET" : "POST",
      headers: body === undefined ? undefined : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
    })
    const result = await response.json().catch(() => ({}))
    if (!response.ok && !result.ok) {
      throw new Error(result.error || `${path}: ${response.status}`)
    }
    return result
  }

  async function refresh() {
    try {
      const cam = await api("/api/cam/status")
      setCamera(cam)
      if (cam.zoom != null) setZoom(Number(cam.zoom) || 1)
    } catch {
      // The camera card simply keeps its last known state when offline.
    }
    try {
      const rec = await api("/api/record/status")
      setRecording(rec)
      if (rec.recording) {
        recStartTs = Date.now() - (rec.elapsed || 0) * 1000
      }
    } catch {
      // Recording status is optional.
    }
  }

  onMount(() => {
    refresh()
    pollTimer = setInterval(refresh, 400)
  })
  onCleanup(() => {
    clearInterval(pollTimer)
    clearInterval(recTimer)
  })

  const streamSrc = () => {
    const base = streamUrl().trim() || makeUrl("/stream.mjpg").toString()
    const separator = base.includes("?") ? "&" : "?"
    return `${base}${separator}t=${streamStamp()}`
  }

  function reconnect() {
    setConnection("connecting")
    setStreamStamp(Date.now())
  }

  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      stageRef?.requestFullscreen?.().catch(() => {})
    } else {
      document.exitFullscreen?.()
    }
  }

  async function setCameraView(payload) {
    const state = await api("/api/cam/view", payload)
    setCamera(state)
    if (state.zoom != null) setZoom(Number(state.zoom) || 1)
    return state
  }

  async function selectZoom(value) {
    setBusy(true)
    try {
      const state = await setCameraView({ zoom: value })
      setMessage(`Zoom set to ${state.zoom ?? value}×`)
    } catch (error) {
      setMessage(`Zoom error: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function onStreamClick(event) {
    const rect = event.currentTarget.getBoundingClientRect()
    if (!rect.width || !rect.height) return
    const fx = Math.min(Math.max((event.clientX - rect.left) / rect.width, 0), 1)
    const fy = Math.min(Math.max((event.clientY - rect.top) / rect.height, 0), 1)
    const targetZoom = zoom() === 1 ? 2 : zoom()
    setBusy(true)
    try {
      const state = await setCameraView({ zoom: targetZoom, fx, fy })
      setMessage(
        `Zoom ${state.zoom ?? targetZoom}× centered at (${fx.toFixed(2)}, ${fy.toFixed(2)})`,
      )
    } catch (error) {
      setMessage(`Zoom error: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function runAutoEv() {
    setBusy(true)
    setMessage("Running camera Auto-EV…")
    try {
      const result = await api("/api/cam/auto-ev")
      if (result.status) {
        setCamera(result.status)
        if (result.status.zoom != null) setZoom(Number(result.status.zoom) || 1)
      }
      setMessage(
        `Auto-EV done: EV=${result.ev}, clipped=${Number(result.clipped_pct ?? 0).toFixed(1)}%`,
      )
    } catch (error) {
      setMessage(`Auto-EV error: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function saveSnapshot() {
    setBusy(true)
    setMessage("Saving frame…")
    try {
      const result = await api("/save-frame")
      setMessage(`Saved: ${result.file}`)
    } catch (error) {
      setMessage(`Error: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function startRecording() {
    setBusy(true)
    setMessage("Starting video recording…")
    try {
      const result = await api("/api/record/start")
      setRecording({ recording: true, file: result.file || "", elapsed: 0 })
      recStartTs = Date.now()
      clearInterval(recTimer)
      recTimer = setInterval(() => {
        const seconds = ((Date.now() - recStartTs) / 1000).toFixed(1)
        setMessage(`Recording (${seconds}s): ${recording().file}`)
      }, 500)
    } catch (error) {
      setMessage(`Record error: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  async function stopRecording() {
    setBusy(true)
    setMessage("Finalizing MP4…")
    try {
      const result = await api("/api/record/stop")
      clearInterval(recTimer)
      setRecording({ recording: false, file: result.file || "", elapsed: 0 })
      setMessage(`Saved video: ${result.file}`)
    } catch (error) {
      setMessage(`Stop error: ${error.message}`)
    } finally {
      setBusy(false)
    }
  }

  function motorParams() {
    const params = motor()
    return {
      addr: params.addr,
      mm: params.mm === "" ? null : Number(params.mm),
      speed: Number(params.speed || 4000),
      duration: Number(params.duration || 0.4),
      irun: Number(params.irun || 1),
      ihold: Number(params.ihold || 1),
      lead_mm: Number(params.lead_mm || 0.5),
      steps_per_rev: Number(params.steps_per_rev || 20),
      mres: Number(params.mres || 4),
      vactual_scale: Number(params.vactual_scale || 1.4),
    }
  }

  async function callMotor(endpoint, extra = {}) {
    setMotorBusy(true)
    setMotorLog(`Running ${endpoint}…`)
    try {
      const result = await api(endpoint, { ...motorParams(), ...extra })
      setMotorLog(result.output || result.error || JSON.stringify(result))
    } catch (error) {
      setMotorLog(`Request failed: ${error.message}`)
    } finally {
      setMotorBusy(false)
    }
  }

  const sharpness = () => Number(camera()?.sharpness ?? 0)
  const peak = () => Number(camera()?.peak ?? 0)
  const clipped = () => Number(camera()?.clipped_pct ?? 0)
  const peakRatio = () => (peak() > 0 ? Math.min(1, sharpness() / peak()) : 0)
  const gainLabel = () =>
    camera()?.gain != null ? ` · gain ${Number(camera().gain).toFixed(1)}×` : ""

  return (
    <div class={styles.root}>
      <header class={styles.header}>
        <h1>PlanktoCam · Live View &amp; TMC2209 Manual Test</h1>
        <div class={styles.status}>
          <span
            class={styles.dot}
            classList={{
              [styles.live]: connection() === "live",
              [styles.error]: connection() === "error",
            }}
          />
          <span>
            {connection() === "live"
              ? "Live"
              : connection() === "error"
                ? "Stream offline / unreachable"
                : "Connecting…"}
          </span>
        </div>
      </header>

      <main class={styles.main}>
        <div class={styles.stage} ref={(element) => (stageRef = element)}>
          <img
            class={styles.stream}
            src={streamSrc()}
            alt="PlanktoCam live stream"
            onLoad={() => setConnection("live")}
            onError={() => setConnection("error")}
            onClick={onStreamClick}
          />
        </div>

        <aside class={styles.sidebar}>
          <section class={styles.card}>
            <h2>Automatic Camera Metrics</h2>
            <div class={styles.metricTop}>
              <div>
                <div class={styles.msg}>Sharpness</div>
                <div class={styles.bigNum}>{sharpness().toFixed(1)}</div>
              </div>
              <div class={styles.rightAlign}>
                <div class={styles.msg}>
                  Peak: <b>{peak().toFixed(1)}</b>
                </div>
                <div
                  class={styles.msg}
                  style={{ color: clipped() > 1 ? "var(--warn)" : "var(--muted)" }}
                >
                  Clipped: {clipped().toFixed(1)}%
                </div>
              </div>
            </div>
            <div class={styles.bar}>
              <div
                style={{
                  width: `${peakRatio() * 100}%`,
                  background:
                    peak() > 0 && peakRatio() >= 0.97
                      ? "var(--ok)"
                      : "var(--warn)",
                }}
              />
            </div>
            <div class={styles.msg}>
              Zoom {camera()?.zoom ?? zoom()}× · EV {camera()?.ev ?? 0} ·{" "}
              {exposureLabel(camera()?.exposure_us)}
              {gainLabel()}
            </div>
          </section>

          <section class={styles.card}>
            <h2>Camera Stream</h2>
            <div>
              <label class={styles.label} for="planktocam-stream-url">
                Stream URL
              </label>
              <input
                id="planktocam-stream-url"
                class={styles.input}
                type="text"
                value={streamUrl()}
                onInput={(event) => setStreamUrl(event.currentTarget.value)}
              />
            </div>
            <div>
              <div class={styles.label}>Zoom (or click stream to pan/zoom)</div>
              <div class={styles.row}>
                {[1, 2, 4].map((value) => (
                  <button
                    type="button"
                    class={styles.button}
                    classList={{ [styles.activeZoom]: zoom() === value }}
                    disabled={busy()}
                    onClick={() => selectZoom(value)}
                  >
                    {value}×
                  </button>
                ))}
              </div>
            </div>
            <div class={styles.row}>
              <button class={styles.primary} onClick={reconnect}>
                Reconnect
              </button>
              <button onClick={toggleFullscreen}>Fullscreen</button>
            </div>
            <button disabled={busy()} onClick={runAutoEv}>
              Auto-EV
            </button>
            <button class={styles.capture} disabled={busy()} onClick={saveSnapshot}>
              Save Snapshot to Rock 5B
            </button>
            <div class={styles.row}>
              <button
                class={styles.stop}
                disabled={busy() || recording().recording}
                onClick={startRecording}
              >
                Record Video
              </button>
              <button
                disabled={busy() || !recording().recording}
                onClick={stopRecording}
              >
                Stop Video
              </button>
            </div>
            <div class={styles.msg}>{message()}</div>
          </section>

          <section class={styles.card}>
            <h2>TMC2209 Actuator (/dev/ttyS2)</h2>
            <div class={styles.grid2}>
              <div>
                <label class={styles.label} for="planktocam-addr">
                  Driver
                </label>
                <select
                  id="planktocam-addr"
                  class={styles.input}
                  value={motor().addr}
                  onChange={(event) => setMotor("addr", event.currentTarget.value)}
                >
                  <option value="0x02">0x02 (U2)</option>
                  <option value="0x01">0x01 (U1)</option>
                </select>
              </div>
              <div>
                <label class={styles.label} for="planktocam-mm">
                  Distance (mm, optional)
                </label>
                <input
                  id="planktocam-mm"
                  class={styles.input}
                  type="number"
                  step="0.1"
                  placeholder="e.g. 2.0"
                  value={motor().mm}
                  onInput={(event) => setMotor("mm", event.currentTarget.value)}
                />
              </div>
              <div>
                <label class={styles.label} for="planktocam-speed">
                  Speed (VACTUAL)
                </label>
                <input
                  id="planktocam-speed"
                  class={styles.input}
                  type="number"
                  step="500"
                  value={motor().speed}
                  onInput={(event) => setMotor("speed", event.currentTarget.value)}
                />
              </div>
              <div>
                <label class={styles.label} for="planktocam-duration">
                  Fallback Dur. (s)
                </label>
                <input
                  id="planktocam-duration"
                  class={styles.input}
                  type="number"
                  step="0.1"
                  min="0.05"
                  value={motor().duration}
                  onInput={(event) =>
                    setMotor("duration", event.currentTarget.value)
                  }
                />
              </div>
              <div>
                <label class={styles.label} for="planktocam-irun">
                  IRUN (0..31)
                </label>
                <input
                  id="planktocam-irun"
                  class={styles.input}
                  type="number"
                  min="0"
                  max="31"
                  value={motor().irun}
                  onInput={(event) => setMotor("irun", event.currentTarget.value)}
                />
              </div>
              <div>
                <label class={styles.label} for="planktocam-ihold">
                  IHOLD (0..31)
                </label>
                <input
                  id="planktocam-ihold"
                  class={styles.input}
                  type="number"
                  min="0"
                  max="31"
                  value={motor().ihold}
                  onInput={(event) =>
                    setMotor("ihold", event.currentTarget.value)
                  }
                />
              </div>
            </div>

            <details class={styles.details}>
              <summary>Kinematics (15 mm actuator defaults)</summary>
              <div class={styles.grid3}>
                <div>
                  <label class={styles.label} for="planktocam-lead">
                    Lead (mm/rev)
                  </label>
                  <input
                    id="planktocam-lead"
                    class={styles.input}
                    type="number"
                    step="0.05"
                    value={motor().lead_mm}
                    onInput={(event) =>
                      setMotor("lead_mm", event.currentTarget.value)
                    }
                  />
                </div>
                <div>
                  <label class={styles.label} for="planktocam-steps">
                    Steps/Rev
                  </label>
                  <input
                    id="planktocam-steps"
                    class={styles.input}
                    type="number"
                    step="1"
                    value={motor().steps_per_rev}
                    onInput={(event) =>
                      setMotor("steps_per_rev", event.currentTarget.value)
                    }
                  />
                </div>
                <div>
                  <label class={styles.label} for="planktocam-mres">
                    MRES (0..8)
                  </label>
                  <input
                    id="planktocam-mres"
                    class={styles.input}
                    type="number"
                    min="0"
                    max="8"
                    value={motor().mres}
                    onInput={(event) => setMotor("mres", event.currentTarget.value)}
                  />
                </div>
              </div>
              <div class={styles.detailsRow}>
                <label class={styles.label} for="planktocam-vactual-scale">
                  VACTUAL Scale
                </label>
                <input
                  id="planktocam-vactual-scale"
                  class={styles.input}
                  type="number"
                  step="0.05"
                  value={motor().vactual_scale}
                  onInput={(event) =>
                    setMotor("vactual_scale", event.currentTarget.value)
                  }
                />
              </div>
            </details>

            <div class={styles.row}>
              <button
                disabled={motorBusy()}
                onClick={() => callMotor("/api/motor/status")}
              >
                UART Status
              </button>
              <button
                class={styles.stop}
                disabled={motorBusy()}
                onClick={() => callMotor("/api/motor/stop")}
              >
                Stop &amp; Disable
              </button>
            </div>
            <div class={styles.row}>
              <button
                disabled={motorBusy()}
                onClick={() => callMotor("/api/motor/nudge", { direction: "rev" })}
              >
                Nudge - (Rev)
              </button>
              <button
                disabled={motorBusy()}
                onClick={() => callMotor("/api/motor/nudge", { direction: "fwd" })}
              >
                Nudge + (Fwd)
              </button>
            </div>
            <button
              class={styles.warn}
              disabled={motorBusy()}
              onClick={() => callMotor("/api/motor/run")}
            >
              Fwd / Pause / Rev Cycle
            </button>
            <div class={styles.log}>{motorLog()}</div>
          </section>
        </aside>
      </main>
    </div>
  )
}
