// Session service (controller/session) behind the proxy at /sessions/ on port 80: record and
// snapshot camera + spectrometer, list, download (zip) and delete sessions on the Rock.
// makeUrl targets port 80 so this also works when the page itself is opened on :3000.
import { makeUrl } from "../helpers.js"

export const GROUPS = [
  ["camera", "Camera images"],
  ["spectrometer", "Spectrometer CSV"],
]

export function sessionUrl(path) {
  // makeUrl sets the URL's pathname, which would encode a "?" as %3F: give it the path only
  // and set the query separately.
  const [pathname, query = ""] = path.split("?", 2)
  const url = makeUrl(`/sessions/api${pathname}`)
  url.search = query
  return url.toString()
}

export async function sessionApi(path, options) {
  const response = await fetch(sessionUrl(path), { cache: "no-store", ...options })
  const data = await response.json().catch(() => ({}))
  if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`)
  return data
}

export function downloadUrl(id, groups) {
  const include = groups.length ? `?include=${groups.join(",")}` : ""
  return sessionUrl(`/sessions/${encodeURIComponent(id)}/download${include}`)
}

export function formatBytes(bytes) {
  const value = Number(bytes)
  if (!Number.isFinite(value) || value < 0) return "–"
  const units = ["B", "kB", "MB", "GB", "TB"]
  let i = 0
  let v = value
  while (v >= 1000 && i < units.length - 1) {
    v /= 1000
    i += 1
  }
  return `${v.toFixed(v >= 100 || i === 0 ? 0 : 1)} ${units[i]}`
}

export function formatDuration(seconds) {
  const s = Math.max(0, Math.round(Number(seconds) || 0))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const pad = (n) => String(n).padStart(2, "0")
  return `${pad(h)}:${pad(m)}:${pad(s % 60)}`
}
