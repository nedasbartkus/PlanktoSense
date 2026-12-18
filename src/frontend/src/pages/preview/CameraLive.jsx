import { For, Show, createSignal, onCleanup, onMount } from "solid-js"
import { formatBytes, sessionApi } from "../../services/sessions.js"
import styles from "./CameraLive.module.css"

// Talks to the PlanktoCam viewer (camviewer service, controller/camviewer): /frame.jpg plus
// /api/cam/*. The base URL is a same-origin proxy path by default (see
// docker/proxy.nginx.conf), or a full URL such as http://rock-5b:8080.
//
// Snapshot and Record go to the session service (controller/session, /sessions/): they save
// the camera AND the spectrometer into one session on the Rock, listed for download and
// deletion on the Data page.
//
// Live view: frames are pulled one at a time (next request after the previous frame is shown)
// instead of an MJPEG <img>. An MJPEG stream never drops frames, so on a slow link it falls
// seconds behind; pulling keeps the delay at about one frame whatever the link speed.
const BASE_KEY = "planktocam.base"
const RATE_KEY = "planktocam.previewFps"
const DEFAULT_BASE = "/planktocam"
const zoomLevels = [1, 2, 4]
const previewRates = [1, 3, 5, 10, 0] // frames per second; 0 = as fast as the camera sends
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

function storedRate() {
  const value = Number(localStorage.getItem(RATE_KEY))
  return previewRates.includes(value) ? value : 0
}

function formatExposure(us) {
  const seconds = Number(us) / 1e6
  if (!Number.isFinite(seconds) || seconds <= 0) return "–"
  return seconds >= 0.1
    ? `${seconds.toFixed(2)} s`
    : `1/${Math.round(1 / seconds)} s`
}

// "50.0 ms, gain 4.0×" for the manual parts of the exposure; "" when all automatic.
function manualLabel(status) {
  const parts = []
  if (Number(status?.exposure_set_us) > 0)
    parts.push(`${(Number(status.exposure_set_us) / 1000).toFixed(1)} ms`)
  if (Number(status?.gain_set) > 0)
    parts.push(`gain ${Number(status.gain_set).toFixed(1)}×`)
  return parts.join(", ")
}

const sizeKey = (size) => (size ? `${size[0]}x${size[1]}` : "")
const parseSize = (key) => key.split("x").map(Number)

// Stream size choices for a sensor mode: full, 3/4, 1/2, 3/8 and 1/4 of it (even sizes).
function streamSizes(sensor, current) {
  const sizes = []
  for (const factor of [1, 0.75, 0.5, 0.375, 0.25]) {
    const w = Math.round((sensor[0] * factor) / 2) * 2
    const h = Math.round((sensor[1] * factor) / 2) * 2
    if (w >= 320 && h >= 240 && !sizes.some((s) => s[0] === w))
      sizes.push([w, h])
  }
  const fits = current && current[0] <= sensor[0] && current[1] <= sensor[1]
  if (fits && !sizes.some((s) => sizeKey(s) === sizeKey(current)))
    sizes.push(current)
  return sizes
}

function fpsLabel(fps) {
  const value = Number(fps)
  return Number.isFinite(value) && value > 0 ? `${value.toFixed(1)} fps` : "– fps"
}

