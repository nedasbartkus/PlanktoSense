import PageLayout from "../components/PageLayout.jsx"

const rawCsv =
  "timestamp,sensor,value,unit\n2026-11-27T08:30:00Z,temperature,18.4,C\n2026-11-27T08:30:00Z,salinity,34.8,PSU\n"
const processedCsv =
  "run_id,object_id,predicted_class,confidence,size_um\nDEMO-001,1,diatom,0.94,125\nDEMO-001,2,copepod,0.87,410\n"

export default function Data() {
  return (
    <PageLayout title="Data">
      <section class="panel">
        <div class="panel-heading">
          <div>
            <h2>Runs</h2>
            <p class="muted">Example records for the page setup.</p>
          </div>
          <span class="status-pill">Local demo</span>
        </div>
        <div class="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Run</th>
                <th scope="col">Started</th>
                <th scope="col">Duration</th>
                <th scope="col">Status</th>
                <th scope="col">Downloads</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <th scope="row">DEMO-001 · Coastal survey</th>
                <td>27 Nov 2026, 08:30</td>
                <td>00:18:42</td>
                <td>Complete</td>
                <td>
                  <a
                    href={`data:text/csv;charset=utf-8,${encodeURIComponent(rawCsv)}`}
                    download="DEMO-001-raw.csv"
                  >
                    Raw
                  </a>
                  {" · "}
                  <a
                    href={`data:text/csv;charset=utf-8,${encodeURIComponent(processedCsv)}`}
                    download="DEMO-001-processed.csv"
                  >
                    Processed
                  </a>
                </td>
              </tr>
              <tr>
                <th scope="row">DEMO-000 · Bench test</th>
                <td>26 Nov 2026, 14:10</td>
                <td>00:05:16</td>
                <td>Complete</td>
                <td>
                  <span class="muted">Sample files unavailable</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="panel" style={{ "margin-top": "1rem" }}>
        <div class="panel-heading">
          <h2>Storage</h2>
          <strong>4.2 GB / 10 GB</strong>
        </div>
        <progress value="42" max="100" aria-label="Storage used: 42 percent" />
        <p class="muted">42% used · Placeholder capacity and usage.</p>
      </section>
    </PageLayout>
  )
}
