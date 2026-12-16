#!/usr/bin/env node

// PlanktoCam viewer API, ported from the standalone server.py.
//
// The frontend (planktocam_viewer.html) talks to these routes through the
// reverse proxy. In mock mode nothing touches the network or hardware; in
// real mode the routes proxy the Pi camera and drive the TMC2209 stepper.

import { spawn } from "node:child_process"
import { existsSync } from "node:fs"
import { mkdir, writeFile } from "node:fs/promises"
import os from "node:os"
import path from "node:path"
import { Readable } from "node:stream"

import express from "express"

const BOUNDARY = "frame"
const MAX_FRAME_BYTES = 10_000_000
const TINY_JPEG = Buffer.from(
  "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////2wBDAf//////////////////////////////////////////////////////////////////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAP/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAP/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCdABmX/9k=",
  "base64",
)
// Non-empty placeholder clip for the hardware-free mock recorder. Generated once
// with ffmpeg (160x120, 1s); real mode still records from the Pi camera.
const MOCK_MP4 = Buffer.from(
  "AAAAIGZ0eXBpc29tAAACAGlzb21pc28yYXZjMW1wNDEAAAN4bW9vdgAAAGxtdmhkAAAAAAAAAAAAAAAAAAAD6AAAA+gAAQAAAQAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAgAAAqJ0cmFrAAAAXHRraGQAAAADAAAAAAAAAAAAAAABAAAAAAAAA+gAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAABAAAAAAKAAAAB4AAAAAAAkZWR0cwAAABxlbHN0AAAAAAAAAAEAAAPoAAAQAAABAAAAAAIabWRpYQAAACBtZGhkAAAAAAAAAAAAAAAAAAAoAAAAKABVxAAAAAAALWhkbHIAAAAAAAAAAHZpZGUAAAAAAAAAAAAAAABWaWRlb0hhbmRsZXIAAAABxW1pbmYAAAAUdm1oZAAAAAEAAAAAAAAAAAAAACRkaW5mAAAAHGRyZWYAAAAAAAAAAQAAAAx1cmwgAAAAAQAAAYVzdGJsAAAAwXN0c2QAAAAAAAAAAQAAALFhdmMxAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAKAAeABIAAAASAAAAAAAAAABFUxhdmM2My4yNC4xMDAgbGlieDI2NAAAAAAAAAAAAAAAGP//AAAAN2F2Y0MBZAAK/+EAGmdkAAqs2UKEflwEQAAAAwBAAAADAoPEiWWAAQAGaOvjyyLA/fj4AAAAABBwYXNwAAAAAQAAAAEAAAAUYnRydAAAAAAAABjoAAAAAAAAABhzdHRzAAAAAAAAAAEAAAAFAAAIAAAAABRzdHNzAAAAAAAAAAEAAAABAAAAOGN0dHMAAAAAAAAABQAAAAEAABAAAAAAAQAAKAAAAAABAAAQAAAAAAEAAAAAAAAAAQAACAAAAAAcc3RzYwAAAAAAAAABAAAAAQAAAAUAAAABAAAAKHN0c3oAAAAAAAAAAAAAAAUAAALmAAAAEAAAAA0AAAANAAAADQAAABRzdGNvAAAAAAAAAAEAAAOqAAAAYnVkdGEAAABabWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAbWRpcmFwcGwAAAAAAAAAAAAAAAAtaWxzdAAAACWpdG9vAAAAHWRhdGEAAAABAAAAAExhdmY2My4xNi4xMDAAAAAIZnJlZQAAAyVtZGF0AAACrQYF//+p3EXpvebZSLeWLNgg2SPu73gyNjQgLSBjb3JlIDE2NSByMzIyMiBiMzU2MDVhIC0gSC4yNjQvTVBFRy00IEFWQyBjb2RlYyAtIENvcHlsZWZ0IDIwMDMtMjAyNSAtIGh0dHA6Ly93d3cudmlkZW9sYW4ub3JnL3gyNjQuaHRtbCAtIG9wdGlvbnM6IGNhYmFjPTEgcmVmPTMgZGVibG9jaz0xOjA6MCBhbmFseXNlPTB4MzoweDExMyBtZT1oZXggc3VibWU9NyBwc3k9MSBwc3lfcmQ9MS4wMDowLjAwIG1peGVkX3JlZj0xIG1lX3JhbmdlPTE2IGNocm9tYV9tZT0xIHRyZWxsaXM9MSA4eDhkY3Q9MSBjcW09MCBkZWFkem9uZT0yMSwxMSBmYXN0X3Bza2lwPTEgY2hyb21hX3FwX29mZnNldD0tMiB0aHJlYWRzPTQgbG9va2FoZWFkX3RocmVhZHM9MSBzbGljZWRfdGhyZWFkcz0wIG5yPTAgZGVjaW1hdGU9MSBpbnRlcmxhY2VkPTAgYmx1cmF5X2NvbXBhdD0wIGNvbnN0cmFpbmVkX2ludHJhPTAgYmZyYW1lcz0zIGJfcHlyYW1pZD0yIGJfYWRhcHQ9MSBiX2JpYXM9MCBkaXJlY3Q9MSB3ZWlnaHRiPTEgb3Blbl9nb3A9MCB3ZWlnaHRwPTIga2V5aW50PTI1MCBrZXlpbnRfbWluPTUgc2NlbmVjdXQ9NDAgaW50cmFfcmVmcmVzaD0wIHJjX2xvb2thaGVhZD00MCByYz1jcmYgbWJ0cmVlPTEgY3JmPTIzLjAgcWNvbXA9MC42MCBxcG1pbj0wIHFwbWF4PTY5IHFwc3RlcD00IGlwX3JhdGlvPTEuNDAgYXE9MToxLjAwAIAAAAAxZYiEABL//vet34FNwys1a7pXOLTLq5Q0PVH388FdamovxZzJ/mWAoIuAAnoKXEpugQAAAAxBmiRsQ//+qZYAesAAAAAJQZ5CeIIfABPxAAAACQGeYXRD/wAsYAAAAAkBnmNqQ/8ALGE=",
  "base64",
)