export default function CameraLive(props) {
  const [base, setBase] = createSignal(
    localStorage.getItem(BASE_KEY) || DEFAULT_BASE,
  )
  const [frameSrc, setFrameSrc] = createSignal("")
  const [frameSize, setFrameSize] = createSignal(null)
  const [shownFps, setShownFps] = createSignal(0)
  const [previewFps, setPreviewFps] = createSignal(storedRate())
  const [snapshotBusy, setSnapshotBusy] = createSignal(false)
  const [state, setState] = createSignal("connecting")
  const [metrics, setMetrics] = createSignal(null)
  const [zoom, setZoom] = createSignal(1)
  const [message, setMessage] = createSignal("Ready.")
  const [autoEvBusy, setAutoEvBusy] = createSignal(false)
  const [exposureMs, setExposureMs] = createSignal("")
  const [gainValue, setGainValue] = createSignal("")
  // Camera settings form: follows the camera until the user edits it.
  const [cfgSensor, setCfgSensor] = createSignal("")
  const [cfgStream, setCfgStream] = createSignal("")
  const [cfgCameraFps, setCfgCameraFps] = createSignal("")
  const [cfgStreamFps, setCfgStreamFps] = createSignal("")
  const [cfgDirty, setCfgDirty] = createSignal(false)
  const [cfgBusy, setCfgBusy] = createSignal(false)
  const [recording, setRecording] = createSignal(false)
  const [recSeconds, setRecSeconds] = createSignal(0)
  const [recBusy, setRecBusy] = createSignal(false)
  const [session, setSession] = createSignal(null) // the running session (counters)
  const [storage, setStorage] = createSignal(null)
  const [frameBytes, setFrameBytes] = createSignal(0)

  let stage
  let image
  let pollTimer
  let recTimer
  let sessionTimer
  let recStart = 0
  let disposed = false
  let loopId = 0
  let loopAbort
  let shownUrl = ""

  const endpoint = (path) => `${base().replace(/\/+$/, "")}${path}`

  function connect() {
    loopAbort?.abort()
    loopAbort = new AbortController()
    setState("connecting")
    void frameLoop(++loopId, loopAbort.signal)
  }

  function choosePreviewFps(value) {
    setPreviewFps(value)
    localStorage.setItem(RATE_KEY, String(value))
  }

  async function showFrame(blob) {
    const url = URL.createObjectURL(blob)
    const probe = new Image()
    probe.src = url
    try {
      await probe.decode() // swap only fully decoded frames: no half-drawn images
    } catch (error) {
      URL.revokeObjectURL(url)
      throw error
    }
    const previous = shownUrl
    shownUrl = url
    setFrameSrc(url)
    setFrameSize({ width: probe.naturalWidth, height: probe.naturalHeight })
    if (previous) URL.revokeObjectURL(previous)
  }

  async function frameLoop(id, signal) {
    let after = 0
    const shownAt = []
    while (!disposed && id === loopId) {
      const started = performance.now()
      try {
        const response = await fetch(endpoint(`/frame.jpg?after=${after}`), {
          cache: "no-store",
          signal,
        })
        if (!response.ok) throw new Error(`HTTP ${response.status}`)
        after = Number(response.headers.get("X-Frame-Seq")) || after
        const blob = await response.blob()
        setFrameBytes(blob.size)
        if (disposed || id !== loopId) break
        await showFrame(blob)
        if (disposed || id !== loopId) break
        setState("live")
        const now = performance.now()
        shownAt.push(now)
        while (shownAt.length && now - shownAt[0] > 5000) shownAt.shift()
        setShownFps(
          shownAt.length > 1
            ? ((shownAt.length - 1) * 1000) / (now - shownAt[0])
            : 0,
        )
      } catch {
        if (disposed || id !== loopId || signal.aborted) break
        setState("error")
        setShownFps(0)
        await sleep(1500)
        continue
      }
      const rate = previewFps()
      const wait = rate > 0 ? 1000 / rate - (performance.now() - started) : 0
      if (wait > 0) await sleep(wait)
    }
  }

  function changeBase(value) {
    const next = value.trim() || DEFAULT_BASE
    setBase(next)
    localStorage.setItem(BASE_KEY, next)
    connect()
  }

  async function api(path, options) {
    const response = await fetch(endpoint(path), options)
    const data = await response.json()
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
    return data
  }

  function applyMetrics(next) {
    if (!next || next.error) return
    setMetrics(next)
    if (next.zoom != null) setZoom(Number(next.zoom))
    if (next.camera && !cfgDirty()) {
      setCfgSensor(sizeKey(next.camera.sensor))
      setCfgStream(sizeKey(next.camera.stream))
      setCfgCameraFps(String(next.camera.camera_fps))
      setCfgStreamFps(String(next.camera.stream_fps_requested))
    }
  }

  async function pollMetrics() {
    try {
      const response = await fetch(endpoint("/api/cam/status"), {
        cache: "no-store",
      })
      if (response.ok) applyMetrics(await response.json())
    } catch {
      // The camera or the viewer server is unreachable; the stream badge shows that.
    }
    if (!disposed) pollTimer = setTimeout(pollMetrics, 800)
  }

  async function setView(payload, okText) {
    try {
      const next = await api("/api/cam/view", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      })
      applyMetrics(next)
      setMessage(okText(next))
    } catch (error) {
      setMessage(`Zoom error: ${error.message}`)
    }
  }

  function zoomTo(level) {
    void setView({ zoom: level }, (next) => `Zoom set to ${next.zoom ?? level}×`)
  }

  function clickZoom(event) {
    const rect = image.getBoundingClientRect()
    if (!rect.width || !rect.height) return
    const fx = Math.min(Math.max((event.clientX - rect.left) / rect.width, 0), 1)
    const fy = Math.min(Math.max((event.clientY - rect.top) / rect.height, 0), 1)
    const target = zoom() === 1 ? 2 : zoom()
    void setView(
      { zoom: target, fx, fy },
      (next) =>
        `Zoom ${next.zoom ?? target}× centred at (${fx.toFixed(2)}, ${fy.toFixed(2)})`,
    )
  }

  async function autoEv() {
    setAutoEvBusy(true)
    setMessage("Running camera Auto-EV…")
    try {
      const data = await api("/api/cam/auto-ev", { method: "POST" })
      if (data.status) applyMetrics(data.status)
      setMessage(
        `Auto-EV done: EV=${data.ev}, clipped=${Number(data.clipped_pct ?? 0).toFixed(1)}%`,
      )
    } catch (error) {
      setMessage(`Auto-EV error: ${error.message}`)
    } finally {
      setAutoEvBusy(false)
    }
  }

  async function sendExposure(exposureUs, gain) {
    // 0 = automatic. The Pi caps the exposure at the frame time, so the frame rate stays.
    try {
      const next = await api("/api/cam/exposure", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ exposure_us: exposureUs, gain }),
      })
      applyMetrics(next)
      setMessage(
        exposureUs || gain
          ? `Exposure set: ${manualLabel(next) || "automatic"}`
          : "Exposure and gain back to automatic",
      )
    } catch (error) {
      setMessage(`Exposure error: ${error.message}`)
    }
  }

  function applyExposure(event) {
    event.preventDefault()
    const ms = Number(exposureMs())
    const gain = Number(gainValue())
    void sendExposure(
      Number.isFinite(ms) && ms > 0 ? Math.round(ms * 1000) : 0,
      Number.isFinite(gain) && gain > 0 ? gain : 0,
    )
  }

  function autoExposure() {
    setExposureMs("")
    setGainValue("")
    void sendExposure(0, 0)
  }

  const camera = () => metrics()?.camera
  const modes = () => camera()?.modes ?? []
  const modeFor = (key) => modes().find((mode) => sizeKey(mode.size) === key)
  // Option lists as size strings ("4056x3040"): the status poll (every 0.8 s) returns new mode
  // objects each time, which made <For> rebuild every <option> and the browser then showed the
  // first one (1332x990) whatever was chosen. Strings compare equal, so the options stay.
  const modeKeys = () => modes().map((mode) => sizeKey(mode.size))
  const streamKeys = () =>
    streamSizes(
      parseSize(cfgSensor() || sizeKey(camera()?.sensor)),
      camera()?.stream,
    ).map(sizeKey)

  function editConfig(setter) {
    return (event) => {
      setCfgDirty(true)
      setter(event.currentTarget.value)
    }
  }

  function chooseSensor(event) {
    // A new sensor mode starts at its full size and at most its top frame rate.
    const key = event.currentTarget.value
    setCfgDirty(true)
    setCfgSensor(key)
    setCfgStream(key)
    const mode = modeFor(key)
    if (mode && Number(cfgCameraFps()) > mode.max_fps)
      setCfgCameraFps(String(mode.max_fps))
  }

  async function applyConfig(event) {
    event.preventDefault()
    setCfgBusy(true)
    setMessage("Applying camera settings… (the view may pause for a second)")
    try {
      const next = await api("/api/cam/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sensor: parseSize(cfgSensor()),
          stream: parseSize(cfgStream()),
          camera_fps: Number(cfgCameraFps()),
          stream_fps: Number(cfgStreamFps()),
        }),
      })
      setCfgDirty(false)
      applyMetrics(next)
      setMessage("Camera settings applied")
    } catch (error) {
      setMessage(`Camera settings error: ${error.message}`)
    } finally {
      setCfgBusy(false)
    }
  }

  function resetConfigForm() {
    setCfgDirty(false)
    applyMetrics(metrics())
  }

  async function snapshot() {
    // Full-resolution capture on the Pi (JPEG + raw DNG) plus one spectrometer spectrum, saved
    // as a snapshot session on the Rock; the live view may pause meanwhile.
    setSnapshotBusy(true)
    setMessage("Snapshot: full-resolution camera + spectrometer… (a few seconds)")
    try {
      const data = await sessionApi("/sessions/snapshot", { method: "POST" })
      const cam = data.camera || {}
      const spec = data.spectrometer || {}
      const parts = [
        cam.ok === false
          ? `camera failed (${cam.error || "?"})`
          : `camera ${cam.width ? `${cam.width}×${cam.height}` : "saved"}`,
        spec.ok === false
          ? `spectrometer failed (${spec.error || "?"})`
          : "spectrometer saved",
      ]
      setMessage(`Snapshot ${data.id}: ${parts.join(", ")} · download it on the Data page`)
    } catch (error) {
      setMessage(`Snapshot error: ${error.message}`)
    } finally {
      setSnapshotBusy(false)
      void pollSession()
    }
  }

  function setRecordingState(active, elapsed = 0) {
    const wasActive = recording()
    setRecording(active)
    if (active && wasActive) return // keep the running clock
    clearInterval(recTimer)
    if (active) {
      recStart = Date.now() - elapsed * 1000
      const tick = () => setRecSeconds(Math.floor((Date.now() - recStart) / 1000))
      tick()
      recTimer = setInterval(tick, 500)
    }
  }

  async function pollSession() {
    clearTimeout(sessionTimer)
    try {
      const data = await sessionApi("/status", { cache: "no-store" })
      setStorage(data.storage)
      setSession(data.active)
      setRecordingState(!!data.active, data.active?.elapsed_s || 0)
    } catch {
      setSession(null) // session service unreachable; the buttons report errors when used
    }
    if (!disposed) sessionTimer = setTimeout(pollSession, recording() ? 1000 : 5000)
  }

  async function startRecording() {
    setRecBusy(true)
    setMessage("Starting session recording (camera + spectrometer)…")
    try {
      const data = await sessionApi("/sessions/start", { method: "POST" })
      setSession(data.active)
      setRecordingState(true)
      const spec = data.active?.spectrometer
      setMessage(
        spec?.error
          ? `Recording ${data.active.id} — camera only, spectrometer: ${spec.error}`
          : `Recording ${data.active.id}: camera frames + spectrometer at 10/s`,
      )
    } catch (error) {
      setMessage(`Record error: ${error.message}`)
    } finally {
      setRecBusy(false)
      void pollSession()
    }
  }

  async function stopRecording() {
    setRecBusy(true)
    setMessage("Stopping: finishing the session…")
    try {
      const data = await sessionApi("/sessions/stop", { method: "POST" })
      setRecordingState(false)
      setSession(null)
      setMessage(
        `Saved ${data.id}: ${data.camera?.frames ?? 0} frames, ` +
          `${data.spectrometer?.rows ?? 0} spectra, ${formatBytes(data.bytes)} · ` +
          "download it on the Data page",
      )
    } catch (error) {
      setMessage(`Stop error: ${error.message}`)
    } finally {
      setRecBusy(false)
      void pollSession()
    }
  }

  // Rough size of a recording: the current stream JPEG size × the camera frame rate.
  const gbPerHour = () => {
    const fps = Number(metrics()?.fps) || 0
    return frameBytes() && fps ? (frameBytes() * fps * 3600) / 1e9 : 0
  }

  function fullscreen() {
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {})
    } else {
      stage.requestFullscreen().catch(() => {})
    }
  }

  onMount(() => {
    connect()
    void pollMetrics()
    void pollSession()
  })

  onCleanup(() => {
    disposed = true
    loopAbort?.abort()
    clearTimeout(pollTimer)
    clearTimeout(sessionTimer)
    clearInterval(recTimer)
    if (shownUrl) URL.revokeObjectURL(shownUrl)
  })

  const sharpness = () => Number(metrics()?.sharpness ?? 0)
  const peak = () => Number(metrics()?.peak ?? 0)
  const clipped = () => Number(metrics()?.clipped_pct ?? 0)
  const ratio = () => (peak() > 0 ? Math.min(1, sharpness() / peak()) : 0)
  const cameraFps = () => metrics()?.fps
  const sizeLabel = () =>
    frameSize() ? `${frameSize().width}×${frameSize().height}` : ""

  const stateLabel = () =>
    state() === "live"
      ? "Live"
      : state() === "error"
        ? "Offline"
        : "Connecting…"
  const recClock = () => {
    const s = recSeconds()
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`
  }

  return (
    <>
      <section class={styles.viewer} aria-label="Live camera">
        <div class={styles.stage} ref={stage}>
          <Show
            when={frameSrc()}
            fallback={
              <div class={styles.placeholder}>
                <Icon name="camera" />
                <span>
                  {state() === "error"
                    ? "Camera stream unreachable"
                    : "Waiting for the first frame…"}
                </span>
                <Show when={state() === "error"}>
                  <small>Retrying every 1.5 s · viewer at {base()}</small>
                </Show>
              </div>
            }
          >
            <img
              ref={image}
              class={styles.stream}
              classList={{ [styles.zoomed]: zoom() > 1 }}
              src={frameSrc()}
              alt="PlanktoCam live view"
              onClick={clickZoom}
            />
          </Show>

          <div class={styles.hud}>
            <span
              class={styles.chip}
              classList={{
                [styles.chipLive]: state() === "live",
                [styles.chipErr]: state() === "error",
              }}
            >
              <span class={styles.dot} />
              {stateLabel()}
            </span>
            <span
              class={styles.chip}
              title={`Shown in this browser; the camera sends ${fpsLabel(cameraFps())}`}
            >
              {state() === "live" ? fpsLabel(shownFps()) : "– fps"}
            </span>
            <Show when={state() === "live" && sizeLabel()}>
              <span class={styles.chip}>{sizeLabel()}</span>
            </Show>
            <Show when={zoom() > 1}>
              <span class={styles.chip}>{zoom()}×</span>
            </Show>
          </div>

          <Show when={recording()}>
            <span class={styles.recBadge} role="status">
              <span class={styles.recDot} />
              REC {recClock()}
            </span>
          </Show>

          <Show when={props.status}>
            <p class={styles.deviceStatus} role="status">
              {props.status}
            </p>
          </Show>
        </div>

        <div class={styles.toolbar}>
          <div class={styles.segmented} role="group" aria-label="Zoom">
            <For each={zoomLevels}>
              {(level) => (
                <button
                  type="button"
                  classList={{ [styles.selected]: zoom() === level }}
                  aria-pressed={zoom() === level}
                  onClick={() => zoomTo(level)}
                >
                  {level}×
                </button>
              )}
            </For>
          </div>
          <span class={styles.hint}>Click the image to zoom on a spot</span>
          <div class={styles.actions}>
            <button
              type="button"
              class={styles.iconButton}
              onClick={connect}
              title="Reconnect"
              aria-label="Reconnect"
            >
              <Icon name="refresh" />
            </button>
            <button
              type="button"
              class={styles.iconButton}
              onClick={fullscreen}
              title="Fullscreen"
              aria-label="Fullscreen"
            >
              <Icon name="expand" />
            </button>
            <button
              type="button"
              class={styles.toolButton}
              disabled={snapshotBusy() || recording()}
              onClick={snapshot}
              title="Save a full-resolution JPEG + DNG and one spectrometer spectrum on the Rock"
            >
              <Icon name="camera" />
              {snapshotBusy() ? "Capturing…" : "Snapshot"}
            </button>
            <button
              type="button"
              class={styles.recordButton}
              classList={{ [styles.recording]: recording() }}
              disabled={recBusy()}
              title="Record every camera frame and the spectrometer (10 spectra/s) on the Rock"
              onClick={() => (recording() ? stopRecording() : startRecording())}
            >
              <span class={styles.recIcon} />
              {recording() ? `Stop · ${recClock()}` : "Record"}
            </button>
          </div>
        </div>
        <p class={styles.sessionLine}>
          <Show
            when={session()}
            fallback={
              <>
                Record saves every camera frame at the current stream size
                <Show when={gbPerHour() > 0}>
                  {" "}(≈ {formatBytes(frameBytes())}/frame, ≈{" "}
                  {gbPerHour().toFixed(gbPerHour() < 10 ? 1 : 0)} GB/h)
                </Show>{" "}
                plus 10 spectra/s
                <Show when={storage()}>
                  {" "}· {formatBytes(storage().free_bytes)} free on the Rock
                </Show>
                {" "}· <a href="/data">sessions</a>
              </>
            }
          >
            {(active) => (
              <>
                <strong>{active().id}</strong> · {active().camera?.frames ?? 0} frames
                <Show when={active().camera?.fps}> ({active().camera.fps} fps)</Show> ·{" "}
                <span classList={{ [styles.warn]: !!active().spectrometer?.error }}>
                  {active().spectrometer?.error
                    ? `spectrometer: ${active().spectrometer.error}`
                    : `${active().spectrometer?.rows ?? 0} spectra`}
                </span>{" "}
                · {formatBytes(active().camera?.bytes)}
                <Show when={active().camera?.last_error}>
                  {" "}·{" "}
                  <span class={styles.warn}>camera: {active().camera.last_error}</span>
                </Show>
                <Show when={storage()}>
                  {" "}· {formatBytes(storage().free_bytes)} free
                </Show>
              </>
            )}
          </Show>
        </p>
        <p class={styles.message} role="status">
          {message()}
        </p>
      </section>

      <section class={styles.cards} aria-label="Camera controls">
        <article class={styles.card}>
          <header class={styles.cardHead}>
            <h2>Focus</h2>
            <button
              type="button"
              class={styles.ghostButton}
              disabled={autoEvBusy()}
              onClick={autoEv}
            >
              {autoEvBusy() ? "Running…" : "Auto-EV"}
            </button>
          </header>
          <div class={styles.metrics}>
            <div>
              <span class={styles.label}>Sharpness</span>
              <strong class={styles.bigNumber}>{sharpness().toFixed(1)}</strong>
            </div>
            <dl class={styles.stats}>
              <dt>Peak</dt>
              <dd>{peak().toFixed(1)}</dd>
              <dt>Clipped</dt>
              <dd classList={{ [styles.warn]: clipped() > 1 }}>
                {clipped().toFixed(1)}%
              </dd>
            </dl>
          </div>
          <div class={styles.bar}>
            <div
              style={{ width: `${ratio() * 100}%` }}
              classList={{ [styles.barOk]: peak() > 0 && ratio() >= 0.97 }}
            />
          </div>
          <p class={styles.small}>
            Zoom {metrics()?.zoom ?? 1}× · EV {metrics()?.ev ?? 0} ·{" "}
            {formatExposure(metrics()?.exposure_us)}
            <Show when={metrics()?.gain != null}>
              {" "}
              · gain {Number(metrics().gain).toFixed(1)}×
            </Show>
          </p>
        </article>

        <article class={styles.card}>
          <header class={styles.cardHead}>
            <h2>Exposure</h2>
            <span
              class={styles.pill}
              classList={{ [styles.pillManual]: !!manualLabel(metrics()) }}
            >
              {manualLabel(metrics()) ? "Manual" : "Auto"}
            </span>
          </header>
          <form class={styles.form} onSubmit={applyExposure}>
            <label>
              Exposure (ms)
              <input
                type="number"
                min="0.1"
                step="0.1"
                max={
                  metrics()?.exposure_max_us
                    ? metrics().exposure_max_us / 1000
                    : undefined
                }
                placeholder="auto"
                value={exposureMs()}
                onInput={(event) => setExposureMs(event.currentTarget.value)}
              />
            </label>
            <label>
              Gain (×)
              <input
                type="number"
                min="1"
                step="0.1"
                placeholder="auto"
                value={gainValue()}
                onInput={(event) => setGainValue(event.currentTarget.value)}
              />
            </label>
            <div class={styles.formActions}>
              <button type="submit" class={styles.primaryButton}>
                Set
              </button>
              <button type="button" class={styles.ghostButton} onClick={autoExposure}>
                Auto
              </button>
            </div>
          </form>
          <p class={styles.small}>
            {manualLabel(metrics())
              ? `Manual: ${manualLabel(metrics())}`
              : "Automatic exposure"}
            <Show when={metrics()?.exposure_max_us}>
              {" "}
              · max {Math.round(metrics().exposure_max_us / 1000)} ms at this
              frame rate
            </Show>
            . Empty = automatic; EV only moves the automatic part.
          </p>
        </article>

        <Show when={camera()}>
          <article class={`${styles.card} ${styles.wide}`}>
            <header class={styles.cardHead}>
              <h2>Sensor &amp; stream</h2>
              <Show when={cfgDirty()}>
                <span class={`${styles.pill} ${styles.pillManual}`}>Edited</span>
              </Show>
            </header>
            <form class={`${styles.form} ${styles.form4}`} onSubmit={applyConfig}>
              <label>
                Sensor mode
                <select value={cfgSensor()} onChange={chooseSensor}>
                  <For each={modeKeys()}>
                    {(key) => (
                      <option value={key} selected={key === cfgSensor()}>
                        {key.replace("x", "×")} · max {modeFor(key)?.max_fps} fps
                      </option>
                    )}
                  </For>
                </select>
              </label>
              <label>
                Stream size
                <select value={cfgStream()} onChange={editConfig(setCfgStream)}>
                  <For each={streamKeys()}>
                    {(key) => (
                      <option value={key} selected={key === cfgStream()}>
                        {key.replace("x", "×")}
                      </option>
                    )}
                  </For>
                </select>
              </label>
              <label>
                Camera fps
                <input
                  type="number"
                  step="0.1"
                  min={camera().min_fps}
                  max={modeFor(cfgSensor())?.max_fps}
                  value={cfgCameraFps()}
                  onInput={editConfig(setCfgCameraFps)}
                />
              </label>
              <label>
                Stream fps
                <input
                  type="number"
                  step="0.1"
                  min="0.1"
                  max={cfgCameraFps()}
                  value={cfgStreamFps()}
                  onInput={editConfig(setCfgStreamFps)}
                />
              </label>
              <div class={styles.formActions}>
                <button
                  type="submit"
                  class={styles.primaryButton}
                  disabled={cfgBusy()}
                >
                  {cfgBusy() ? "Applying…" : "Apply"}
                </button>
                <button
                  type="button"
                  class={styles.ghostButton}
                  disabled={!cfgDirty() || cfgBusy()}
                  onClick={resetConfigForm}
                >
                  Undo edits
                </button>
              </div>
            </form>
            <p class={styles.small}>
              Now: sensor {camera().sensor[0]}×{camera().sensor[1]} at{" "}
              {camera().camera_fps} fps · stream {camera().stream[0]}×
              {camera().stream[1]} at {camera().stream_fps} fps
              <Show when={camera().stream_fps !== camera().stream_fps_requested}>
                {" "}
                (every {Math.round(camera().camera_fps / camera().stream_fps)}th
                camera frame)
              </Show>
              . The camera fps also caps the exposure.
            </p>
          </article>
        </Show>

        <article class={`${styles.card} ${styles.wide}`}>
          <header class={styles.cardHead}>
            <h2>Preview rate</h2>
            <span class={styles.small}>Only affects this browser</span>
          </header>
          <div class={styles.segmented} role="group" aria-label="Preview rate">
            <For each={previewRates}>
              {(rate) => (
                <button
                  type="button"
                  classList={{ [styles.selected]: previewFps() === rate }}
                  aria-pressed={previewFps() === rate}
                  onClick={() => choosePreviewFps(rate)}
                >
                  {rate > 0 ? `${rate} fps` : "Max"}
                </button>
              )}
            </For>
          </div>
          <details class={styles.advanced}>
            <summary>Viewer server</summary>
            <label>
              URL (same-origin path or http://host:8080)
              <input
                type="text"
                value={base()}
                onChange={(event) => changeBase(event.currentTarget.value)}
              />
            </label>
          </details>
        </article>
      </section>
    </>
  )
}

const iconPaths = {
  camera:
    "M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z M12 17a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  refresh:
    "M23 4v6h-6 M1 20v-6h6 M3.51 9a9 9 0 0 1 14.85-3.36L23 10 M1 14l4.64 4.36A9 9 0 0 0 20.49 15",
  expand: "M8 3H5a2 2 0 0 0-2 2v3 M21 8V5a2 2 0 0 0-2-2h-3 M3 16v3a2 2 0 0 0 2 2h3 M16 21h3a2 2 0 0 0 2-2v-3",
}

function Icon(props) {
  return (
    <svg
      viewBox="0 0 24 24"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d={iconPaths[props.name]} />
    </svg>
  )
}
