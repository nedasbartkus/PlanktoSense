import { For, Show } from "solid-js"
import "../index.css"
import styles from "./home.module.css"

const navigation = [
  ["/", "Home"],
  ["/dashboard", "Dashboard"],
  ["/preview", "Preview"],
  ["/spectrometer", "Spectrometer"],
  ["/data", "Data"],
  ["/calibration", "Calibration"],
  ["/gallery", "Gallery"],
  ["/network", "Network"],
  ["/update", "Update"],
  ["/bookmarks", "Bookmarks"],
  ["/factory", "Factory"],
  ["/developer-mode", "Developer mode"],
]

const deviceInfo = [
  {
    title: "Model of your machine",
    value: "PlanktoSense v2.6",
    symbol: "PS",
    columns: 3,
  },
  { title: "Serial number", value: "U178", symbol: "SN", columns: 3 },
  {
    title: "Name of your machine",
    value: "complete-wind-49753",
    symbol: "ID",
    columns: 3,
  },
  {
    title: "Software version",
    value: "PlanktoSense OS v2024.1.0",
    symbol: "OS",
    columns: 3,
  },
  {
    title: "Storage",
    value: "122 Gb / 128 Gb",
    symbol: "SD",
    columns: 4,
    progress: 95,
  },
  {
    title: "Number of images acquired",
    value: "12 580",
    symbol: "IM",
    columns: 4,
  },
  {
    title: "Number of objects segmented",
    value: "329 000",
    symbol: "OB",
    columns: 4,
  },
]

const getTimestamp = () => {
  const now = new Date()
  const date = new Intl.DateTimeFormat("en-US", {
    month: "long",
    day: "numeric",
    year: "numeric",
    timeZone: "UTC",
  }).format(now)
  const time = new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
    timeZone: "UTC",
  }).format(now)

  return { dateTime: now.toISOString(), label: `${date} - ${time} (UTC)` }
}

function Logo(props) {
  return (
    <svg
      class={props.class}
      viewBox="0 0 84 84"
      role="img"
      aria-label="PlanktoSense"
    >
      <circle cx="42" cy="42" r="42" fill="#79527f" />
      <path
        d="M14 48c12-2 14-18 25-18 6 0 8 7 15 7h17M14 48c12 2 14 18 25 18 6 0 8-7 15-7h17"
        fill="none"
        stroke="#fff"
        stroke-linecap="round"
        stroke-width="4"
      />
      <circle cx="28" cy="48" r="3" fill="#fff" />
    </svg>
  )
}

function ActionIcon(props) {
  if (props.name === "preview") {
    return (
      <svg viewBox="0 0 64 64" aria-hidden="true">
        <path d="M4 32s10-18 28-18 28 18 28 18S50 50 32 50 4 32 4 32Z" />
        <circle cx="32" cy="32" r="9" class={styles.iconCutout} />
      </svg>
    )
  }
  if (props.name === "data") {
    return (
      <svg viewBox="0 0 64 64" aria-hidden="true">
        <rect x="7" y="9" width="40" height="46" rx="4" />
        <path class={styles.iconCutout} d="M13 47h28L31 31l-7 9-4-5-7 12Z" />
        <rect x="51" y="12" width="8" height="8" rx="1" />
        <rect x="51" y="28" width="8" height="8" rx="1" />
        <rect x="51" y="44" width="8" height="8" rx="1" />
      </svg>
    )
  }
  return (
    <svg viewBox="0 0 64 64" aria-hidden="true">
      <circle cx="32" cy="32" r="25" class={styles.iconOutline} />
      <circle cx="32" cy="32" r="16" class={styles.iconOutline} />
      <circle cx="32" cy="32" r="7" />
    </svg>
  )
}

