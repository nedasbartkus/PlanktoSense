import { For, Show, createSignal, onCleanup, onMount } from "solid-js"
import PageLayout from "../components/PageLayout.jsx"
import {
  GROUPS,
  downloadUrl,
  formatBytes,
  formatDuration,
  sessionApi,
} from "../services/sessions.js"

// Sessions saved on the Rock by the session service (controller/session): one row per
// recording or snapshot, downloaded as one zip (camera images and/or spectrometer CSV, plus
// session.json and index.csv) and deletable from the Rock. Record and Snapshot are on the
// Preview page.

const kindLabel = { recording: "Recording", snapshot: "Snapshot", legacy: "Older snapshots" }

function formatStart(iso) {
  if (!iso) return "–"
  const date = new Date(iso)
  return Number.isNaN(date.getTime())
    ? iso
    : date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })
}

function contents(session) {
  const parts = []
  const frames = session.camera?.frames
  if (frames != null) {
    parts.push(
      session.kind === "snapshot"
        ? session.camera?.ok === false
          ? "camera failed"
          : "full-res JPEG + DNG"
        : `${frames} ${session.kind === "legacy" ? "files" : "frames"}`,
    )
  }
  const rows = session.spectrometer?.rows
  if (session.kind !== "legacy") {
    parts.push(
      session.spectrometer?.error && !rows
        ? "no spectra"
        : `${rows ?? 0} ${rows === 1 ? "spectrum" : "spectra"}`,
    )
  }
  return parts.join(" · ")
}

function SessionRow(props) {
  const s = () => props.session
  const groups = () => props.groups
  const available = () =>
    GROUPS.filter(([key]) => (s().groups || []).includes(key))
  const chosen = () => groups().filter((g) => (s().groups || []).includes(g))
  const toggle = (key) =>
    props.onGroups(
      groups().includes(key) ? groups().filter((g) => g !== key) : [...groups(), key],
    )
  const recording = () => s().status === "recording"

  return (
    <tr>
      <th scope="row">
        <span>{s().id}</span>
        <br />
        <small class="muted">
          {kindLabel[s().kind] || s().kind}
          <Show when={s().note}> · {s().note}</Show>
        </small>
      </th>
      <td>{formatStart(s().started_utc)}</td>
      <td>
        {s().kind === "recording" && s().duration_s != null
          ? formatDuration(s().duration_s)
          : "–"}
      </td>
      <td>{contents(s())}</td>
      <td>{formatBytes(s().bytes)}</td>
      <td>
        <span
          class="status-pill"
          title={s().stop_reason || ""}
          style={
            s().status === "incomplete"
              ? { color: "var(--pico-del-color)" }
              : recording()
                ? { color: "var(--pico-primary)" }
                : {}
          }
        >
          {recording() ? "Recording…" : s().status === "done" ? "Complete" : s().status}
        </span>
      </td>
      <td>
        <Show when={available().length > 1}>
          <For each={available()}>
            {([key, label]) => (
              <label style={{ display: "block", "font-size": "0.8rem", margin: 0 }}>
                <input
                  type="checkbox"
                  checked={groups().includes(key)}
                  onChange={() => toggle(key)}
                />
                {label}
              </label>
            )}
          </For>
        </Show>
        <a
          role="button"
          class="outline"
          href={chosen().length ? downloadUrl(s().id, chosen()) : undefined}
          aria-disabled={recording() || !chosen().length}
          style={{
            padding: "0.25rem 0.6rem",
            "font-size": "0.8rem",
            "pointer-events": recording() || !chosen().length ? "none" : "auto",
            opacity: recording() || !chosen().length ? 0.5 : 1,
          }}
          download
        >
          Download zip
        </a>
      </td>
      <td>
        <button
          type="button"
          class="secondary outline"
          style={{ padding: "0.25rem 0.6rem", "font-size": "0.8rem" }}
          disabled={recording() || props.busy}
          onClick={() => props.onDelete(s())}
        >
          Delete
        </button>
      </td>
    </tr>
  )
}

