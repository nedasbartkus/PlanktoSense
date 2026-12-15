import { For, createSignal, onCleanup } from "solid-js"
import { client, startClassicSegmentation, stopSegmentation } from "../../services/device.js"
import PageLayout from "../../components/PageLayout.jsx"
import styles from "./styles.module.css"

const imageRows = [
  ["OSM2024", "S001", "A01", "Paul", 262, "Yes"],
  ["OSM2024", "S002", "A01", "Yves", 159, "No"],
  ["OSM2024", "S003", "A01", "Jean", 237, "Yes"],
  ["OSM2024", "S004", "A01", "Gerard", 356, "Yes"],
  ["OSM2024", "S005", "A01", "Thibaut", 452, "No"],
  ["OSM2024", "S006", "A01", "Jérémy", 452, "No"],
  ["OSM2024", "S007", "A01", "...", 452, "No"],
  ["OSM2023", "S001", "A01", "...", 452, "No"],
  ["OSM2023", "S002", "A01", "...", 452, "No"],
  ["OSM2023", "S003", "A01", "...", 452, "No"],
  ["OSM2023", "S004", "A01", "...", 452, "No"],
]

const acquisitionRows = [
  ["A01", "0h", "Finished"],
  ["A02", "5h", "In progress"],
  ["A03", "4h", "To do"],
]

const terminalStatuses = new Set(["Ready", "Done", "Interrupted", "Busy", "Dead"])

export default function Segmentation() {
  const [connected, setConnected] = createSignal(client.connected)
  const [running, setRunning] = createSignal(false)
  const [pending, setPending] = createSignal(false)
  const [status, setStatus] = createSignal("Waiting for segmenter")
  const [notice, setNotice] = createSignal("")
  const [error, setError] = createSignal("")
  let statusRevision = 0

  function onConnect() {
    setConnected(true)
  }

  function onDisconnect() {
    setConnected(false)
  }

  function onStatus(message) {
    const nextStatus = message?.status
    if (typeof nextStatus !== "string") return

    statusRevision += 1
    setStatus(nextStatus)
    setNotice("")
    setRunning(
      !terminalStatuses.has(nextStatus) &&
        !nextStatus.startsWith("An exception"),
    )
  }

  client.on("connect", onConnect)
  client.on("offline", onDisconnect)
  client.on("close", onDisconnect)
  client.on("message:status/segmenter", onStatus)

  client.subscribeAsync("status/segmenter").catch((subscribeError) => {
    console.error("Could not subscribe to segmentation status", subscribeError)
    setError("Could not read segmentation status. Check the device connection.")
  })

  onCleanup(() => {
    client.removeListener("connect", onConnect)
    client.removeListener("offline", onDisconnect)
    client.removeListener("close", onDisconnect)
    client.removeListener("message:status/segmenter", onStatus)
    client.unsubscribeAsync("status/segmenter").catch((unsubscribeError) => {
      console.error("Could not unsubscribe from segmentation status", unsubscribeError)
    })
  })

  async function sendCommand(command, label) {
    const currentRevision = statusRevision
    setPending(true)
    setError("")
    setNotice(`Sending ${label} command…`)
    try {
      await command()
      if (currentRevision === statusRevision) {
        setNotice("Command sent; waiting for segmenter status.")
      }
    } catch (commandError) {
      console.error(`Could not send ${label} segmentation command`, commandError)
      setError("Command failed. Check the device connection and try again.")
      setNotice("")
    } finally {
      setPending(false)
    }
  }

  return (
    <PageLayout title="Segmentation">
      <div class={styles.segmentationPage}>
        <div class={styles.inventory}>
          <section class={styles.panel} aria-labelledby="images-heading">
            <h2 id="images-heading">Images</h2>
            <p class={styles.demoNote}>
              Example inventory. Start runs classic segmentation on all available
              image folders.
            </p>
            <div class={styles.tableWrap}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">Project name</th>
                    <th scope="col">Sample ID</th>
                    <th scope="col">Acquisition ID</th>
                    <th scope="col">Operator</th>
                    <th scope="col">Images</th>
                    <th scope="col">Segmented</th>
                  </tr>
                </thead>
                <tbody>
                  <For each={imageRows}>
                    {(row) => (
                      <tr>
                        <For each={row}>
                          {(value) => <td>{value}</td>}
                        </For>
                      </tr>
                    )}
                  </For>
                </tbody>
              </table>
            </div>
          </section>
        </div>

        <aside class={styles.queue} aria-label="Segmentation controls">
          <section class={styles.panel} aria-labelledby="queue-heading">
            <h2 id="queue-heading">Acquisition queue</h2>
            <div class={styles.tableWrap}>
              <table>
                <thead>
                  <tr>
                    <th scope="col">Acquisition ID</th>
                    <th scope="col">Estimated time</th>
                    <th scope="col">Status</th>
                  </tr>
                </thead>
                <tbody>
                  <For each={acquisitionRows}>
                    {([id, time, state]) => (
                      <tr>
                        <td>{id}</td>
                        <td>{time}</td>
                        <td>{state}</td>
                      </tr>
                    )}
                  </For>
                </tbody>
              </table>
            </div>
          </section>

          <section class={styles.runner} aria-label="Classic segmentation">
            <p class={styles.connection}>
              {connected() ? "Device connected" : "Device offline"}
            </p>
            <p class={styles.status} role="status" aria-live="polite">
              {notice() || status()}
            </p>
            {error() && <p class={styles.error} role="alert">{error()}</p>}
            <div class={styles.actions}>
              <button
                class={styles.stopButton}
                type="button"
                disabled={!connected() || !running() || pending()}
                onClick={() => void sendCommand(stopSegmentation, "stop")}
              >
                <span aria-hidden="true">■</span> Stop
              </button>
              <button
                class={styles.startButton}
                type="button"
                disabled={!connected() || running() || pending()}
                onClick={() => void sendCommand(startClassicSegmentation, "classic segmentation")}
              >
                Start <span aria-hidden="true">▶</span>
              </button>
            </div>
          </section>
        </aside>
      </div>
    </PageLayout>
  )
}