function expandHome(value) {
  if (value === "~") return os.homedir()
  if (value.startsWith("~/")) return path.join(os.homedir(), value.slice(2))
  return value
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

function pad(n, length = 2) {
  return String(n).padStart(length, "0")
}

function stamp() {
  const d = new Date()
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`
}

function stampMicro() {
  const d = new Date()
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}_${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}_${pad(d.getMilliseconds(), 3)}000`
}

function fail(res, code, error) {
  const message = error?.message || error
  return res.status(code).json({ error: String(message) })
}

/**
 * Register the PlanktoCam viewer routes on the existing Express app.
 *
 * @param {object} app Express application
 * @param {object} options
 * @param {boolean} options.mock when true, never use hardware or the network
 * @param {string} options.dataPath data root used by mock snapshots/recordings
 */
export function registerPlanktocamRoutes(app, { mock, dataPath }) {
  const baseUrl = process.env.PLANKTOCAM_BASE_URL || "http://10.55.0.2"
  const streamUrl =
    process.env.PLANKTOCAM_STREAM_URL || `${baseUrl.replace(/\/$/, "")}/stream.mjpg`
  const saveDir = expandHome(process.env.PLANKTOCAM_SAVE_DIR || "~/planktocam_files")
  const stepperScript = expandHome(
    process.env.PLANKTOCAM_STEPPER_SCRIPT || "~/planktocam_viewer/stepper.py",
  )
  const stepperWebDir = path.dirname(stepperScript)
  const serialPort = process.env.PLANKTOCAM_SERIAL_PORT || "/dev/ttyS2"
  const python = process.env.PLANKTOCAM_PYTHON || "python3"

  const jsonBody = express.json({ limit: "1mb" })
  const body = (req) => req.body || {}

  // Recording state mirrors the module globals in server.py.
  const rec = { proc: null, file: null, startedAt: null, stderr: "", spawnError: null }

  // Mock camera state: a tiny simulation of a clipping/exposure feedback loop.
  const cam = {
    zoom: 2,
    fx: 0.5,
    fy: 0.5,
    ev: 0,
    gain: 1.2,
    sharpness: 87.3,
    peak: 92.0,
    exposure_us: 22000,
    overexp: 6.0,
  }

  function mockStatus() {
    return {
      zoom: cam.zoom,
      sharpness: cam.sharpness,
      peak: cam.peak,
      clipped_pct: Math.round(cam.overexp * 10) / 10,
      exposure_us: cam.exposure_us,
      gain: cam.gain,
      ev: cam.ev,
      fx: cam.fx,
      fy: cam.fy,
      ev_supported: true,
      source: "mock",
    }
  }

  function mockSetEv(ev) {
    cam.ev = ev
    cam.overexp = Math.max(0, 6 + ev * 3)
    cam.exposure_us = Math.round(22000 + ev * 3000)
    cam.sharpness = Math.round((87.3 + Math.abs(ev) * 0.7) * 10) / 10
  }

  // --- Pi helpers (real mode) ------------------------------------------------

  async function piGetJson(requestPath, timeoutMs = 5000) {
    const res = await fetch(`${baseUrl.replace(/\/$/, "")}${requestPath}`, {
      signal: AbortSignal.timeout(timeoutMs),
    })
    if (!res.ok) throw new Error(`Camera HTTP ${res.status} for GET ${requestPath}`)
    return res.json()
  }

  async function piPostJson(requestPath, timeoutMs = 8000) {
    const res = await fetch(`${baseUrl.replace(/\/$/, "")}${requestPath}`, {
      method: "POST",
      signal: AbortSignal.timeout(timeoutMs),
    })
    if (!res.ok) throw new Error(`Camera HTTP ${res.status} for POST ${requestPath}`)
    return res.json()
  }

  async function autoEvReal() {
    let status = await piGetJson("/status")
    if (status.error) return { ok: false, error: status.error }
    if (status.ev_supported !== undefined && !status.ev_supported) {
      return { ok: false, error: "Camera backend does not support manual EV adjustment." }
    }

    let ev = Number(status.ev ?? 0)
    const stepsTaken = []
    for (let i = 0; i < 6; i += 1) {
      status = await piGetJson("/status")
      const clipped = Number(status.clipped_pct ?? 0)
      const expUs = status.exposure_us
      const gain = status.gain
      ev = Number(status.ev ?? ev)

      let newEv
      if (clipped > 1.5 && ev > -2.0) {
        newEv = Math.max(-2.0, Math.round((ev - 1.0) * 10) / 10)
      } else if (
        clipped === 0.0 &&
        expUs != null &&
        expUs < 15000 &&
        (gain == null || gain < 1.5) &&
        ev < 2.0
      ) {
        newEv = Math.min(2.0, Math.round((ev + 1.0) * 10) / 10)
      } else {
        break
      }
      if (newEv === ev) break

      await piPostJson(`/ev?ev=${encodeURIComponent(newEv)}`)
      stepsTaken.push(newEv)
      ev = newEv
      await sleep(450)
    }

    const finalStatus = await piGetJson("/status")
    return {
      ok: true,
      ev: finalStatus.ev,
      clipped_pct: finalStatus.clipped_pct,
      steps_taken: stepsTaken,
      status: finalStatus,
    }
  }

  // --- Recording helpers ----------------------------------------------------

  function isRecording() {
    return rec.proc != null && rec.proc.exitCode === null
  }

  function recordingStatus() {
    if (isRecording()) {
      return {
        recording: true,
        file: rec.file,
        elapsed: Math.round(((Date.now() - (rec.startedAt || Date.now())) / 100) * 10) / 10,
      }
    }
    rec.proc = null
    return { recording: false, file: rec.file, elapsed: 0 }
  }

  function waitForExit(child, timeoutMs) {
    return new Promise((resolve) => {
      if (child.exitCode !== null) return resolve(true)
      let settled = false
      const finish = (value) => {
        if (settled) return
        settled = true
        clearTimeout(timer)
        child.off("exit", onExit)
        resolve(value)
      }
      const onExit = () => finish(true)
      const timer = setTimeout(() => finish(false), timeoutMs)
      child.once("exit", onExit)
    })
  }

  async function stopRecordingReal() {
    if (!isRecording()) {
      rec.proc = null
      return { ok: false, error: "No active recording", recording: false }
    }
    const saved = rec.file
    const child = rec.proc
    try {
      child.kill("SIGINT")
      if (!(await waitForExit(child, 8000))) {
        child.kill("SIGTERM")
        await waitForExit(child, 3000)
      }
    } catch (error) {
      return { ok: false, error: String(error?.message || error), recording: false }
    } finally {
      rec.proc = null
      rec.startedAt = null
    }
    return { ok: true, recording: false, file: saved }
  }

  async function startRecordingReal() {
    if (isRecording()) {
      return { ok: false, error: `Already recording to ${rec.file}`, recording: true }
    }

    const file = path.join(saveDir, `video_${stamp()}.mp4`)
    await mkdir(path.dirname(file), { recursive: true })
    const args = [
      "-hide_banner",
      "-loglevel",
      "error",
      "-use_wallclock_as_timestamps",
      "1",
      "-f",
      "mjpeg",
      "-i",
      streamUrl,
      "-c:v",
      "libx264",
      "-preset",
      "ultrafast",
      "-crf",
      "22",
      "-pix_fmt",
      "yuv420p",
      "-movflags",
      "+faststart",
      file,
    ]

    try {
      const child = spawn("ffmpeg", args, { stdio: ["ignore", "ignore", "pipe"] })
      rec.proc = child
      rec.stderr = ""
      rec.spawnError = null
      child.stderr.setEncoding("utf8")
      child.stderr.on("data", (chunk) => {
        rec.stderr += chunk
      })
      child.on("error", (error) => {
        rec.spawnError = error
      })

      await sleep(400)
      if (rec.spawnError) {
        rec.proc = null
        return {
          ok: false,
          error: "ffmpeg is not installed (run: sudo apt install -y ffmpeg)",
        }
      }
      if (child.exitCode !== null) {
        const error = rec.stderr.trim()
        rec.proc = null
        return { ok: false, error: error || "ffmpeg failed to start" }
      }
      rec.file = file
      rec.startedAt = Date.now()
      return { ok: true, recording: true, file }
    } catch (error) {
      rec.proc = null
      return { ok: false, error: String(error?.message || error) }
    }
  }

  if (!mock) {
    process.on("exit", () => {
      if (isRecording()) {
        try {
          rec.proc.kill("SIGTERM")
        } catch {
          // nothing left to do during shutdown
        }
      }
    })
  }

  async function saveFrameReal() {
    const res = await fetch(streamUrl, { signal: AbortSignal.timeout(10000) })
    if (!res.ok || !res.body) throw new Error(`Upstream stream HTTP ${res.status}`)
    const reader = res.body.getReader()
    const chunks = []
    let total = 0
    try {
      while (total < MAX_FRAME_BYTES) {
        const { done, value } = await reader.read()
        if (done) break
        chunks.push(Buffer.from(value))
        total += value.length
        const buf = Buffer.concat(chunks)
        const start = buf.indexOf(Buffer.from([0xff, 0xd8]))
        const end = start >= 0 ? buf.indexOf(Buffer.from([0xff, 0xd9]), start + 2) : -1
        if (start >= 0 && end >= 0) {
          const jpeg = buf.subarray(start, end + 2)
          const file = path.join(saveDir, `frame_${stampMicro()}.jpg`)
          await mkdir(path.dirname(file), { recursive: true })
          await writeFile(file, jpeg)
          return { file }
        }
      }
      throw new Error("Could not extract JPEG frame from stream")
    } finally {
      try {
        await reader.cancel()
      } catch {
        // stream may already be closed
      }
    }
  }

  // --- Stepper helpers ------------------------------------------------------

  // Simple promise queue so UART commands never overlap.
  let uartTail = Promise.resolve()
  function withUartLock(task) {
    const result = uartTail.then(task, task)
    uartTail = result.then(
      () => {},
      () => {},
    )
    return result
  }

  function spawnCapture(command, args, { cwd, timeoutMs }) {
    return new Promise((resolve) => {
      let child
      try {
        child = spawn(command, args, { cwd })
      } catch (error) {
        return resolve({ spawnError: error })
      }
      let stdout = ""
      let stderr = ""
      let timedOut = false
      let spawnError = null
      child.stdout.setEncoding("utf8")
      child.stderr.setEncoding("utf8")
      child.stdout.on("data", (chunk) => {
        stdout += chunk
      })
      child.stderr.on("data", (chunk) => {
        stderr += chunk
      })
      child.on("error", (error) => {
        spawnError = error
      })
      const timer = setTimeout(() => {
        timedOut = true
        try {
          child.kill("SIGKILL")
        } catch {
          // already gone
        }
      }, timeoutMs)
      child.on("close", (code) => {
        clearTimeout(timer)
        resolve({ code, stdout, stderr, timedOut, spawnError })
      })
    })
  }

  async function runStepper(args, timeoutMs) {
    if (!existsSync(stepperScript)) {
      return { ok: false, error: `stepper.py not found at ${stepperScript}` }
    }
    return withUartLock(async () => {
      const result = await spawnCapture(
        python,
        [stepperScript, "--port", serialPort, ...args],
        { cwd: stepperWebDir, timeoutMs },
      )
      if (result.timedOut) {
        const addr = args[0] === "--addr" && args.length >= 2 ? args[1] : "0x02"
        await spawnCapture(
          python,
          [stepperScript, "--port", serialPort, "--addr", addr, "stop"],
          { cwd: stepperWebDir, timeoutMs: 5000 },
        )
        return { ok: false, error: "Motor command timed out; sent stop." }
      }
      if (result.spawnError) {
        return { ok: false, error: String(result.spawnError.message || result.spawnError) }
      }
      const output = `${result.stdout}\n${result.stderr}`.trim()
      return { ok: result.code === 0, returncode: result.code, output }
    })
  }

  function buildMotionArgs(subcmd, data, signedMm = null) {
    const addr = String(data.addr ?? "0x02")
    const speed = String(Math.trunc(Number(data.speed ?? (subcmd === "nudge" ? 4000 : 6000))))
    const duration = String(Number(data.duration ?? (subcmd === "nudge" ? 0.4 : 2.0)))
    const irun = String(Math.trunc(Number(data.irun ?? 1)))
    const ihold = String(Math.trunc(Number(data.ihold ?? 1)))
    const leadMm = String(Number(data.lead_mm ?? 0.5))
    const stepsPerRev = String(Math.trunc(Number(data.steps_per_rev ?? 20)))
    const mres = String(Math.trunc(Number(data.mres ?? 4)))
    const vactualScale = String(Number(data.vactual_scale ?? 1.4))

    const args = [
      "--addr",
      addr,
      subcmd,
      "--speed",
      speed,
      "--duration",
      duration,
      "--irun",
      irun,
      "--ihold",
      ihold,
      "--lead-mm",
      leadMm,
      "--steps-per-rev",
      stepsPerRev,
      "--mres",
      mres,
      "--vactual-scale",
      vactualScale,
    ]

    if (signedMm !== null && signedMm !== undefined) {
      args.push("--mm", String(signedMm))
    } else if (data.mm !== null && data.mm !== undefined && data.mm !== "") {
      args.push("--mm", String(Number(data.mm)))
    }
    return args
  }

  function signedDistance(data) {
    if (data.mm === null || data.mm === undefined || data.mm === "") return null
    const magnitude = Math.abs(Number(data.mm))
    if (data.direction === "rev") return -magnitude
    if (data.direction === "fwd") return magnitude
    return Number(data.mm)
  }

  function motorMock(endpoint, data) {
    const addr = String(data.addr ?? "0x02")
    if (endpoint === "status") {
      return {
        ok: true,
        returncode: 0,
        output: `Mock TMC2209 status @ ${addr}\nEnabled: yes  IRUN: ${data.irun ?? 1}  IHOLD: ${data.ihold ?? 1}\nUART: mock (no serial port accessed)`,
      }
    }
    if (endpoint === "stop") {
      return { ok: true, returncode: 0, output: `Mock motor ${addr} stopped and disabled.` }
    }
    if (endpoint === "nudge") {
      const mm = signedDistance(data)
      return {
        ok: true,
        returncode: 0,
        output: `Mock nudge @ ${addr}: ${mm ?? 0} mm at speed ${data.speed ?? 4000} for ${data.duration ?? 0.4}s (no hardware moved).`,
      }
    }
    return {
      ok: true,
      returncode: 0,
      output: `Mock run cycle @ ${addr}: fwd / pause / rev at speed ${data.speed ?? 6000}, ${data.duration ?? 2.0}s per leg (no hardware moved).`,
    }
  }

  // --- MJPEG streams --------------------------------------------------------

  function mockSvgFrame() {
    const ts = new Date().toISOString()
    const t = Date.now() / 1000
    const cx = 320 + Math.sin(t) * 130
    const cy = 240 + Math.cos(t * 0.73) * 95
    return `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480" viewBox="0 0 640 480">
  <rect width="640" height="480" fill="#05070a"/>
  <circle cx="${cx}" cy="${cy}" r="80" fill="#1d4d6b" stroke="#2f81f7" stroke-width="3"/>
  <circle cx="${cx - 18}" cy="${cy - 16}" r="20" fill="#7fd1ff" opacity="0.7"/>
  <text x="16" y="36" fill="#e6edf3" font-family="monospace" font-size="24">Mock PlanktoCam</text>
  <text x="16" y="64" fill="#8b949e" font-family="monospace" font-size="16">${ts}</text>
  <text x="16" y="462" fill="#8b949e" font-family="monospace" font-size="14">offline mock frame</text>
</svg>`
  }

  function serveMockStream(req, res) {
    res.writeHead(200, {
      "Content-Type": `multipart/x-mixed-replace; boundary=${BOUNDARY}`,
      "Cache-Control": "no-store",
      Connection: "keep-alive",
    })
    let closed = false
    let timer = null
    const cleanup = () => {
      if (closed) return
      closed = true
      if (timer) clearInterval(timer)
      try {
        res.end()
      } catch {
        // client already disconnected
      }
    }
    const sendFrame = () => {
      if (closed) return
      const frame = Buffer.from(mockSvgFrame(), "utf8")
      try {
        res.write(`--${BOUNDARY}\r\nContent-Type: image/svg+xml\r\nContent-Length: ${frame.length}\r\n\r\n`)
        res.write(frame)
        res.write("\r\n")
      } catch {
        cleanup()
      }
    }
    sendFrame()
    timer = setInterval(sendFrame, 200)
    req.on("close", cleanup)
    res.on("close", cleanup)
  }

  async function proxyRealStream(req, res) {
    const controller = new AbortController()
    let cleaned = false
    let nodeStream = null
    const cleanup = () => {
      if (cleaned) return
      cleaned = true
      try {
        controller.abort()
      } catch {
        // already aborted
      }
      if (nodeStream) {
        try {
          nodeStream.destroy()
        } catch {
          // already destroyed
        }
      }
      try {
        res.end()
      } catch {
        // client already disconnected
      }
    }

    try {
      const upstream = await fetch(streamUrl, { signal: controller.signal })
      if (!upstream.ok || !upstream.body) {
        throw new Error(`Upstream stream HTTP ${upstream.status}`)
      }
      res.writeHead(200, {
        "Content-Type":
          upstream.headers.get("content-type") ||
          `multipart/x-mixed-replace; boundary=${BOUNDARY}`,
        "Cache-Control": "no-store",
      })
      nodeStream = Readable.fromWeb(upstream.body)
      nodeStream.on("error", cleanup)
      nodeStream.pipe(res)
      req.on("close", cleanup)
      res.on("close", cleanup)
    } catch (error) {
      if (!res.headersSent) fail(res, 502, `Upstream stream error: ${error?.message || error}`)
      else cleanup()
    }
  }

  // --- Routes ---------------------------------------------------------------

  app.get("/stream.mjpg", (req, res) => {
    if (mock) return serveMockStream(req, res)
    return proxyRealStream(req, res)
  })

  app.get("/api/cam/status", async (req, res) => {
    if (mock) return res.json(mockStatus())
    try {
      return res.json(await piGetJson("/status"))
    } catch (error) {
      return fail(res, 502, error)
    }
  })

  app.post("/api/cam/view", jsonBody, async (req, res) => {
    try {
      const data = body(req)
      if (mock) {
        if (data.zoom !== null && data.zoom !== undefined) cam.zoom = Math.trunc(Number(data.zoom))
        if (data.fx !== null && data.fx !== undefined) cam.fx = Number(data.fx)
        if (data.fy !== null && data.fy !== undefined) cam.fy = Number(data.fy)
        cam.sharpness = Math.round((87.3 + (cam.zoom - 1) * 3.1) * 10) / 10
        return res.json(mockStatus())
      }
      const params = new URLSearchParams()
      if (data.zoom !== null && data.zoom !== undefined) params.set("zoom", String(Math.trunc(Number(data.zoom))))
      if (data.fx !== null && data.fx !== undefined) params.set("fx", String(Number(data.fx)))
      if (data.fy !== null && data.fy !== undefined) params.set("fy", String(Number(data.fy)))
      const qs = params.toString()
      return res.json(await piPostJson(qs ? `/view?${qs}` : "/view"))
    } catch (error) {
      return fail(res, 500, error)
    }
  })

  app.post("/api/cam/auto-ev", async (req, res) => {
    try {
      let result
      if (mock) {
        const stepsTaken = []
        for (let i = 0; i < 6; i += 1) {
          const status = mockStatus()
          const clipped = Number(status.clipped_pct)
          const ev = Number(status.ev)
          let newEv
          if (clipped > 1.5 && ev > -2.0) {
            newEv = Math.max(-2.0, Math.round((ev - 1.0) * 10) / 10)
          } else if (
            clipped === 0.0 &&
            status.exposure_us != null &&
            status.exposure_us < 15000 &&
            (status.gain == null || status.gain < 1.5) &&
            ev < 2.0
          ) {
            newEv = Math.min(2.0, Math.round((ev + 1.0) * 10) / 10)
          } else {
            break
          }
          if (newEv === ev) break
          mockSetEv(newEv)
          stepsTaken.push(newEv)
          await sleep(450)
        }
        result = {
          ok: true,
          ev: cam.ev,
          clipped_pct: mockStatus().clipped_pct,
          steps_taken: stepsTaken,
          status: mockStatus(),
        }
      } else {
        result = await autoEvReal()
      }
      return res.status(result.ok ? 200 : 500).json(result)
    } catch (error) {
      return fail(res, 500, { ok: false, error: String(error?.message || error) })
    }
  })

  app.get("/api/record/status", (req, res) => res.json(recordingStatus()))

  app.post("/api/record/start", async (req, res) => {
    let result
    if (mock) {
      if (isRecording()) {
        result = { ok: false, error: `Already recording to ${rec.file}`, recording: true }
      } else {
        const file = path.join(dataPath, "planktocam", `video_${stamp()}.mp4`)
        try {
          await mkdir(path.dirname(file), { recursive: true })
          await writeFile(file, MOCK_MP4)
          rec.file = file
          rec.startedAt = Date.now()
          rec.proc = { exitCode: null }
          result = { ok: true, recording: true, file }
        } catch (error) {
          result = { ok: false, error: String(error?.message || error) }
        }
      }
    } else {
      result = await startRecordingReal()
    }
    return res.status(result.ok ? 200 : 500).json(result)
  })

  app.post("/api/record/stop", async (req, res) => {
    let result
    if (mock) {
      if (!isRecording()) {
        result = { ok: false, error: "No active recording", recording: false }
      } else {
        const saved = rec.file
        rec.proc = null
        rec.startedAt = null
        result = { ok: true, recording: false, file: saved }
      }
    } else {
      result = await stopRecordingReal()
    }
    return res.status(result.ok ? 200 : 400).json(result)
  })

  app.post("/save-frame", async (req, res) => {
    try {
      if (mock) {
        const file = path.join(dataPath, "planktocam", `frame_${stampMicro()}.svg`)
        await mkdir(path.dirname(file), { recursive: true })
        await writeFile(file, mockSvgFrame())
        return res.json({ file })
      }
      return res.json(await saveFrameReal())
    } catch (error) {
      return fail(res, 500, error)
    }
  })

  for (const endpoint of ["status", "stop", "nudge", "run"]) {
    app.post(`/api/motor/${endpoint}`, jsonBody, async (req, res) => {
      try {
        const data = body(req)
        let result
        if (mock) {
          result = motorMock(endpoint, data)
        } else if (endpoint === "status") {
          const addr = String(data.addr ?? "0x02")
          result = await runStepper(["--addr", addr, "status"], 10000)
        } else if (endpoint === "stop") {
          const addr = String(data.addr ?? "0x02")
          result = await runStepper(["--addr", addr, "stop"], 10000)
        } else if (endpoint === "nudge") {
          result = await runStepper(buildMotionArgs("nudge", data, signedDistance(data)), 120000)
        } else {
          result = await runStepper(buildMotionArgs("run", data), 180000)
        }
        return res.status(result.ok ? 200 : 500).json(result)
      } catch (error) {
        return fail(res, 500, error)
      }
    })
  }
}

export default registerPlanktocamRoutes
