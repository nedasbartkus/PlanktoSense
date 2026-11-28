import { request, watch } from "../../../../lib/mqtt"
import "../../index.css"
import PageLayout from "../../components/PageLayout.jsx"

// import styles from "./styles.module.css"

import { createResource, createSignal, For } from "solid-js"

export default function Network() {
  const [wifis] = createWatch("config/wifis")
  const [scanning, { refetch: scan }] = createResource(() =>
    request("config/wifis/scan"),
  )

  return (
    <PageLayout title="Network">
      <section class="panel">
        <div class="panel-heading">
          <h2>Available Wi-Fi networks</h2>
          <button aria-busy={scanning.loading} onClick={scan}>
            Rescan
          </button>
        </div>
        <ul>
          <For each={wifis()} fallback={<li>Loading networks…</li>}>
            {(wifi) => (
              <li>
                <button onClick={() => request("config/wifis/connect", wifi)}>
                  {wifi.ssid}
                </button>
              </li>
            )}
          </For>
        </ul>
      </section>
    </PageLayout>
  )
}

function createWatch(topic) {
  const [data, setData] = createSignal([])

  watch(topic).then(async (iter) => {
    for await (const data of iter) {
      setData(data)
    }
  })

  return [data]
}
