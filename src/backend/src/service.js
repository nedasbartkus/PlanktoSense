#!/usr/bin/env node

import path from "node:path"
import os from "node:os"
import { mkdir, writeFile } from "node:fs/promises"

import express from "express"

import { readSoftwareConfig, removeConfig } from "../../lib/file-config.js"
import { capture } from "../../lib/scope.js"

import app from "./app.js"
import { registerPlanktocamRoutes } from "./planktocam.js"

// TODO: Adjust to Rock 5B.
const MOCK = process.env.PLANKTOSCOPE_MOCK === "1"
const DATA_PATH =
  process.env.PLANKTOSCOPE_DATA_PATH ||
  (MOCK ? path.join(os.tmpdir(), "planktosense-data") : "/home/pi/data")
const API_PORT = process.env.PLANKTOSCOPE_API_PORT || "80"
const BACKEND_PORT = process.env.PLANKTOSCOPE_BACKEND_PORT || 4000

// Tiny JPEG so /api/capture works without a camera in the mock profile.
const MOCK_JPEG = Buffer.from(
  "/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////2wBDAf//////////////////////////////////////////////////////////////////////////////////////wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAP/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAP/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCdABmX/9k=",
  "base64",
)

app.use("/api/files/", express.static(DATA_PATH))

// PlanktoCam viewer API (camera, MJPEG stream, recording, TMC2209 stepper).
registerPlanktocamRoutes(app, { mock: MOCK, dataPath: DATA_PATH })

if (!MOCK) {
  await import("./factory.js")
  // await import("./config.js")
  await import("./led-operating-time.js")
  await import("./network.js")
}
await import("./update.js")

process.title = "planktoscope-org.backend"

app.post("/api/capture", async (req, res) => {
  const result = MOCK
    ? await mockCapture()
    : await capture({ jpeg: true })

  const relative_path = path.relative(DATA_PATH, result.jpeg)

  const url = new URL(req.headers.origin)
  url.port = API_PORT
  url.pathname = path.join("/api/files/", relative_path)

  res.json({ url_jpeg: url })
})

async function mockCapture() {
  const jpeg = path.join(DATA_PATH, "captures", "mock.jpg")
  await mkdir(path.dirname(jpeg), { recursive: true })
  await writeFile(jpeg, MOCK_JPEG)
  return { jpeg }
}

app.post("/api/reset", async (req, res) => {
  await removeConfig()
  res.status(200)
  res.end()
})

app.get("/", async (req, res) => {
  const software_config = await readSoftwareConfig()

  if (software_config?.user_setup !== true) {
    return res.redirect(302, "/ps/node-red-v2/dashboard/setup")
  }

  return res.redirect(302, "/ps/node-red-v2/dashboard")
})

app.listen(BACKEND_PORT, () => {
  console.log(`Backend listening on :${BACKEND_PORT} (mock: ${MOCK})`)
})
