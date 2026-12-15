import "../index.css"

import { makeUrl, makeLocalUrl } from "../helpers.js"
import PageLayout from "../components/PageLayout.jsx"

export default function Bookmarks() {
  return (
    <PageLayout title="Bookmarks">
      <div class="panel-grid">
        <section class="panel">
          <h2>Users</h2>
          <ul>
            <li>
              <a href={makeLocalUrl("/")} target="_blank">
                Home / status
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/dashboard")} target="_blank">
                Dashboard and run controls
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/spectrometer")} target="_blank">
                Spectrometer
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/data")} target="_blank">
                Run data
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/calibration")} target="_blank">
                Calibration and sensors
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/gallery")} target="_blank">
                Gallery
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/update")} target="_blank">
                Update software
              </a>
            </li>
          </ul>
        </section>

        <section class="panel">
          <h2>Developers</h2>
          <ul>
            <li>
              <a
                href="https://www.figma.com/design/KXH3qkalr7eeFbyGsutZKt/PlanktoScope-Dashboard-v2"
                target="_blank"
              >
                Figma
              </a>
            </li>
            <li>
              <a href={makeUrl("/admin/cockpit/system/logs")} target="_blank">
                Logs
              </a>
            </li>
            <li>
              <a href={makeUrl("/admin/cockpit/system/terminal")} target="_blank">
                Terminal
              </a>
            </li>
            <li>
              <a href={makeUrl("/admin/cockpit/metrics")} target="_blank">
                Metrics
              </a>
            </li>
            <li>
              <a href={makeUrl("/admin/cockpit/")} target="_blank">
                Cockpit
              </a>
            </li>
            <li>
              <a href={makeUrl("/admin/cockpit/files/")} target="_blank">
                File Browser
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/factory")} target="_blank">
                Factory
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/setup")} target="_blank">
                Setup
              </a>
            </li>
          </ul>
        </section>

        <section class="panel">
          <h2>Experiments</h2>
          <ul>
            <li>
              <a href={makeLocalUrl("/network")} target="_blank">
                Network
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/preview")} target="_blank">
                Preview
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/gallery")} target="_blank">
                Ecotaxa Project Gallery
              </a>
            </li>
            <li>
              <a href={makeLocalUrl("/developer-mode")} target="_blank">
                Developer Mode
              </a>
            </li>
          </ul>
        </section>
      </div>
    </PageLayout>
  )
}
