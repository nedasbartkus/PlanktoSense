import { For } from "solid-js"
import PageLayout from "../../components/PageLayout.jsx"

const sensors = [
  ["PH-1042", "pH probe", "Analog board", "12 Oct 2026", "Overdue"],
  ["CTD-0081", "Salinity / temperature", "CTD board", "18 Nov 2026", "Current"],
  ["DO-0217", "Dissolved oxygen", "I2C board", "02 Nov 2026", "Due soon"],
  ["SPEC-0003", "Spectrometer", "Optical board", "15 Sep 2026", "Overdue"],
]

export default function Calibration() {
  return (
    <PageLayout title="Calibration & sensors">
      <section class="panel">
        <div class="panel-heading">
          <div>
            <h2>Calibration status</h2>
            <p class="muted">Calibration dates are placeholders for setup.</p>
          </div>
          <span class="status-pill">4 sensors registered</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Probe ID</th>
                <th scope="col">Type</th>
                <th scope="col">Board</th>
                <th scope="col">Last calibrated</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              <For each={sensors}>
                {([id, type, board, date, state]) => (
                  <tr>
                    <th scope="row">{id}</th>
                    <td>{type}</td>
                    <td>{board}</td>
                    <td>{date}</td>
                    <td>
                      <span class="status-pill">{state}</span>
                    </td>
                  </tr>
                )}
              </For>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel" style={{ "margin-top": "1rem" }}>
        <h2>Calibration workflow</h2>
        <p>
          Guided calibration will be integrated later. For now, this page shows
          sensor identity and the last-calibrated / overdue status only.
        </p>
        <button disabled title="Hardware integration is not configured">
          Start calibration · Not connected
        </button>
      </section>
    </PageLayout>
  )
}
