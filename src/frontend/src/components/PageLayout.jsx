import { For } from "solid-js"
import "../index.css"
import styles from "./PageLayout.module.css"

const links = [
  ["/", "Home"],
  ["/dashboard", "Dashboard"],
  ["/preview", "Preview"],
  ["/segmentation", "Segmentation"],
  ["/spectrometer", "Spectrometer"],
  ["/data", "Data"],
  ["/calibration", "Calibration"],
  ["/gallery", "Gallery"],
  ["/network", "Network"],
  ["/update", "Update"],
  ["/bookmarks", "Bookmarks"],
  ["/factory", "Factory"],
  ["/developer-mode", "Developer mode"],
  ["/mechatronics", "Mechatronics"],
]

export default function PageLayout(props) {
  return (
    <>
      <header class={styles.siteHeader}>
        <a class={styles.siteName} href="/">
          PlanktoSense
        </a>
        <nav class={styles.nav} aria-label="Main navigation">
          <ul>
            <For each={links}>
              {([href, label]) => (
                <li>
                  <a href={href}>{label}</a>
                </li>
              )}
            </For>
          </ul>
        </nav>
      </header>
      <main class={styles.page}>
        <header class={styles.pageHeading}>
          <div>
            <p class="eyebrow">PlanktoSense instrument console</p>
            <h1>{props.title}</h1>
          </div>
        </header>
        {props.children}
        <footer class={styles.footer}>
          Some pages require a connected instrument; demo content is labeled
          where applicable.
        </footer>
      </main>
    </>
  )
}
