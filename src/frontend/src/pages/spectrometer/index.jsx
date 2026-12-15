// Spectrometer page. Gaudi Labs fiber kit (USB camera) is the working fallback source;
// the Hamamatsu S11639 on the Red Pitaya is shown as work in progress.
import { createMemo, createSignal, For, Index, onCleanup, onMount, Show } from "solid-js"
import PageLayout from "../../components/PageLayout.jsx"
import { client, request, subscribe, unsubscribe } from "../../../../lib/mqtt.js"
import CameraView from "./camera.jsx"
import SpectrumPlot from "./plot.jsx"
import styles from "./styles.module.css"
import { downloadText, findPeaks, formatAge, pixelToNm, PRESETS } from "./spectrum.js"

const COMMAND = "sensor/spectrometer"
const TOPICS = {
  live: "data/spectrometer/live",
  frame: "data/spectrometer/frame",
  stats: "data/spectrometer/stats",
  status: "status/spectrometer",
}
const KEEP_ALIVE_MS = 5000
const LIVE_TIMEOUT_S = 15
// Brightest camera pixel below this: nothing but the black level (Y ~20 with brightness 19).
const DARK_IMAGE_MAX = 30

function errorText(error) {
  return error?.message || String(error)
}

export default function Spectrometer() {
  const [tab, setTab] = createSignal("gaudi")
  const [config, setConfig] = createSignal(null)
  const [live, setLive] = createSignal(null)
  const [frame, setFrame] = createSignal(null)
  const [stats, setStats] = createSignal(null)
  const [status, setStatus] = createSignal(null)
  const [message, setMessage] = createSignal("")
  const [error, setError] = createSignal("")
  const [busy, setBusy] = createSignal("")
  const [paused, setPaused] = createSignal(false)
  const [captures, setCaptures] = createSignal([])
  const [now, setNow] = createSignal(Date.now())
  const [configAt, setConfigAt] = createSignal(Date.now())

  // page-only view options
  const [unit, setUnit] = createSignal("nm")
  const [yMax, setYMax] = createSignal("")
  const [showPeaks, setShowPeaks] = createSignal(true)
  const [colourScale, setColourScale] = createSignal(true)
  const [label, setLabel] = createSignal("")

  // calibration
  const [picking, setPicking] = createSignal(false)
  const [points, setPoints] = createSignal([])
  const [calSource, setCalSource] = createSignal("spectrometer page")

  const gaudi = () => config()?.gaudi
  const wavelength = () => config()?.wavelength
  const coefficients = () =>
    wavelength()?.calibrated ? wavelength().coefficients : null
  const serviceSource = () => config()?.stats?.source ?? stats()?.source ?? ""

  async function command(action, extra = {}) {
    return request(COMMAND, { action, ...extra })
  }

  /** Run a command with a busy label; errors are shown on the page. */
  async function run(name, action, extra, done) {
    setBusy(name)
    setError("")
    try {
      const result = await command(action, extra)
      if (done) await done(result)
      return result
    } catch (err) {
      setError(`${name}: ${errorText(err)}`)
      return null
    } finally {
      setBusy("")
    }
  }

  async function refreshConfig() {
    try {
      setConfig(await command("get-configuration"))
      setConfigAt(Date.now())
    } catch (err) {
      setError(`get-configuration: ${errorText(err)}`)
    }
  }

  async function refreshCaptures() {
    try {
      const result = await command("list-measurements", { limit: 10 })
      setCaptures(result.measurements || [])
    } catch (err) {
      setError(`list-measurements: ${errorText(err)}`)
    }
  }

  // ---------------------------------------------------------------- MQTT
  const handlers = {
    [TOPICS.live]: (m) => !paused() && setLive(m?.values ?? null),
    [TOPICS.frame]: (m) => !paused() && setFrame(m?.values ?? null),
    [TOPICS.stats]: (m) => setStats(m?.values ?? null),
    [TOPICS.status]: (m) => setStatus(m),
  }

  async function keepAlive() {
    if (tab() !== "gaudi" || document.hidden) return
    if (serviceSource() && serviceSource() !== "gaudi") return
    try {
      await command("start-live", { frames: true, timeout_s: LIVE_TIMEOUT_S })
    } catch (err) {
      setError(`live view: ${errorText(err)}`)
    }
  }

  onMount(async () => {
    for (const [topic, handler] of Object.entries(handlers)) {
      client.on(`message:${topic}`, handler)
      subscribe(topic).catch((err) => setError(`subscribe ${topic}: ${errorText(err)}`))
    }
    const timer = setInterval(keepAlive, KEEP_ALIVE_MS)
    const clock = setInterval(() => setNow(Date.now()), 1000)
    const onVisible = () => !document.hidden && keepAlive()
    document.addEventListener("visibilitychange", onVisible)
    onCleanup(() => {
      clearInterval(timer)
      clearInterval(clock)
      document.removeEventListener("visibilitychange", onVisible)
      for (const [topic, handler] of Object.entries(handlers)) {
        client.removeListener(`message:${topic}`, handler)
        unsubscribe(topic).catch(() => {})
      }
      command("stop-live").catch(() => {})
    })
    await refreshConfig()
    await keepAlive()
    await refreshCaptures()
  })

  // ------------------------------------------------------------ derived
  const extent = () => live()?.extent ?? gaudi()?.extent ?? [0, 0]
  const peaks = createMemo(() => {
    const counts = live()?.counts
    if (!counts || !showPeaks()) return []
    return findPeaks(counts, extent()[0], extent()[1])
  })
  const darkAge = () => {
    const dark = config()?.dark
    if (!dark) return null
    return dark.age_s + (now() - configAt()) / 1000
  }
  const exposureMs = () => (gaudi() ? gaudi().integration_time_us / 1000 : "")

  // ------------------------------------------------------------ settings
  async function setGaudi(name, extra) {
    await run(name, "set-configuration", extra, refreshConfig)
  }

  function setExposure(ms) {
    const us = Math.round((Number(ms) * 1000) / 100) * 100
    if (!(us > 0)) return
    setGaudi("exposure", { integration_time_us: us })
  }

  function setExtent(index, value) {
    const next = [...(gaudi()?.extent ?? [0, 0])]
    next[index] = Math.round(Number(value))
    if (!(next[1] > next[0])) {
      setError("crop: min must be below max")
      return
    }
    setGaudi("crop", { gaudi_extent: next })
  }

  // ------------------------------------------------------------ calibration
  function addPoint(pixel) {
    if (!picking()) return
    const rounded = Math.round(pixel * 10) / 10
    if (points().some((p) => Math.abs(p.pixel - rounded) < 2)) return
    setPoints([...points(), { pixel: rounded, nm: "" }].sort((a, b) => a.pixel - b.pixel))
  }

  function setPointNm(index, nm) {
    setPoints(points().map((p, i) => (i === index ? { ...p, nm } : p)))
  }

  function usePreset(group, nm) {
    const index = points().findIndex((p) => p.nm === "" || p.nm === undefined)
    if (index < 0) {
      setError("calibration: click a peak on the plot first, then pick its wavelength")
      return
    }
    setPointNm(index, String(nm))
    setCalSource(group)
  }

  async function saveCalibration() {
    const pairs = points()
      .filter((p) => p.nm !== "" && Number.isFinite(Number(p.nm)))
      .map((p) => [p.pixel, Number(p.nm)])
    if (pairs.length < 2) {
      setError("calibration: at least two points with a wavelength are needed")
      return
    }
    await run(
      "calibration",
      "calibrate",
      { kind: "wavelength", points: pairs, source: calSource() },
      async (result) => {
        setMessage(`Calibration ${result.version} saved`)
        setPoints([])
        setPicking(false)
        await refreshConfig()
      },
    )
  }

  // ------------------------------------------------------------ captures
  async function capture(kind) {
    const action = kind === "dark" ? "capture-dark" : "measure"
    const extra = label().trim() ? { label: label().trim() } : {}
    await run(kind === "dark" ? "dark capture" : "capture", action, extra, async (result) => {
      setMessage(`${kind === "dark" ? "Dark" : "Spectrum"} ${result.measurement_id} stored`)
      if (kind !== "dark") setLabel("")
      await Promise.all([refreshConfig(), refreshCaptures()])
    })
  }

  async function exportCsv(measurementId) {
    const extra = measurementId ? { measurement_id: measurementId } : {}
    await run("CSV export", "export-csv", extra, (result) => {
      downloadText(result.filename, result.csv)
    })
  }

  // ---------------------------------------------------------------- view
  const linkText = () => {
    const s = stats()
    if (!s) return "no stats yet"
    const rate = s.frame_rate_hz ? ` · ${s.frame_rate_hz} fps` : ""
    return `${s.link}${rate}${s.last_error ? ` · ${s.last_error}` : ""}`
  }

  return (
    <PageLayout title="Spectrometer">
      <div class={styles.tabs} role="tablist">
        <button
          role="tab"
          aria-selected={tab() === "gaudi"}
          class={tab() === "gaudi" ? "" : "secondary outline"}
          onClick={() => {
            setTab("gaudi")
            keepAlive()
          }}
        >
          Gaudi Labs camera (fallback)
        </button>
        <button
          role="tab"
          aria-selected={tab() === "s11639"}
          class={tab() === "s11639" ? "" : "secondary outline"}
          onClick={() => {
            setTab("s11639")
            command("stop-live").catch(() => {})
          }}
        >
          Hamamatsu S11639 · Red Pitaya (WIP)
        </button>
      </div>

      <Show when={error()}>
        <p class={styles.warning} role="alert">
          {error()}{" "}
          <button class={styles.linkButton} onClick={() => setError("")}>
            dismiss
          </button>
        </p>
      </Show>

      <Show when={tab() === "s11639"}>
        <section class={`panel ${styles.wip}`}>
          <h2>Hamamatsu S11639 via Red Pitaya — work in progress</h2>
          <p>
            The main spectrometer is not ready yet. The service picks its source at start
            (<code>SPECTROMETER_SOURCE=stemlab</code> for the Red Pitaya,{" "}
            <code>gaudi</code> for the camera kit); this tab does not switch it.
          </p>
          <div class="status-row">
            <span>Running source</span>
            <strong>{serviceSource() || "unknown"}</strong>
          </div>
          <div class="status-row">
            <span>Link</span>
            <strong>{linkText()}</strong>
          </div>
          <div class="control-row">
            <button disabled>Capture dark</button>
            <button disabled>Measure</button>
          </div>
        </section>
      </Show>

      <Show when={tab() === "gaudi"}>
        <Show when={serviceSource() && serviceSource() !== "gaudi"}>
          <p class={styles.notice}>
            The spectrometer service is running with source “{serviceSource()}”. Start it with{" "}
            <code>SPECTROMETER_SOURCE=gaudi</code> to use the camera kit.
          </p>
        </Show>

        <section class="panel">
          <div class="panel-heading">
            <div>
              <h2>Camera</h2>
              <p class="muted">
                Drag the yellow band onto the spectrum line (edges resize). Dashed lines: crop.
              </p>
            </div>
            <span class="status-pill">{linkText()}</span>
          </div>
          <CameraView
            frame={frame()}
            disabled={!!busy()}
            onRows={(rows) => setGaudi("band", { gaudi_rows: rows })}
          />
          <Show when={frame() && frame().max_pixel < DARK_IMAGE_MAX}>
            <p class={styles.notice}>
              The camera image is black (brightest pixel {frame().max_pixel}; the camera's black
              level is about 20): almost no light reaches the camera. Point the fiber at a light,
              e.g. a phone torch on white paper, or raise the exposure (50–100 ms is typical).
            </p>
          </Show>
          <div class="control-row" style={{ "margin-top": "0.5rem" }}>
            <button
              class="secondary"
              disabled={!!busy()}
              onClick={() =>
                run("auto band", "auto-band", {}, async (result) => {
                  setMessage(`Band set to rows ${result.rows[0]}–${result.rows[1]}`)
                  await refreshConfig()
                })
              }
            >
              Auto set band
            </button>
            <span class="muted">
              rows {gaudi()?.rows?.join("–") ?? "?"} · channel {gaudi()?.channel ?? "?"} ·{" "}
              {gaudi()?.orientation ?? "?"}
            </span>
          </div>
        </section>

        <section class={`panel ${styles.stack}`}>
          <div class="panel-heading">
            <div>
              <h2>Live spectrum</h2>
              <p class="muted">
                Preview only, not stored
                {live()?.filter > 0 ? ` · filtered (EMA ${live().filter})` : ""}
                {paused() ? " · paused" : ""}
              </p>
            </div>
            <button class="secondary outline" onClick={() => setPaused(!paused())}>
              {paused() ? "Resume" : "Pause"}
            </button>
          </div>
          <SpectrumPlot
            counts={live()?.counts}
            extent={extent()}
            coefficients={coefficients()}
            unit={unit()}
            yMax={Number(yMax()) > 0 ? Number(yMax()) : null}
            fullScale={live()?.full_scale}
            saturated={!!live()?.saturated}
            peaks={peaks()}
            points={points()}
            colourScale={colourScale()}
            onPick={picking() ? addPoint : null}
          />
          <Show when={live()?.saturated}>
            <p class={styles.warning} role="alert">
              Saturated: {live().saturated_pixels} camera pixels ({live().saturated_pct} %)
              clip at {live().pixel_saturation_level}. Lower the exposure or the light.
            </p>
          </Show>
          <div class={styles.facts}>
            <span>
              max pixel{" "}
              <strong>
                {live()?.max_pixel ?? "–"} / {live()?.pixel_saturation_level ?? "–"}
              </strong>
            </span>
            <span>
              exposure <strong>{live() ? live().integration_time_us / 1000 : "–"} ms</strong>
            </span>
            <span>
              full scale <strong>{live()?.full_scale ?? "–"}</strong>
            </span>
            <span>
              calibration <strong>{live()?.wavelength_cal_version ?? "–"}</strong>
            </span>
            <Show when={live()?.measuring}>
              <span>
                <strong>capturing…</strong>
              </span>
            </Show>
          </div>

          <div class={styles.checks}>
            <label>
              <input
                type="checkbox"
                role="switch"
                checked={unit() === "nm"}
                disabled={!coefficients()}
                onChange={(e) => setUnit(e.currentTarget.checked ? "nm" : "px")}
              />
              Wavelength axis (nm){coefficients() ? "" : " — calibrate first"}
            </label>
            <label>
              <input
                type="checkbox"
                checked={showPeaks()}
                onChange={(e) => setShowPeaks(e.currentTarget.checked)}
              />
              Peaks
            </label>
            <label>
              <input
                type="checkbox"
                checked={colourScale()}
                disabled={!coefficients()}
                onChange={(e) => setColourScale(e.currentTarget.checked)}
              />
              Colour scale
            </label>
          </div>

          <div class={styles.fields}>
            <label>
              Exposure (ms)
              <input
                type="number"
                step="0.1"
                min={gaudi() ? gaudi().integration_time_min_us / 1000 : 0.1}
                max={gaudi() ? gaudi().integration_time_max_us / 1000 : undefined}
                value={exposureMs()}
                disabled={!!busy()}
                onChange={(e) => setExposure(e.currentTarget.value)}
              />
            </label>
            <label>
              Frames averaged (captures)
              <input
                type="number"
                min="1"
                step="1"
                value={gaudi()?.n_average ?? ""}
                disabled={!!busy()}
                onChange={(e) =>
                  setGaudi("frames averaged", {
                    n_average: Math.max(1, Math.round(Number(e.currentTarget.value))),
                  })
                }
              />
            </label>
            <label>
              Live filter {gaudi()?.live_filter ?? 0}
              <input
                type="range"
                min="0"
                max="0.9"
                step="0.1"
                value={gaudi()?.live_filter ?? 0}
                disabled={!!busy()}
                onChange={(e) =>
                  setGaudi("filter", { live_filter: Number(e.currentTarget.value) })
                }
              />
            </label>
            <label>
              Crop min (px)
              <input
                type="number"
                min="0"
                step="1"
                value={gaudi()?.extent?.[0] ?? ""}
                disabled={!!busy()}
                onChange={(e) => setExtent(0, e.currentTarget.value)}
              />
            </label>
            <label>
              Crop max (px)
              <input
                type="number"
                min="1"
                max={gaudi()?.width}
                step="1"
                value={gaudi()?.extent?.[1] ?? ""}
                disabled={!!busy()}
                onChange={(e) => setExtent(1, e.currentTarget.value)}
              />
            </label>
            <label>
              Y max (empty = auto)
              <input
                type="number"
                min="1"
                placeholder="auto"
                value={yMax()}
                onInput={(e) => setYMax(e.currentTarget.value)}
              />
            </label>
            <label>
              Channel
              <select
                value={gaudi()?.channel ?? "Y"}
                disabled={!!busy()}
                onChange={(e) => setGaudi("channel", { gaudi_channel: e.currentTarget.value })}
              >
                <For each={["Y", "gray", "R", "G", "B", "sum"]}>
                  {(c) => <option value={c}>{c}</option>}
                </For>
              </select>
            </label>
            <label>
              Orientation
              <select
                value={gaudi()?.orientation ?? "blue_left"}
                disabled={!!busy()}
                onChange={(e) =>
                  setGaudi("orientation", { gaudi_orientation: e.currentTarget.value })
                }
              >
                <option value="blue_left">blue on the left</option>
                <option value="blue_right">blue on the right</option>
              </select>
            </label>
          </div>

          <div class="control-row" style={{ "margin-top": "0.75rem" }}>
            <button
              class="secondary"
              disabled={!!busy()}
              onClick={() =>
                run("store settings", "store-settings", {}, async (result) => {
                  setMessage(`Settings stored in ${result.path}`)
                  await refreshConfig()
                })
              }
            >
              Store settings
            </button>
            <button
              class="secondary outline"
              disabled={!!busy()}
              onClick={() =>
                run("reset settings", "reset-settings", {}, async () => {
                  setMessage("Settings back to the defaults")
                  await refreshConfig()
                })
              }
            >
              Reset default
            </button>
            <span class="muted">
              {gaudi()?.settings_stored ? "stored settings in use" : "defaults (nothing stored)"}
            </span>
          </div>
        </section>

        <div class={styles.grid}>
          <section class="panel">
            <h2>Captures</h2>
            <p class="muted">
              Only these are stored: averaged raw counts, counts/ms, the dark used and the
              settings.
            </p>
            <div class="status-row">
              <span>Dark</span>
              <strong>
                {config()?.dark
                  ? `${formatAge(darkAge())}${config().dark.usable ? "" : " · not usable with these settings"}`
                  : "none"}
              </strong>
            </div>
            <label class={styles.small}>
              Label (optional)
              <input
                type="text"
                maxLength="200"
                placeholder="e.g. torch on paper"
                value={label()}
                onInput={(e) => setLabel(e.currentTarget.value)}
              />
            </label>
            <div class="control-row">
              <button class="secondary" disabled={!!busy()} onClick={() => capture("dark")}>
                Capture dark
              </button>
              <button disabled={!!busy()} onClick={() => capture("spectrum")}>
                Capture spectrum
              </button>
              <button class="secondary outline" disabled={!!busy()} onClick={() => exportCsv()}>
                Export live CSV
              </button>
            </div>
            <Show when={config() && !config().dark?.usable}>
              <p class={styles.notice}>
                No dark for this exposure and band: a capture is stored without dark
                subtraction. Cover the fiber and capture a dark first.
              </p>
            </Show>
            <p class="muted" role="status">
              {busy() ? `${busy()}…` : message()}
            </p>

            <h3>Recent captures</h3>
            <div class="table-wrap">
              <table class={styles.small}>
                <thead>
                  <tr>
                    <th>Time (UTC)</th>
                    <th>Kind</th>
                    <th>Label</th>
                    <th>Exp. ms</th>
                    <th>Frames</th>
                    <th>Sat.</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  <For
                    each={captures()}
                    fallback={
                      <tr>
                        <td colspan="7" class="muted">
                          No captures yet
                        </td>
                      </tr>
                    }
                  >
                    {(c) => (
                      <tr title={`${c.measurement_id} · ${c.wavelength_cal_version}`}>
                        <td>{String(c.t_start).replace("T", " ").slice(0, 19)}</td>
                        <td>{c.kind}</td>
                        <td>{c.label}</td>
                        <td>{c.integration_time_us ? c.integration_time_us / 1000 : ""}</td>
                        <td>{c.n_averaged}</td>
                        <td>{c.saturated_frames || ""}</td>
                        <td>
                          <button
                            class={styles.linkButton}
                            onClick={() => exportCsv(c.measurement_id)}
                          >
                            CSV
                          </button>
                        </td>
                      </tr>
                    )}
                  </For>
                </tbody>
              </table>
            </div>
            <button class={styles.linkButton} onClick={refreshCaptures}>
              refresh list
            </button>
          </section>

          <section class="panel">
            <h2>Wavelength calibration</h2>
            <div class="status-row">
              <span>Active</span>
              <strong>
                {wavelength()?.calibrated
                  ? `${wavelength().version} (degree ${wavelength().degree})`
                  : "none — pixel axis"}
              </strong>
            </div>
            <Show when={wavelength()?.calibrated && wavelength().rms_residual_nm != null}>
              <div class="status-row">
                <span>RMS residual</span>
                <strong>{Number(wavelength().rms_residual_nm).toFixed(2)} nm</strong>
              </div>
            </Show>
            <For each={wavelength()?.warnings ?? []}>
              {(w) => <p class={styles.notice}>{w}</p>}
            </For>

            <label style={{ "margin-top": "0.75rem" }}>
              <input
                type="checkbox"
                role="switch"
                checked={picking()}
                onChange={(e) => setPicking(e.currentTarget.checked)}
              />
              Click peaks on the plot to add points
            </label>

            <p class={`muted ${styles.small}`}>Reference lines (fill the next empty point):</p>
            <For each={PRESETS}>
              {(preset) => (
                <>
                  <span class={styles.small}>{preset.group}</span>
                  <div class={styles.presets}>
                    <For each={preset.lines}>
                      {(line) => (
                        <button
                          class="secondary outline"
                          onClick={() => usePreset(preset.group, line.nm)}
                        >
                          {line.label} {line.nm}
                        </button>
                      )}
                    </For>
                  </div>
                </>
              )}
            </For>

            <table class={styles.small}>
              <thead>
                <tr>
                  <th>Pixel</th>
                  <th>Now at</th>
                  <th>Wavelength (nm)</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                <Index
                  each={points()}
                  fallback={
                    <tr>
                      <td colspan="4" class="muted">
                        {picking() ? "Click a peak on the plot" : "Turn on point picking"}
                      </td>
                    </tr>
                  }
                >
                  {(p, i) => (
                    <tr>
                      <td>{p().pixel}</td>
                      <td>
                        {coefficients()
                          ? `${pixelToNm(coefficients(), p().pixel).toFixed(1)} nm`
                          : "–"}
                      </td>
                      <td>
                        <input
                          class={styles.pointNm}
                          type="number"
                          step="0.1"
                          value={p().nm}
                          onInput={(e) => setPointNm(i, e.currentTarget.value)}
                        />
                      </td>
                      <td>
                        <button
                          class={styles.linkButton}
                          onClick={() => setPoints(points().filter((_, j) => j !== i))}
                        >
                          remove
                        </button>
                      </td>
                    </tr>
                  )}
                </Index>
              </tbody>
            </table>
            <Show when={points().length === 2}>
              <p class={styles.notice}>2-point linear, no residual, ±10 nm at best.</p>
            </Show>
            <div class="control-row">
              <button disabled={!!busy() || points().length < 2} onClick={saveCalibration}>
                Save calibration
              </button>
              <button
                class="secondary outline"
                disabled={!points().length}
                onClick={() => setPoints([])}
              >
                Clear points
              </button>
            </div>
          </section>

          <section class="panel">
            <h2>Light source</h2>
            <div class="status-row">
              <span>LED</span>
              <strong>{config()?.led ?? "manual / embedded control not connected"}</strong>
            </div>
            <p class="muted">
              Switch the lamp by hand. The page does not control any light.
            </p>
            <div class="status-row">
              <span>Service</span>
              <strong>
                {status()?.status ?? "unknown"}
                {status()?.detail ? ` · ${status().detail}` : ""}
              </strong>
            </div>
            <div class="status-row">
              <span>Camera</span>
              <strong>
                {gaudi()
                  ? `${gaudi().width}×${gaudi().height} @ ${gaudi().fps} fps`
                  : "–"}
              </strong>
            </div>
          </section>
        </div>
      </Show>
    </PageLayout>
  )
}
