import { createSignal, For, onCleanup } from "solid-js"
import { client, startBubbler, startLight, watch } from "../../services/device.js"
import "../../index.css"
import PageLayout from "../../components/PageLayout.jsx"
import samplePreview from "./preview-sample.jpg"
import Stream from "./Stream.jsx"
import styles from "./styles.module.css"

const flowPresets = [20, 50, 100, 200]
const volumePresets = [
  ["∞", 0],
  ["50", 50],
  ["100", 100],
  ["200", 200],
]
const focusPresets = [25, 50, 100, 5000]

function InfoButton(props) {
  return (
    <button
      class={styles.infoButton}
      type="button"
      title={props.label}
      aria-label={props.label}
    >
      i
    </button>
  )
}

function RangeControl(props) {
  return (
    <div class={styles.rangeRow}>
      <label for={props.id}>{props.label}</label>
      <input
        id={props.id}
        type="range"
        min={props.min}
        max={props.max}
        step={props.step ?? 1}
        value={props.value}
        onInput={(event) =>
          props.onChange(Number(event.currentTarget.value))
        }
      />
      <output class={styles.valueBox} for={props.id}>
        {props.display}
        <small>{props.unit}</small>
      </output>
      <InfoButton label={props.info} />
    </div>
  )
}

export default function Preview() {
  const [bubbler_value, setBubblerValue] = createSignal(0)
  const [light_value, setLightValue] = createSignal(0)
  const [flowRate, setFlowRate] = createSignal(30)
  const [volume, setVolume] = createSignal(12)
  const [focusDistance, setFocusDistance] = createSignal(30)
  const [focusPosition, setFocusPosition] = createSignal(50)
  const [focusAssist, setFocusAssist] = createSignal(false)
  const [segmentationOverlay, setSegmentationOverlay] = createSignal(false)
  const [spectrometerLed, setSpectrometerLed] = createSignal(false)
  const [pumpDirection, setPumpDirection] = createSignal("Stop")
  const [focusDirection, setFocusDirection] = createSignal("Stop")
  const [deviceConnected, setDeviceConnected] = createSignal(client.connected)
  const [deviceStatus, setDeviceStatus] = createSignal(
    "Device offline · demo controls active",
  )

  let watchingStatus = false

  async function watchStatus(topic, updateValue) {
    try {
      const messages = await watch(topic)
      for await (const message of messages) {
        if (message.value !== undefined) updateValue(message.value)
      }
    } catch (error) {
      console.error(`Could not read preview status for ${topic}`, error)
      setDeviceStatus("Device status unavailable · demo controls active")
    }
  }

  function onConnect() {
    setDeviceConnected(true)
    setDeviceStatus("Device connected")
    if (!watchingStatus) {
      watchingStatus = true
      void watchStatus("status/bubbler", (value) => {
        const numericValue = Number(value)
        setBubblerValue(numericValue)
        setFlowRate(Math.round(numericValue * 200))
      })
      void watchStatus("status/light", setLightValue)
    }
  }

  function onDisconnect() {
    setDeviceConnected(false)
    setDeviceStatus("Device offline · demo controls active")
  }

  client.on("connect", onConnect)
  client.on("offline", onDisconnect)
  client.on("close", onDisconnect)
  if (client.connected) onConnect()

  onCleanup(() => {
    client.removeListener("connect", onConnect)
    client.removeListener("offline", onDisconnect)
    client.removeListener("close", onDisconnect)
  })

  function runDeviceCommand(command) {
    command.catch((error) => {
      console.error("Preview command failed", error)
      setDeviceStatus("Command failed · check device connection")
    })
  }

  function changeFlowRate(value) {
    setFlowRate(value)
    const normalizedValue = value / 200
    setBubblerValue(normalizedValue)
    setPumpDirection(value === 0 ? "Stop" : "Forward")
    if (deviceConnected()) {
      runDeviceCommand(startBubbler({ value: normalizedValue }))
    }
  }

  function changeVolume(value) {
    setVolume(value)
  }

  function changeFocusDistance(value) {
    setFocusDistance(value)
    setFocusPosition(Math.min(100, Math.max(0, value / 50)))
    setFocusAssist(true)
  }

  function moveFocus(direction) {
    setFocusDirection(direction)
    if (direction === "Left") {
      changeFocusDistance(Math.max(0, focusDistance() - 25))
    } else if (direction === "Right") {
      changeFocusDistance(Math.min(5000, focusDistance() + 25))
    }
  }

  function changeLight(value) {
    setLightValue(value)
    if (deviceConnected()) {
      runDeviceCommand(startLight({ value }))
    }
  }

  function changePumpDirection(direction) {
    setPumpDirection(direction)
    if (direction === "Stop") {
      changeFlowRate(0)
    } else if (deviceConnected()) {
      runDeviceCommand(startBubbler({ value: bubbler_value() }))
    }
  }

  return (
    <PageLayout title="Preview">
      <div class={styles.previewPage}>
        <div class={styles.leftColumn}>
          <nav class={styles.steps} aria-label="Acquisition steps">
            <button
              class={styles.activeStep}
              type="button"
              aria-current="step"
            >
              <span>1</span> Preview
            </button>
            <span class={styles.stepLine} />
            <button type="button" disabled>
              <span>2</span> Metadata
            </button>
            <span class={styles.stepLine} />
            <button type="button" disabled>
              <span>3</span> Acquisition
            </button>
          </nav>

          <section class={styles.imageWorkspace} aria-label="Camera preview">
            <div class={styles.primaryView}>
              <Stream
                segmentationOverlay={segmentationOverlay()}
                focusAssist={focusAssist()}
                focusPosition={focusPosition()}
                spectrometerLed={spectrometerLed()}
              />
              <div
                class={styles.roiSelection}
                aria-label="Selected image area"
              />
              <p class={styles.deviceStatus} role="status">
                {deviceStatus()}
              </p>
            </div>
            <figure class={styles.detailView}>
              <img
                src={samplePreview}
                alt="Magnified plankton sample preview"
              />
            </figure>
          </section>
        </div>

      <aside class={styles.controls} aria-label="Preview controls">
        <section class={`${styles.controlCard} ${styles.pumpCard}`}>
          <h2>Pump</h2>
          <RangeControl
            id="flow-rate"
            label="Flowrate"
            min="0"
            max="200"
            value={flowRate()}
            onChange={changeFlowRate}
            display={flowRate()}
            unit="ml/min"
            info="Adjust the sample flow rate"
          />
          <div class={styles.presetGroup} aria-label="Flow rate presets">
            <For each={flowPresets}>
              {(rate) => (
                <button
                  type="button"
                  classList={{ [styles.selected]: flowRate() === rate }}
                  aria-pressed={flowRate() === rate}
                  onClick={() => changeFlowRate(rate)}
                >
                  {rate}
                </button>
              )}
            </For>
          </div>
          <RangeControl
            id="sample-volume"
            label="Volume"
            min="0"
            max="200"
            value={volume()}
            onChange={changeVolume}
            display={volume() === 0 ? "∞" : volume()}
            unit="ml"
            info="Set the sample volume"
          />
          <div class={styles.presetGroup} aria-label="Volume presets">
            <For each={volumePresets}>
              {([label, value]) => (
                <button
                  type="button"
                  classList={{ [styles.selected]: volume() === value }}
                  aria-pressed={volume() === value}
                  onClick={() => changeVolume(value)}
                >
                  {label}
                </button>
              )}
            </For>
          </div>
          <div class={styles.directionGroup} aria-label="Pump direction">
            <button
              type="button"
              aria-pressed={pumpDirection() === "Backward"}
              onClick={() => changePumpDirection("Backward")}
            >
              <span aria-hidden="true">↶</span> Backward
            </button>
            <button
              type="button"
              class={styles.selected}
              aria-pressed={pumpDirection() === "Stop"}
              onClick={() => changePumpDirection("Stop")}
            >
              <span aria-hidden="true">■</span> Stop
            </button>
            <button
              type="button"
              aria-pressed={pumpDirection() === "Forward"}
              onClick={() => changePumpDirection("Forward")}
            >
              Forward <span aria-hidden="true">↻</span>
            </button>
          </div>
        </section>

        <section class={`${styles.controlCard} ${styles.focusCard}`}>
          <h2>Focus</h2>
          <RangeControl
            id="focus-distance"
            label="Distance"
            min="0"
            max="5000"
            value={focusDistance()}
            onChange={changeFocusDistance}
            display={focusDistance()}
            unit="µm"
            info="Set the focus distance"
          />
          <div class={styles.presetGroup} aria-label="Focus presets">
            <For each={focusPresets}>
              {(distance) => (
                <button
                  type="button"
                  classList={{ [styles.selected]: focusDistance() === distance }}
                  aria-pressed={focusDistance() === distance}
                  onClick={() => changeFocusDistance(distance)}
                >
                  {distance}
                </button>
              )}
            </For>
          </div>
          <div class={styles.directionGroup} aria-label="Focus direction">
            <button
              type="button"
              aria-pressed={focusDirection() === "Left"}
              onClick={() => moveFocus("Left")}
            >
              <span aria-hidden="true">⊖</span> Left
            </button>
            <button
              type="button"
              class={styles.selected}
              aria-pressed={focusDirection() === "Stop"}
              onClick={() => moveFocus("Stop")}
            >
              <span aria-hidden="true">■</span> Stop
            </button>
            <button
              type="button"
              aria-pressed={focusDirection() === "Right"}
              onClick={() => moveFocus("Right")}
            >
              Right <span aria-hidden="true">⊕</span>
            </button>
          </div>
        </section>

        <section class={`${styles.controlCard} ${styles.lightCard}`}>
          <h2>Light</h2>
          <div class={styles.lightToggle} aria-label="Light control">
            <button
              type="button"
              classList={{ [styles.selected]: !light_value() }}
              aria-pressed={!light_value()}
              onClick={() => changeLight(0)}
            >
              <span aria-hidden="true">⊖</span> OFF
            </button>
            <button
              type="button"
              classList={{ [styles.selected]: Boolean(light_value()) }}
              aria-pressed={Boolean(light_value())}
              onClick={() => changeLight(1)}
            >
              ON <span aria-hidden="true">⊕</span>
            </button>
          </div>
        </section>

        <div class={styles.controlFooter}>
          <span>Modify your camera settings:</span>
          <a href="/calibration">Calibration</a>
        </div>

        <details class={styles.advancedControls}>
          <summary>Demo overlays</summary>
          <label>
            <input
              type="checkbox"
              checked={segmentationOverlay()}
              onChange={(event) =>
                setSegmentationOverlay(event.currentTarget.checked)
              }
            />
            Segmentation overlay
          </label>
          <label>
            <input
              type="checkbox"
              checked={spectrometerLed()}
              onChange={(event) =>
                setSpectrometerLed(event.currentTarget.checked)
              }
            />
            Spectrometer LED
          </label>
          <label>
            <input
              type="checkbox"
              checked={focusAssist()}
              onChange={(event) => setFocusAssist(event.currentTarget.checked)}
            />
            Show focus reticle
          </label>
          <small>Overlay and focus controls are local demo settings.</small>
        </details>
      </aside>
      </div>
    </PageLayout>
  )
}
