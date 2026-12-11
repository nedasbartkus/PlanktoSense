import multer from "multer"
import { mkdir } from "node:fs/promises"
import os from "node:os"
import path from "node:path"
import { readProperty } from "../../lib/dbus-helpers.js"
import { reboot } from "../../lib/hardware.js"

import app from "./app.js"
import { watchProperty } from "../../lib/dbus-helpers.js"
import {
  getInstaller,
  getBundleInfo,
  triggerInstall,
  checkForUpdate,
} from "../../lib/software.js"
import { procedure, publish } from "../../lib/mqtt.js"

const MOCK = process.env.PLANKTOSCOPE_MOCK === "1"
const UPLOAD_DIR =
  process.env.PLANKTOSCOPE_UPLOAD_TMP ||
  (MOCK ? path.join(os.tmpdir(), "planktosense-uploads") : "/data/tmp")
await mkdir(UPLOAD_DIR, { recursive: true })

const uploads = multer({ dest: UPLOAD_DIR })
app.post("/api/update/upload", uploads.single("bundle"), async (req, res) => {
  if (MOCK) {
    return res.status(200).json({
      version: process.env.PLANKTOSCOPE_MOCK_VERSION || "dev",
      build: "dev",
      compatible: "dev",
      uri: req.file?.path,
    })
  }

  const info = await getBundleInfo(req.file.path)
  res.status(200)
  res.json(info)
})

const props = [
  "Operation",
  "LastError",
  "Progress",
  /* "Compatible", "Variant", */
]
// const signals = ["Completed"]

async function getStatus() {
  const installer = await getInstaller()
  const values = await Promise.all(
    props.map((prop) => readProperty(installer, prop)),
  )
  const obj = Object.fromEntries(props.map((key, i) => [key, values[i]]))
  return obj
}

async function publishStatus() {
  const status = await getStatus()
  await publish("software-updater/status", status, null, {
    retain: true,
  })
}

if (!MOCK) {
  await procedure("software-updater", async (data) => {
    if (data.action == "poll") {
      await poll()
      return
    }

    if (data.action == "install") {
      await triggerInstall(data.uri)
      return
    }

    if (data.action == "info") {
      return getBundleInfo(data.uri)
    }

    if (data.action == "reboot") {
      setTimeout(() => {
        reboot().catch(console.error)
      }, 1000)
      return
    }
  })
}

async function poll() {
  const bundle_info = await checkForUpdate()
  await publish(
    "software-updater/update-available",
    [!!bundle_info, bundle_info],
    null,
    {
      retain: true,
    },
  )
}

if (!MOCK) {
  ;(async () => {
    const installer = await getInstaller()
    if (!installer) return console.log("Installer not available")

    await publishStatus()

    props.forEach((prop) => {
      watchProperty(installer, prop).subscribe(() => publishStatus())
    })
  })()
}

if (import.meta.main) {
  console.log(await getStatus())
  // const bundle_info = await getBundleInfo(url)
  // console.log(bundle_info)
}