function ResourceIcon(props) {
  if (props.name === "monitor") {
    return (
      <svg viewBox="0 0 40 40" aria-hidden="true">
        <path d="M3 21h7l4-10 7 19 5-13 4 7h7" />
        <path d="M30 7c-3-3-8 1-5 5l5 5 5-5c3-4-2-8-5-5Z" />
      </svg>
    )
  }
  return (
    <svg viewBox="0 0 40 40" aria-hidden="true">
      <path d="M4 15a24 24 0 0 1 32 0M10 22a15 15 0 0 1 20 0m-14 7a6 6 0 0 1 8 0" />
      <circle cx="20" cy="34" r="2" />
    </svg>
  )
}

export default function Home() {
  const timestamp = getTimestamp()

  return (
    <main class={styles.home}>
      <header class={styles.topBar}>
        <a class={styles.brand} href="/">
          <Logo class={styles.brandLogo} />
          <span>PlanktoSense</span>
        </a>
        <time class={styles.timestamp} dateTime={timestamp.dateTime}>
          {timestamp.label}
        </time>
        <details class={styles.account}>
          <summary aria-label="Open page navigation">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="12" cy="8" r="4" />
              <path d="M4 21a8 8 0 0 1 16 0" />
            </svg>
          </summary>
          <nav class={styles.navigation} aria-label="Page navigation">
            <For each={navigation}>
              {([href, label]) => <a href={href}>{label}</a>}
            </For>
          </nav>
        </details>
      </header>

      <section class={styles.welcome} aria-labelledby="welcome-title">
        <Logo class={styles.welcomeLogo} />
        <h1 id="welcome-title">Welcome to PlanktoSense</h1>
      </section>

      <div class={styles.content}>
        <nav class={styles.primaryActions} aria-label="Main tasks">
          <a class={styles.actionCard} href="/preview">
            <span class={styles.actionIcon}>
              <ActionIcon name="preview" />
            </span>
            <h2>Launch the preview</h2>
            <p>Check if you can see anything.</p>
          </a>
          <a class={styles.actionCard} href="/gallery">
            <span class={styles.actionIcon}>
              <ActionIcon name="data" />
            </span>
            <h2>Explore your data</h2>
            <p>Check out the collected images and objects.</p>
          </a>
          <a class={styles.actionCard} href="/calibration">
            <span class={styles.actionIcon}>
              <ActionIcon name="calibration" />
            </span>
            <h2>Calibration</h2>
            <p>
              Verify and adjust your settings to ensure accurate and consistent
              measurements.
            </p>
          </a>
        </nav>

        <section class={styles.resources} aria-label="More resources">
          <a class={styles.resourceCard} href="/network">
            <span class={styles.resourceIcon}>
              <ResourceIcon name="network" />
            </span>
            <span class={styles.resourceText}>
              <strong>Connect to the instrument</strong>
              <small>Configure Wi-Fi and network access.</small>
            </span>
            <span class={styles.externalMark} aria-hidden="true">
              ↗
            </span>
          </a>
          <a class={styles.resourceCard} href="/dashboard">
            <span class={styles.resourceIcon}>
              <ResourceIcon name="monitor" />
            </span>
            <span class={styles.resourceText}>
              <strong>Monitoring</strong>
              <small>Keep track of system performance.</small>
            </span>
          </a>
        </section>

        <section class={styles.deviceGrid} aria-label="Device information">
          <For each={deviceInfo}>
            {(item) => (
              <article
                class={styles.deviceCard}
                style={{ "grid-column": `span ${item.columns}` }}
              >
                <span class={styles.infoIcon} aria-hidden="true">
                  {item.symbol}
                </span>
                <div class={styles.deviceText}>
                  <h2>{item.title}</h2>
                  <p>{item.value}</p>
                  <Show when={item.progress}>
                    <div
                      class={styles.progress}
                      role="progressbar"
                      aria-label="Storage used"
                      aria-valuemin="0"
                      aria-valuemax="100"
                      aria-valuenow={item.progress}
                    >
                      <span style={{ width: `${item.progress}%` }} />
                    </div>
                  </Show>
                </div>
              </article>
            )}
          </For>
        </section>
      </div>

    </main>
  )
}
