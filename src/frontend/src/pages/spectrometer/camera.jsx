// Live camera view (a JPEG crop around the band) with a draggable band overlay.
import { createSignal, Show } from "solid-js"
import styles from "./styles.module.css"

/**
 * props:
 *   frame   values of data/spectrometer/frame, or null
 *   onRows  async ([start, end)) => void, called when a drag ends
 *   disabled boolean
 */
export default function CameraView(props) {
  let box
  const [draft, setDraft] = createSignal(null)
  let drag = null

  // Frame rows covered by the image (the crop starts at row0).
  const span = () => (props.frame ? props.frame.height * props.frame.scale : 1)
  const rows = () => draft() ?? props.frame?.rows ?? [0, 1]
  const pct = (row) => ((row - props.frame.row0) / span()) * 100

  function start(event, mode) {
    if (props.disabled || !props.frame) return
    event.preventDefault()
    event.stopPropagation()
    box.setPointerCapture(event.pointerId)
    drag = { mode, y: event.clientY, rows: rows(), height: box.clientHeight }
  }

  function move(event) {
    if (!drag) return
    const delta = Math.round(((event.clientY - drag.y) / drag.height) * span())
    const limit = props.frame.frame_height
    let [a, b] = drag.rows
    if (drag.mode === "move") {
      const shift = Math.max(-a, Math.min(limit - b, delta))
      a += shift
      b += shift
    } else if (drag.mode === "top") {
      a = Math.max(0, Math.min(b - 1, a + delta))
    } else {
      b = Math.min(limit, Math.max(a + 1, b + delta))
    }
    setDraft([a, b])
  }

  async function end() {
    if (!drag) return
    const before = drag.rows
    drag = null
    const after = draft()
    if (!after || (after[0] === before[0] && after[1] === before[1])) {
      setDraft(null)
      return
    }
    try {
      await props.onRows(after)
    } finally {
      setDraft(null)
    }
  }

  return (
    <div
      ref={box}
      class={styles.camera}
      onPointerMove={move}
      onPointerUp={end}
      onPointerCancel={end}
    >
      <Show
        when={props.frame}
        fallback={
          <div class={styles.cameraEmpty}>
            No camera image yet.
            <br />
            The live view starts while this tab is open.
          </div>
        }
      >
        {(frame) => (
          <>
            <img
              src={`data:image/jpeg;base64,${frame().jpeg}`}
              alt="Camera crop around the spectrum band"
              draggable={false}
            />
            <div
              class={styles.band}
              style={{
                top: `${pct(rows()[0])}%`,
                height: `${pct(rows()[1]) - pct(rows()[0])}%`,
              }}
              title={`rows ${rows()[0]}–${rows()[1]} (drag to move, edges to resize)`}
              onPointerDown={(event) => start(event, "move")}
            >
              <div
                class={`${styles.bandHandle} ${styles.bandHandleTop}`}
                onPointerDown={(event) => start(event, "top")}
              />
              <div
                class={`${styles.bandHandle} ${styles.bandHandleBottom}`}
                onPointerDown={(event) => start(event, "bottom")}
              />
            </div>
            <div
              class={styles.extentLine}
              style={{ left: `${(frame().extent[0] / frame().frame_width) * 100}%` }}
            />
            <div
              class={styles.extentLine}
              style={{ left: `${(frame().extent[1] / frame().frame_width) * 100}%` }}
            />
          </>
        )}
      </Show>
    </div>
  )
}
