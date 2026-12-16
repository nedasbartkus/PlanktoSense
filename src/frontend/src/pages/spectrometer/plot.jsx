// Canvas plot of one spectrum line: counts against pixel or wavelength.
import { createEffect, createSignal, onCleanup, onMount } from "solid-js"
import styles from "./styles.module.css"
import {
  CHL_BAND_NM,
  niceTicks,
  nmToPixel,
  pixelToNm,
  wavelengthColour,
} from "./spectrum.js"

const PAD = { left: 56, right: 12, top: 14, bottom: 46 }
const COLOUR_BAR = 8

/**
 * props:
 *   counts       number[] (full line, pixel 0 = blue end)
 *   extent       [lo, hi) pixels shown
 *   coefficients wavelength polynomial, or null when uncalibrated
 *   unit         "nm" | "px"
 *   yMax         number | null (null = auto)
 *   fullScale    counts at which the summed band clips
 *   saturated    boolean
 *   peaks        [{pixel, value}]
 *   points       calibration points [{pixel, nm}]
 *   colourScale  boolean
 *   onPick       (pixel) => void, called on click
 */
export default function SpectrumPlot(props) {
  let wrap
  let canvas
  const [size, setSize] = createSignal({ width: 600, height: 340 })
  const [hover, setHover] = createSignal(null)

  onMount(() => {
    const observer = new ResizeObserver(() => {
      setSize({ width: wrap.clientWidth, height: wrap.clientHeight })
    })
    observer.observe(wrap)
    onCleanup(() => observer.disconnect())
  })

  const calibrated = () => Array.isArray(props.coefficients) && props.coefficients.length >= 2
  const showNm = () => props.unit === "nm" && calibrated()

  function range() {
    const n = props.counts?.length ?? 0
    const lo = Math.max(0, Math.min(props.extent?.[0] ?? 0, n - 2))
    const hi = Math.max(lo + 2, Math.min(props.extent?.[1] ?? n, n))
    return [lo, hi]
  }

  function yTop(lo, hi) {
    if (props.yMax > 0) return props.yMax
    const counts = props.counts || []
    let max = 0
    for (let i = lo; i < hi; i++) if (counts[i] > max) max = counts[i]
    return Math.max(max * 1.08, 10)
  }

  function geometry() {
    const { width, height } = size()
    const [lo, hi] = range()
    const plotW = Math.max(10, width - PAD.left - PAD.right)
    const plotH = Math.max(10, height - PAD.top - PAD.bottom)
    const top = yTop(lo, hi)
    const x = (pixel) => PAD.left + ((pixel - lo) / (hi - 1 - lo)) * plotW
    const y = (value) => PAD.top + plotH - (Math.min(value, top) / top) * plotH
    const pixelAt = (cx) => lo + ((cx - PAD.left) / plotW) * (hi - 1 - lo)
    return { width, height, lo, hi, plotW, plotH, top, x, y, pixelAt }
  }

  function label(pixel) {
    return showNm()
      ? `${pixelToNm(props.coefficients, pixel).toFixed(1)} nm`
      : `px ${Math.round(pixel)}`
  }

  function draw() {
    if (!canvas) return
    const counts = props.counts
    const g = geometry()
    const dpr = window.devicePixelRatio || 1
    canvas.width = Math.round(g.width * dpr)
    canvas.height = Math.round(g.height * dpr)
    const ctx = canvas.getContext("2d")
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
    ctx.clearRect(0, 0, g.width, g.height)
    ctx.font = "11px system-ui, sans-serif"

    if (!counts || counts.length < 2) {
      ctx.fillStyle = "#777"
      ctx.textAlign = "center"
      ctx.fillText("No spectrum yet", g.width / 2, g.height / 2)
      return
    }
    const { lo, hi, x, y, top } = g
    const bottom = PAD.top + g.plotH

    // chl a fluorescence band (only meaningful with a wavelength calibration)
    if (calibrated()) {
      const nmA = pixelToNm(props.coefficients, lo)
      const nmB = pixelToNm(props.coefficients, hi - 1)
      const from = Math.max(CHL_BAND_NM[0], Math.min(nmA, nmB))
      const to = Math.min(CHL_BAND_NM[1], Math.max(nmA, nmB))
      const pa = from < to ? nmToPixel(props.coefficients, from, lo, hi - 1) : null
      const pb = from < to ? nmToPixel(props.coefficients, to, lo, hi - 1) : null
      if (pa !== null && pb !== null) {
        const x0 = Math.min(x(pa), x(pb))
        const x1 = Math.max(x(pa), x(pb))
        ctx.fillStyle = "rgba(46, 125, 50, 0.12)"
        ctx.fillRect(x0, PAD.top, x1 - x0, g.plotH)
        ctx.fillStyle = "#2e7d32"
        ctx.textAlign = x1 > g.width - 150 ? "right" : "left"
        ctx.fillText(
          "chl a fluorescence band (RFU — later)",
          ctx.textAlign === "right" ? x1 - 3 : x0 + 3,
          PAD.top + 12,
        )
      }
    }

    // grid + y axis
    ctx.strokeStyle = "#eee"
    ctx.fillStyle = "#555"
    ctx.textAlign = "right"
    ctx.lineWidth = 1
    for (const v of niceTicks(0, top, 6)) {
      const yy = Math.round(y(v)) + 0.5
      ctx.beginPath()
      ctx.moveTo(PAD.left, yy)
      ctx.lineTo(PAD.left + g.plotW, yy)
      ctx.stroke()
      ctx.fillText(String(v), PAD.left - 5, yy + 4)
    }

    // x axis ticks
    ctx.textAlign = "center"
    if (showNm()) {
      const nmA = pixelToNm(props.coefficients, lo)
      const nmB = pixelToNm(props.coefficients, hi - 1)
      for (const nm of niceTicks(Math.min(nmA, nmB), Math.max(nmA, nmB), 10)) {
        const p = nmToPixel(props.coefficients, nm, lo, hi - 1)
        if (p === null) continue
        tickAt(ctx, x(p), bottom, String(nm))
      }
    } else {
      for (const p of niceTicks(lo, hi - 1, 10)) tickAt(ctx, x(p), bottom, String(p))
    }
    ctx.fillStyle = "#555"
    ctx.fillText(
      showNm() ? "wavelength (nm)" : "pixel (0 = blue end)",
      PAD.left + g.plotW / 2,
      g.height - 4,
    )
    ctx.save()
    ctx.translate(12, PAD.top + g.plotH / 2)
    ctx.rotate(-Math.PI / 2)
    ctx.fillText("counts (band sum)", 0, 0)
    ctx.restore()

    // colour under the curve and the colour bar
    if (props.colourScale && calibrated()) {
      const step = Math.max(1, (hi - lo) / g.plotW)
      for (let p = lo; p < hi - 1; p += step) {
        const colour = wavelengthColour(pixelToNm(props.coefficients, p))
        const x0 = x(p)
        const w = Math.max(1, x(p + step) - x0 + 0.5)
        ctx.fillStyle = colour
        ctx.fillRect(x0, bottom + 1, w, COLOUR_BAR)
        ctx.globalAlpha = 0.35
        const yy = y(counts[Math.round(p)])
        ctx.fillRect(x0, yy, w, bottom - yy)
        ctx.globalAlpha = 1
      }
    }

    // full scale line
    if (props.fullScale > 0 && props.fullScale <= top) {
      const yy = Math.round(y(props.fullScale)) + 0.5
      ctx.strokeStyle = "#c62828"
      ctx.setLineDash([5, 4])
      ctx.beginPath()
      ctx.moveTo(PAD.left, yy)
      ctx.lineTo(PAD.left + g.plotW, yy)
      ctx.stroke()
      ctx.setLineDash([])
      ctx.fillStyle = "#c62828"
      ctx.textAlign = "right"
      ctx.fillText("full scale", PAD.left + g.plotW - 3, yy - 3)
    }

    // the spectrum
    ctx.strokeStyle = props.saturated ? "#c62828" : "#1a237e"
    ctx.lineWidth = 1.25
    ctx.beginPath()
    for (let p = lo; p < hi; p++) {
      const xx = x(p)
      const yy = y(counts[p])
      if (p === lo) ctx.moveTo(xx, yy)
      else ctx.lineTo(xx, yy)
    }
    ctx.stroke()

    // peaks
    ctx.textAlign = "center"
    for (const peak of props.peaks || []) {
      const xx = x(peak.pixel)
      const yy = y(peak.value)
      ctx.fillStyle = "#e65100"
      ctx.beginPath()
      ctx.moveTo(xx, yy - 3)
      ctx.lineTo(xx - 4, yy - 10)
      ctx.lineTo(xx + 4, yy - 10)
      ctx.closePath()
      ctx.fill()
      ctx.fillText(label(peak.pixel), xx, Math.max(PAD.top + 10, yy - 13))
    }

    // calibration points
    ctx.strokeStyle = "#6a1b9a"
    ctx.fillStyle = "#6a1b9a"
    for (const point of props.points || []) {
      if (point.pixel < lo || point.pixel > hi - 1) continue
      const xx = Math.round(x(point.pixel)) + 0.5
      ctx.setLineDash([2, 3])
      ctx.beginPath()
      ctx.moveTo(xx, PAD.top)
      ctx.lineTo(xx, bottom)
      ctx.stroke()
      ctx.setLineDash([])
      ctx.fillText(point.nm ? `${point.nm} nm` : "? nm", xx, bottom - 4)
    }

    // hover readout
    const h = hover()
    if (h !== null && h >= lo && h <= hi - 1) {
      const xx = Math.round(x(h)) + 0.5
      ctx.strokeStyle = "rgba(0,0,0,0.35)"
      ctx.beginPath()
      ctx.moveTo(xx, PAD.top)
      ctx.lineTo(xx, bottom)
      ctx.stroke()
      const p = Math.round(h)
      const text = `${label(h)} · px ${p} · ${Math.round(counts[p])} counts`
      ctx.fillStyle = "#222"
      ctx.textAlign = xx > g.width / 2 ? "right" : "left"
      ctx.fillText(text, xx + (xx > g.width / 2 ? -5 : 5), PAD.top + 26)
    }
  }

  function tickAt(ctx, xx, bottom, text) {
    ctx.strokeStyle = "#bbb"
    ctx.beginPath()
    ctx.moveTo(Math.round(xx) + 0.5, bottom)
    ctx.lineTo(Math.round(xx) + 0.5, bottom + COLOUR_BAR + 4)
    ctx.stroke()
    ctx.fillStyle = "#555"
    ctx.fillText(text, xx, bottom + COLOUR_BAR + 15)
  }

  createEffect(draw)

  function pixelOf(event) {
    const rect = canvas.getBoundingClientRect()
    return geometry().pixelAt(event.clientX - rect.left)
  }

  function onClick(event) {
    if (!props.onPick || !props.counts?.length) return
    const [lo, hi] = range()
    const pixel = pixelOf(event)
    if (pixel < lo || pixel > hi - 1) return
    // snap to a detected peak near the click (within ~1 % of the range)
    const tolerance = Math.max(4, (hi - lo) / 100)
    const near = (props.peaks || [])
      .map((peak) => ({ peak, d: Math.abs(peak.pixel - pixel) }))
      .filter(({ d }) => d <= tolerance)
      .sort((a, b) => a.d - b.d)[0]
    props.onPick(near ? near.peak.pixel : Math.round(pixel))
  }

  return (
    <div
      ref={wrap}
      class={`${styles.plot} ${props.saturated ? styles.plotSaturated : ""}`}
    >
      <canvas
        ref={canvas}
        onClick={onClick}
        onPointerMove={(event) => setHover(pixelOf(event))}
        onPointerLeave={() => setHover(null)}
        role="img"
        aria-label="Live spectrum plot"
      />
    </div>
  )
}
