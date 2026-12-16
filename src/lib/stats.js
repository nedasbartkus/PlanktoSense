// TODO Adjust to Rock 5B
import { statfs } from "fs/promises"
import mime from "mime"
import os from "node:os"

import { walk } from "./helpers.js"

// Defaults remain the upstream Pi paths; the env vars let non-Pi hosts use
// their own data directory without changing the dashboard nodes.
const DATA_PATH = process.env.PLANKTOSCOPE_DATA_PATH || "/home/pi/data"
const STORAGE_PATH = process.env.PLANKTOSCOPE_STORAGE_PATH || "/home/pi/"

export async function countImageAcquired() {
  let c = 0
  for await (const p of walk(`${DATA_PATH}/img/`)) {
    if (mime.getType(p)?.startsWith("image/")) {
      c++
    }
  }
  return c
}

export async function countObjectSegmented() {
  let c = 0
  for await (const p of walk(`${DATA_PATH}/objects/`)) {
    if (mime.getType(p)?.startsWith("image/")) {
      c++
    }
  }
  return c
}

async function statfsWithFallback() {
  try {
    return await statfs(STORAGE_PATH, { bigint: false })
  } catch (err) {
    if (err.code !== "ENOENT") throw err
    // The Pi path does not exist on dev hosts; report the temp filesystem.
    return await statfs(os.tmpdir(), { bigint: false })
  }
}

export async function getStorageInfo() {
  const { blocks, bsize, bavail } = await statfsWithFallback()

  /* Total data blocks in filesystem */
  const total = blocks * bsize
  /* Free blocks in filesystem */
  // const free = bfree * bsize
  /* Free blocks available to unprivileged user */
  const avail = bavail * bsize

  const used = total - avail

  const percent_used = Math.round((100 * used) / total)
  const percent_free = Math.round((100 * avail) / total)

  return { percent_free, percent_used }
}