export default function Data() {
  const [sessions, setSessions] = createSignal([])
  const [storage, setStorage] = createSignal(null)
  const [error, setError] = createSignal("")
  const [message, setMessage] = createSignal("")
  const [busy, setBusy] = createSignal(false)
  const [loaded, setLoaded] = createSignal(false)
  // What goes into each download, per session id (kept across the 5 s refresh).
  const [choices, setChoices] = createSignal({})
  const allGroups = GROUPS.map(([key]) => key)
  let timer
  let disposed = false

  async function refresh() {
    clearTimeout(timer)
    try {
      const data = await sessionApi("/sessions")
      setSessions(data.sessions || [])
      setStorage(data.storage || null)
      setError("")
    } catch (e) {
      setError(`Session service unreachable: ${e.message}`)
    } finally {
      setLoaded(true)
    }
    if (!disposed) timer = setTimeout(refresh, 5000)
  }

  async function remove(session) {
    const what =
      session.kind === "legacy"
        ? `all ${session.files} older snapshot files`
        : `session ${session.id} (${formatBytes(session.bytes)})`
    if (!window.confirm(`Delete ${what} from the Rock? This cannot be undone.`)) return
    setBusy(true)
    try {
      const res = await sessionApi(`/sessions/${encodeURIComponent(session.id)}`, {
        method: "DELETE",
      })
      setMessage(`Deleted ${session.id}: ${formatBytes(res.deleted_bytes)} freed`)
    } catch (e) {
      setMessage(`Delete failed: ${e.message}`)
    } finally {
      setBusy(false)
      void refresh()
    }
  }

  onMount(refresh)
  onCleanup(() => {
    disposed = true
    clearTimeout(timer)
  })

  const usedPct = () => {
    const st = storage()
    return st && st.total_bytes ? (100 * st.used_bytes) / st.total_bytes : 0
  }

  return (
    <PageLayout title="Data">
      <section class="panel">
        <div class="panel-heading">
          <h2>Storage on the Rock</h2>
          <Show when={storage()} fallback={<span class="muted">–</span>}>
            <strong>{formatBytes(storage().free_bytes)} free</strong>
          </Show>
        </div>
        <Show when={storage()}>
          <progress
            value={usedPct()}
            max="100"
            aria-label={`Storage used: ${Math.round(usedPct())} percent`}
          />
          <p class="muted">
            {formatBytes(storage().used_bytes)} of {formatBytes(storage().total_bytes)} used (
            {Math.round(usedPct())}%) · sessions: {formatBytes(storage().sessions_bytes)}. A
            recording stops by itself when less than 2 GB is free.
          </p>
        </Show>
      </section>

      <section class="panel" style={{ "margin-top": "1rem" }}>
        <div class="panel-heading">
          <div>
            <h2>Sessions</h2>
            <p class="muted">
              Each recording or snapshot from the <a href="/preview">Preview</a> page is one
              session and downloads as one zip. Choose what goes in the zip; session.json and
              index.csv (image ↔ spectrum pairs) are always included.
            </p>
          </div>
          <span class="status-pill">{sessions().length} on the Rock</span>
        </div>
        <Show when={error()}>
          <p style={{ color: "var(--pico-del-color)" }}>{error()}</p>
        </Show>
        <Show when={message()}>
          <p class="muted">{message()}</p>
        </Show>
        <Show
          when={sessions().length}
          fallback={
            <p class="muted">
              {loaded() && !error() ? "No sessions yet." : "Loading…"}
            </p>
          }
        >
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Session</th>
                  <th scope="col">Started</th>
                  <th scope="col">Duration</th>
                  <th scope="col">Contents</th>
                  <th scope="col">Size</th>
                  <th scope="col">Status</th>
                  <th scope="col">Download</th>
                  <th scope="col">
                    <span class="visually-hidden">Delete</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                <For each={sessions()}>
                  {(session) => (
                    <SessionRow
                      session={session}
                      busy={busy()}
                      onDelete={remove}
                      groups={choices()[session.id] ?? allGroups}
                      onGroups={(next) =>
                        setChoices((current) => ({ ...current, [session.id]: next }))
                      }
                    />
                  )}
                </For>
              </tbody>
            </table>
          </div>
        </Show>
      </section>
    </PageLayout>
  )
}
