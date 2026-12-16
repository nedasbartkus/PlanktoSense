import PageLayout from "../../components/PageLayout.jsx"
import PlanktocamViewer from "./PlanktocamViewer.jsx"

export default function PreviewPage() {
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
            <a class={styles.nextStep} href="/segmentation">
              <span>2</span> Segmentation
            </a>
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
