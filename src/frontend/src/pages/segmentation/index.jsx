import { For, createEffect, createSignal, onCleanup } from "solid-js"
import {
  client,
  listSegmenterImages,
  startSegmentation,
  stopSegmentation,
} from "../../services/device.js"
import PageLayout from "../../components/PageLayout.jsx"
import styles from "./styles.module.css"


const acquisitionRows = [
  ["A01", "0h", "Finished"],
  ["A02", "5h", "In progress"],
  ["A03", "4h", "To do"],
]

const terminalStatuses = new Set(["Ready", "Done", "Interrupted", "Busy", "Dead"])
const refreshStatuses = new Set(["Done", "Interrupted"])

export default function Segmentation() {
  const [connected, setConnected] = createSignal(client.connected)
  const [running, setRunning] = createSignal(false)
  const [pending, setPending] = createSignal(false)
  const [status, setStatus] = createSignal("Waiting for segmenter")
  const [notice, setNotice] = createSignal("")
  const [error, setError] = createSignal("")
  const [images, setImages] = createSignal([])
  const [imagesError, setImagesError] = createSignal("")
  const [selected, setSelected] = createSignal(new Set())
  const [useClassic, setUseClassic] = createSignal(true)
  const [useML, setUseML] = createSignal(false)
  const [classifyObjects, setClassifyObjects] = createSignal(false)
  let statusRevision = 0
  let imagesSubscribed = false
  let selectAllInput

  const allSelected = () => images().length > 0 && selected().size === images().length
  const someSelected = () => selected().size > 0 && !allSelected()
  const segmentationType = () => {
    if (useClassic() && useML()) return "both"
    if (useML()) return "ML-segmentation"
    if (useClassic()) return "classic"
    return null
  }

  createEffect(() => {
    if (selectAllInput) selectAllInput.indeterminate = someSelected()
  })

  const imagesSubscription = client
    .subscribeAsync("status/segmenter/images")
    .then(() => {
      imagesSubscribed = true
    })

  async function refreshImages() {
    try {
      await imagesSubscription
      await listSegmenterImages()
    } catch (listError) {
      console.error("Could not request the image list", listError)
      setImagesError("Could not request the image list. Check the device connection.")
    }
  }

  function onConnect() {
    setConnected(true)
    // The first request is sent once the initial subscription is ready
    if (imagesSubscribed) void refreshImages()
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
    if (refreshStatuses.has(nextStatus)) void refreshImages()
  }

  function onImages(message) {
    if (!message || typeof message !== "object") return
    setImagesError(typeof message.error === "string" ? message.error : "")
    if (!Array.isArray(message.images)) return

    setImages(message.images)
    const existingIds = new Set(message.images.map((image) => image.image_id))
    setSelected((current) => {
      const next = new Set()
      for (const id of current) if (existingIds.has(id)) next.add(id)
      return next
    })
  }

  function toggleImage(imageId) {
    setSelected((current) => {
      const next = new Set(current)
      if (next.has(imageId)) next.delete(imageId)
      else next.add(imageId)
      return next
    })
  }

  function toggleAll() {
    setSelected(
      allSelected() ? new Set() : new Set(images().map((image) => image.image_id)),
    )
  }

  client.on("connect", onConnect)
  client.on("offline", onDisconnect)
  client.on("close", onDisconnect)
  client.on("message:status/segmenter", onStatus)
  client.on("message:status/segmenter/images", onImages)

  client.subscribeAsync("status/segmenter").catch((subscribeError) => {
    console.error("Could not subscribe to segmentation status", subscribeError)
    setError("Could not read segmentation status. Check the device connection.")
  })

  imagesSubscription
    .then(() => refreshImages())
    .catch((subscribeError) => {
      console.error("Could not subscribe to the image list", subscribeError)
      setImagesError("Could not read the image list. Check the device connection.")
    })

  onCleanup(() => {
    client.removeListener("connect", onConnect)
    client.removeListener("offline", onDisconnect)
    client.removeListener("close", onDisconnect)
    client.removeListener("message:status/segmenter", onStatus)
    client.removeListener("message:status/segmenter/images", onImages)
    client.unsubscribeAsync("status/segmenter").catch((unsubscribeError) => {
      console.error("Could not unsubscribe from segmentation status", unsubscribeError)
    })
    client.unsubscribeAsync("status/segmenter/images").catch((unsubscribeError) => {
      console.error("Could not unsubscribe from the image list", unsubscribeError)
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
            <div class={styles.panelHeader}>
              <h2 id="images-heading">Images</h2>
              <button
                class={styles.refreshButton}
                type="button"
                disabled={!connected()}
                onClick={() => void refreshImages()}
              >
                Refresh
              </button>
            </div>
            {imagesError() && (
              <p class={styles.imagesError} role="alert">{imagesError()}</p>
            )}
            <p class={styles.selectionSummary}>
              {selected().size} of {images().length} selected
            </p>
            <div class={`${styles.tableWrap} ${styles.imagesWrap}`}>
              <table>
                <thead>
                  <tr>
                    <th scope="col" class={styles.checkboxCell}>
                      <input
                        ref={selectAllInput}
                        type="checkbox"
                        aria-label="Select all images"
                        checked={allSelected()}
                        disabled={images().length === 0}
                        onChange={toggleAll}
                      />
                    </th>
                    <th scope="col">Image ID</th>
                    <th scope="col">Sample ID</th>
                    <th scope="col">Timestamp</th>
                    <th scope="col">File type</th>
                    <th scope="col">Path</th>
                  </tr>
                </thead>
                <tbody>
                  <For
                    each={images()}
                    fallback={
                      <tr class={styles.emptyRow}>
                        <td colspan="6">No images in the database</td>
                      </tr>
                    }
                  >
                    {(image) => (
                      <tr classList={{ [styles.selectedRow]: selected().has(image.image_id) }}>
                        <td class={styles.checkboxCell}>
                          <input
                            type="checkbox"
                            aria-label={`Select image ${image.image_id}`}
                            checked={selected().has(image.image_id)}
                            onChange={() => toggleImage(image.image_id)}
                          />
                        </td>
                        <td>{image.image_id}</td>
                        <td>{image.sample_id}</td>
                        <td>{image.timestamp}</td>
                        <td>{image.file_type}</td>
                        <td>{image.path_on_disk}</td>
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

          <section class={styles.panel} aria-labelledby="techniques-heading">
            <h2 id="techniques-heading">Segmentation techniques</h2>
            <div class={styles.techniques}>
              <label>
                <input
                  type="checkbox"
                  checked={useClassic()}
                  disabled={running()}
                  onChange={(event) => setUseClassic(event.currentTarget.checked)}
                />
                Classic
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={useML()}
                  disabled={running()}
                  onChange={(event) => setUseML(event.currentTarget.checked)}
                />
                Machine learning
              </label>
            </div>
          </section>

          <section class={styles.runner} aria-label="Segmentation">
            <p class={styles.connection}>
              {connected() ? "Device connected" : "Device offline"}
            </p>
            <p class={styles.status} role="status" aria-live="polite">
              {notice() || status()}
            </p>
            {error() && <p class={styles.error} role="alert">{error()}</p>}
            <label class={styles.classify}>
              <input
                type="checkbox"
                checked={classifyObjects()}
                disabled={running()}
                onChange={(event) => setClassifyObjects(event.currentTarget.checked)}
              />
              Classify with machine learning
            </label>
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
                disabled={!connected() || running() || pending() || selected().size === 0 || !segmentationType()}
                onClick={() =>
                  void sendCommand(
                    () =>
                                          startSegmentation(
                                            [...selected()],
                                            segmentationType(),
                                            classifyObjects(),
                                          ),
                    "segmentation",
                  )
                }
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
