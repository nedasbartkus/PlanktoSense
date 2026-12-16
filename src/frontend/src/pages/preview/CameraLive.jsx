import { For, Show, createSignal, onCleanup, onMount } from "solid-js"
import styles from "./CameraLive.module.css"

// Talks to the PlanktoCam viewer (camviewer service, controller/camviewer): /frame.jpg plus
// /api/cam/*, /api/record/* and /save-frame. The base URL is a same-origin proxy path by
// default (see docker/proxy.nginx.conf), or a full URL such as http://rock-5b:8080.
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
  const [recording, setRecording] = createSignal(false)
  const [recSeconds, setRecSeconds] = createSignal(0)

  let stage
  let image
  let pollTimer
  let recTimer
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

  async function snapshot() {
    // Full-resolution capture on the Pi (JPEG + raw DNG); the live view may pause meanwhile.
    setSnapshotBusy(true)
    setMessage("Capturing full resolution… (a few seconds)")
    try {
      const data = await api("/save-frame", { method: "POST" })
      const size = data.width ? ` (${data.width}×${data.height})` : ""
      setMessage(`Saved${size}: ${(data.files || [data.file]).join(", ")}`)
    } catch (error) {
      setMessage(`Snapshot error: ${error.message}`)
    } finally {
      setSnapshotBusy(false)
    }
  }

  function setRecordingState(active, elapsed = 0) {
    setRecording(active)
    clearInterval(recTimer)
    if (active) {
      recStart = Date.now() - elapsed * 1000
      const tick = () => setRecSeconds(Math.floor((Date.now() - recStart) / 1000))
      tick()
      recTimer = setInterval(tick, 500)
    }
  }

  async function startRecording() {
    setMessage("Starting video recording…")
    try {
      const data = await api("/api/record/start", { method: "POST" })
      setRecordingState(true)
      setMessage(`Recording to ${data.file}`)
    } catch (error) {
      setMessage(`Record error: ${error.message}`)
    }
  }

  async function stopRecording() {
    setMessage("Finalizing MP4…")
    try {
      const data = await api("/api/record/stop", { method: "POST" })
      setRecordingState(false)
      setMessage(`Saved video: ${data.file}`)
    } catch (error) {
      setRecordingState(false)
      setMessage(`Stop error: ${error.message}`)
    }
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
    api("/api/record/status")
      .then((data) => {
        if (data.recording) setRecordingState(true, data.elapsed || 0)
      })
      .catch(() => {})
  })

  onCleanup(() => {
    disposed = true
    loopAbort?.abort()
    clearTimeout(pollTimer)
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

  return (
    <>
      <div class={styles.primaryView}>
        <div class={styles.stage} ref={stage}>
          <Show when={frameSrc()}>
            <img
              ref={image}
              class={styles.stream}
              src={frameSrc()}
              alt="PlanktoCam live view"
              onClick={clickZoom}
            />
          </Show>
          <div class={styles.badges}>
            <span
              classList={{
                [styles.dot]: true,
                [styles.live]: state() === "live",
                [styles.err]: state() === "error",
              }}
            />
            <span>
              {state() === "live"
                ? "Live"
                : state() === "error"
                  ? "Stream offline / unreachable"
                  : "Connecting…"}
            </span>
            <span
              class={styles.fps}
              title={`Shown in this browser; the camera sends ${fpsLabel(cameraFps())}`}
            >
              {state() === "live" ? fpsLabel(shownFps()) : "– fps"}
            </span>
            <Show when={state() === "live" && sizeLabel()}>
              <span class={styles.fps}>{sizeLabel()}</span>
            </Show>
          </div>
          <Show when={props.status}>
            <p class={styles.deviceStatus} role="status">
              {props.status}
            </p>
          </Show>
        </div>
      </div>

      <section class={styles.panel} aria-label="Camera controls">
        <h2>Camera</h2>

        <div class={styles.metrics}>
          <div>
            <span class={styles.small}>Sharpness</span>
            <strong class={styles.bigNumber}>{sharpness().toFixed(1)}</strong>
          </div>
          <div class={styles.metricsRight}>
            <span class={styles.small}>
              Peak: <b>{peak().toFixed(1)}</b>
            </span>
            <span
              class={styles.small}
              classList={{ [styles.warn]: clipped() > 1 }}
            >
              Clipped: {clipped().toFixed(1)}%
            </span>
          </div>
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

        <form class={styles.exposure} onSubmit={applyExposure}>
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
          <button type="submit">Set</button>
          <button type="button" onClick={autoExposure}>
            Auto
          </button>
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

        <div class={styles.group} aria-label="Zoom">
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
        <p class={styles.small}>Click the image to zoom in on that spot.</p>

        <span class={styles.small}>Preview rate</span>
        <div class={styles.group} aria-label="Preview rate">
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

        <div class={styles.row}>
          <button type="button" onClick={connect}>
            Reconnect
          </button>
          <button type="button" onClick={fullscreen}>
            Fullscreen
          </button>
        </div>
        <button type="button" disabled={autoEvBusy()} onClick={autoEv}>
          Auto-EV
        </button>
        <button type="button" disabled={snapshotBusy()} onClick={snapshot}>
          Save full-res snapshot
        </button>
        <div class={styles.row}>
          <button
            type="button"
            class={styles.record}
            disabled={recording()}
            onClick={startRecording}
          >
            Record video
          </button>
          <button type="button" disabled={!recording()} onClick={stopRecording}>
            Stop video
          </button>
        </div>
        <Show when={recording()}>
          <p class={styles.small} role="status">
            Recording… {recSeconds()}s
          </p>
        </Show>
        <p class={styles.small} role="status">
          {message()}
        </p>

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
      </section>
    </>
  )
}
