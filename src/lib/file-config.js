import { rm, writeFile, mkdir } from "fs/promises"
import { readFile, access, constants, copyFile } from "fs/promises"
import os from "node:os"
import path from "node:path"

// Upstream Pi defaults; override for Rock 5B or a dev host.
const MOCK = process.env.PLANKTOSCOPE_MOCK === "1"
const CONFIG_DIR =
  process.env.PLANKTOSCOPE_CONFIG_DIR ||
  (MOCK
    ? path.join(os.tmpdir(), "planktosense-config")
    : "/home/pi/PlanktoScope")
const DEFAULTS_DIR =
  process.env.PLANKTOSCOPE_DEFAULT_CONFIGS_DIR ||
  "/opt/PlanktoScope/default-configs"
const HARDWARE_PATH = `${CONFIG_DIR}/hardware.json`
const SOFTWARE_PATH = `${CONFIG_DIR}/config.json`
const CALIBRATION_PATH = `${CONFIG_DIR}/calibration.json`
const CALIBRATION_DEFAULTS_PATH = `${DEFAULTS_DIR}/calibration.json`

async function hasConfig(path) {
  try {
    await access(path, constants.R_OK)
    return true
  } catch {
    return false
  }
}

export async function initConfigFiles(hardware_version) {
  await mkdir(CONFIG_DIR, { recursive: true })

  await Promise.all([
    copyFile(
      `${DEFAULTS_DIR}/${hardware_version}.config.json`,
      SOFTWARE_PATH,
    ),
    copyFile(
      `${DEFAULTS_DIR}/${hardware_version}.hardware.json`,
      HARDWARE_PATH,
    ),
    // Create calibration.json from defaults if it doesn't exist yet.
    // Unlike config/hardware, this never overwrites — preserving user calibrations.
    hasConfig(CALIBRATION_PATH).then(
      (exists) =>
        !exists && copyFile(CALIBRATION_DEFAULTS_PATH, CALIBRATION_PATH),
    ),
  ])
}

async function updateConfig(path, values) {
  await mkdir(CONFIG_DIR, { recursive: true })

  const config = (await readConfig(path)) || {}

  Object.assign(config, values)

  await writeFile(path, JSON.stringify(config, null, 2))
}

async function readConfig(path) {
  let data

  try {
    data = await readFile(path, { encoding: "utf8" })
  } catch (err) {
    if (err.code === "ENOENT") return null
    throw err
  }

  return JSON.parse(data)
}

export async function removeConfig() {
  await Promise.all([
    rm(HARDWARE_PATH, { force: true }),
    rm(SOFTWARE_PATH, { force: true }),
    rm(CALIBRATION_PATH, { force: true }),
  ])
}

export async function hasSoftwareConfig(...args) {
  return hasConfig(SOFTWARE_PATH, ...args)
}

export async function hasHardwareConfig(...args) {
  return hasConfig(HARDWARE_PATH, ...args)
}

export async function updateSoftwareConfig(...args) {
  return updateConfig(SOFTWARE_PATH, ...args)
}

export async function updateHardwareConfig(...args) {
  return updateConfig(HARDWARE_PATH, ...args)
}

export async function readSoftwareConfig(...args) {
  return readConfig(SOFTWARE_PATH, ...args)
}

export async function readHardwareConfig(...args) {
  return readConfig(HARDWARE_PATH, ...args)
}

export async function readCalibrationConfig() {
  return readConfig(CALIBRATION_PATH)
}

export async function updateCalibrationConfig(...args) {
  return updateConfig(CALIBRATION_PATH, ...args)
}

export async function hasCalibrationConfig() {
  return hasConfig(CALIBRATION_PATH)
}
