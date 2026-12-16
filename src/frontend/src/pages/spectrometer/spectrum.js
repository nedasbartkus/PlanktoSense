// Pure helpers for the spectrometer page: pixel <-> nm, peaks, colours, CSV download.

/** Wavelength (nm) of a pixel from polynomial coefficients [c0, c1, ...]. */
export function pixelToNm(coefficients, pixel) {
  let nm = 0
  for (let i = coefficients.length - 1; i >= 0; i--) {
    nm = nm * pixel + coefficients[i]
  }
  return nm
}

/** Pixel of a wavelength inside [lo, hi] (the calibration is monotonic), or null. */
export function nmToPixel(coefficients, nm, lo, hi) {
  let a = lo
  let b = hi
  let fa = pixelToNm(coefficients, a) - nm
  const fb = pixelToNm(coefficients, b) - nm
  if (fa === 0) return a
  if (fb === 0) return b
  if (fa * fb > 0) return null
  for (let i = 0; i < 40; i++) {
    const mid = (a + b) / 2
    const fm = pixelToNm(coefficients, mid) - nm
    if (fa * fm <= 0) {
      b = mid
    } else {
      a = mid
      fa = fm
    }
  }
  return (a + b) / 2
}

/** Round tick positions covering [min, max]. */
export function niceTicks(min, max, target = 8) {
  const span = max - min
  if (!(span > 0)) return []
  const raw = span / target
  const power = 10 ** Math.floor(Math.log10(raw))
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw)
  const ticks = []
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-9; v += step) {
    ticks.push(Math.round(v / step) * step)
  }
  return ticks
}

/**
 * Local maxima of counts[from..to), strongest first, at sub-pixel positions.
 * A peak must stand `minProminence` (fraction of the signal range) above the
 * higher of the two valleys next to it.
 */
export function findPeaks(counts, from, to, { max = 12, minProminence = 0.04 } = {}) {
  const n = to - from
  if (n < 7) return []
  const smooth = new Float64Array(n)
  for (let i = 0; i < n; i++) {
    let sum = 0
    let count = 0
    for (let k = -2; k <= 2; k++) {
      const j = i + k
      if (j >= 0 && j < n) {
        sum += counts[from + j]
        count++
      }
    }
    smooth[i] = sum / count
  }
  let lo = Infinity
  let hi = -Infinity
  for (const v of smooth) {
    if (v < lo) lo = v
    if (v > hi) hi = v
  }
  const range = hi - lo
  if (!(range > 0)) return []
  const peaks = []
  for (let i = 1; i < n - 1; i++) {
    if (!(smooth[i] > smooth[i - 1] && smooth[i] >= smooth[i + 1])) continue
    let left = smooth[i]
    for (let j = i - 1; j >= 0 && smooth[j] <= smooth[i]; j--) {
      if (smooth[j] < left) left = smooth[j]
    }
    let right = smooth[i]
    for (let j = i + 1; j < n && smooth[j] <= smooth[i]; j++) {
      if (smooth[j] < right) right = smooth[j]
    }
    const prominence = smooth[i] - Math.max(left, right)
    if (prominence < minProminence * range) continue
    const denom = smooth[i - 1] - 2 * smooth[i] + smooth[i + 1]
    const shift = denom < 0 ? (0.5 * (smooth[i - 1] - smooth[i + 1])) / denom : 0
    peaks.push({
      pixel: from + i + Math.max(-0.5, Math.min(0.5, shift)),
      value: smooth[i],
      prominence,
    })
  }
  peaks.sort((a, b) => b.prominence - a.prominence)
  const kept = []
  for (const peak of peaks) {
    if (kept.every((k) => Math.abs(k.pixel - peak.pixel) >= 8)) kept.push(peak)
    if (kept.length >= max) break
  }
  return kept.sort((a, b) => a.pixel - b.pixel)
}

/** Approximate display colour of a wavelength; grey outside the visible range. */
export function wavelengthColour(nm) {
  let r = 0
  let g = 0
  let b = 0
  if (nm >= 380 && nm < 440) {
    r = (440 - nm) / 60
    b = 1
  } else if (nm < 490) {
    g = (nm - 440) / 50
    b = 1
  } else if (nm < 510) {
    g = 1
    b = (510 - nm) / 20
  } else if (nm < 580) {
    r = (nm - 510) / 70
    g = 1
  } else if (nm < 645) {
    r = 1
    g = (645 - nm) / 65
  } else if (nm <= 780) {
    r = 1
  } else {
    return "rgb(120, 120, 120)"
  }
  if (nm < 380) return "rgb(120, 120, 120)"
  const fade =
    nm < 420
      ? 0.3 + (0.7 * (nm - 380)) / 40
      : nm > 700
        ? 0.3 + (0.7 * (780 - nm)) / 80
        : 1
  const c = (v) => Math.round(255 * v * fade)
  return `rgb(${c(r)}, ${c(g)}, ${c(b)})`
}

export function downloadText(filename, text, type = "text/csv") {
  const url = URL.createObjectURL(new Blob([text], { type }))
  const link = document.createElement("a")
  link.href = url
  link.download = filename
  link.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function formatAge(seconds) {
  if (seconds < 90) return `${Math.round(seconds)} s ago`
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`
  return `${(seconds / 3600).toFixed(1)} h ago`
}

/** Reference lines offered in the calibration panel. */
export const PRESETS = [
  {
    group: "White LED (phone torch), ±10 nm",
    lines: [
      { label: "LED blue peak", nm: 450 },
      { label: "LED 2nd order", nm: 900 },
    ],
  },
  {
    group: "Fluorescent lamp",
    lines: [
      { label: "Hg", nm: 435.8 },
      { label: "Hg", nm: 546.1 },
      { label: "Eu", nm: 611.6 },
    ],
  },
  {
    group: "Daylight (Fraunhofer, dark lines)",
    lines: [
      { label: "F", nm: 486.1 },
      { label: "D", nm: 589.3 },
      { label: "C", nm: 656.3 },
    ],
  },
]

export const CHL_BAND_NM = [670, 700]
