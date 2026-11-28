// TODO Adjust to Rock 5B
import "../index.css"
import PageLayout from "../components/PageLayout.jsx"

import { createSignal, onCleanup, onMount } from "solid-js"
import { useSubmission, action } from "@solidjs/router"

import { client, request } from "../../../lib/mqtt.js"

export default function Factory() {
  const [eeprom, setEeprom] = createSignal(null)
  const [loadState, setLoadState] = createSignal("disconnected")
  const [loadError, setLoadError] = createSignal("")

  async function loadEEPROM() {
    if (!client.connected) {
      setLoadState("disconnected")
      return
    }

    setLoadState("loading")
    setLoadError("")

    let timeout
    try {
      const data = await Promise.race([
        request("factory/init"),
        new Promise((_, reject) => {
          timeout = setTimeout(
            () => reject(new Error("Timed out waiting for factory data.")),
            10000,
          )
        }),
      ])
      setEeprom(data)
      setLoadState("loaded")
    } catch (error) {
      console.error("Could not load factory EEPROM", error)
      setLoadError(error instanceof Error ? error.message : String(error))
      setLoadState("error")
    } finally {
      clearTimeout(timeout)
    }
  }

  function onConnect() {
    void loadEEPROM()
  }

  function onDisconnect() {
    setLoadState("disconnected")
  }

  onMount(() => {
    client.on("connect", onConnect)
    client.on("offline", onDisconnect)
    client.on("close", onDisconnect)

    if (client.connected) {
      void loadEEPROM()
    }

    onCleanup(() => {
      client.removeListener("connect", onConnect)
      client.removeListener("offline", onDisconnect)
      client.removeListener("close", onDisconnect)
    })
  })

  const updateFactoryAction = action(async (data) => {
    const {
      serial_number,
      hardware_version,
      eeprom_version,
      led_operating_time,
      ...fields
    } = Object.fromEntries(data.entries())

    fields.custom_data = {
      serial_number,
      hardware_version,
      eeprom_version: parseInt(eeprom_version, 10),
      led_operating_time: parseInt(led_operating_time, 10),
    }

    await request("factory/update", fields)

    void loadEEPROM()
  })

  const submission = useSubmission(updateFactoryAction)

  let disabled = true

  return (
    <PageLayout title="Factory settings">
      <section class="panel">
        {loadState() === "loading" && (
          <p role="status">Loading EEPROM data…</p>
        )}
        {loadState() === "disconnected" && (
          <p role="status">Disconnected from the instrument. Waiting to reconnect.</p>
        )}
        {loadState() === "error" && (
          <p role="alert">Could not load EEPROM data: {loadError()}</p>
        )}
        {loadState() !== "loading" && loadState() !== "loaded" && (
          <button type="button" class="secondary" onClick={loadEEPROM}>
            Retry
          </button>
        )}
        <form action={updateFactoryAction} method="post">
          <fieldset class="grid">
            <legend>
              <hgroup>
                <h4>Raspberry Pi HAT</h4>
                <p>Standard EEPROM fields</p>
              </hgroup>
            </legend>
            <div>
              <label>
                product_uuid
                <input
                  name="product_uuid"
                  readonly={disabled}
                  value={eeprom()?.product_uuid}
                />
              </label>
              <label>
                product_id
                <input
                  name="product_id"
                  readonly={disabled}
                  value={eeprom()?.product_id}
                />
              </label>
              <label>
                product_ver
                <input
                  name="product_ver"
                  readonly={disabled}
                  value={eeprom()?.product_ver}
                />
              </label>
            </div>
            <div>
              <label>
                product
                <input
                  name="product"
                  readonly={disabled}
                  value={eeprom()?.product}
                />
              </label>
              {/* <label>
                  current_supply
                  <input
                    name="current_supply"
                    type="number"
                    readonly={disabled}
                    value={EEPROM?.current_supply}
                  />
                </label>*/}
              <label>
                dt_blob
                <input
                  name="dt_blob"
                  readonly={disabled}
                  value={eeprom()?.dt_blob}
                />
              </label>
              <label>
                vendor
                <input
                  name="vendor"
                  readonly={disabled}
                  value={eeprom()?.vendor}
                />
              </label>
            </div>
          </fieldset>

          <hr />

          <fieldset class="grid">
            <legend>
              <hgroup>
                <h4>PlanktoSense</h4>
                <p>Custom EEPROM fields</p>
              </hgroup>
            </legend>
            <label>
              serial_number
              <input
                name="serial_number"
                value={eeprom()?.custom_data?.serial_number}
              />
            </label>
            <label>
              led_operating_time
              <input
                name="led_operating_time"
                type="number"
                value={eeprom()?.custom_data?.led_operating_time}
              />
            </label>
          </fieldset>

          <fieldset class="grid">
            <label>
              hardware_version
              <input
                name="hardware_version"
                value={eeprom()?.custom_data?.hardware_version}
              />
            </label>
            <label>
              eeprom_version
              <input
                name="eeprom_version"
                type="number"
                readonly={disabled}
                value={eeprom()?.custom_data?.eeprom_version}
              />
            </label>
          </fieldset>

          <button
            disabled={loadState() !== "loaded" || submission.pending}
            aria-busy={submission.pending}
            type="submit"
          >
            Save
          </button>
        </form>
      </section>
    </PageLayout>
  )
}
