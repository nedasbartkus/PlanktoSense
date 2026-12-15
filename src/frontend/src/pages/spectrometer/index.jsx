import { createSignal, For } from "solid-js"
import PageLayout from "../../components/PageLayout.jsx"

const spectrum = [24, 31, 39, 50, 64, 75, 88, 82, 71, 61, 55, 60, 68, 78]

export default function Spectrometer() {
  const [ledEnabled, setLedEnabled] = createSignal(true)
  const [capture, setCapture] = createSignal("No capture taken")

  return (
    <PageLayout title="Spectrometer">
      <section class="panel">
        <div class="panel-heading">
          <div>
            <h2>Live spectrum</h2>
            <p class="muted">Illustrative intensity by wavelength (nm)</p>
          </div>
          <span class="status-pill">Device ready · Demo</span>
        </div>
        <div
          class="spectrum"
          role="img"
          aria-label="Example spectrum, intensity values plotted across wavelength"
        >
          <For each={spectrum}>
            {(height, index) => (
              <span
                class="spectrum-bar"
                style={{ height: `${height}%` }}
                title={`${400 + index() * 25} nm`}
              />
            )}
          </For>
        </div>
        <div class="status-row muted">
          <span>400 nm</span>
          <span>Wavelength</span>
          <span>725 nm</span>
        </div>
      </section>

      <div class="panel-grid" style={{ "margin-top": "1rem" }}>
        <section class="panel">
          <h2>Capture references</h2>
          <p>Capture dark and reference frames before a measurement.</p>
          <div class="control-row">
            <button class="secondary" onClick={() => setCapture("Dark capture saved · Demo")}>
              Capture dark
            </button>
            <button onClick={() => setCapture("Reference capture saved · Demo")}>
              Capture reference
            </button>
          </div>
          <p class="muted" role="status">{capture()}</p>
        </section>

        <section class="panel">
          <h2>Illumination & estimate</h2>
          <label>
            <input
              type="checkbox"
              role="switch"
              checked={ledEnabled()}
              onChange={(event) => setLedEnabled(event.currentTarget.checked)}
            />
            Spectrometer LED {ledEnabled() ? "on" : "off"} · demo control
          </label>
          <hr />
          <div class="status-row">
            <span>Chlorophyll a estimate</span>
            <strong>1.82 µg/L</strong>
          </div>
          <div class="status-row">
            <span>Chlorophyll b estimate</span>
            <strong>0.46 µg/L</strong>
          </div>
          <small class="muted">Estimates are placeholders, not instrument results.</small>
        </section>
      </div>
    </PageLayout>
  )
}
