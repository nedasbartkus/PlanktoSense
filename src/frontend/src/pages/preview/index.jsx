import "../../index.css"
import MechatronicsControls from "../../components/MechatronicsControls.jsx"
import PageLayout from "../../components/PageLayout.jsx"
import CameraLive from "./CameraLive.jsx"
import styles from "./styles.module.css"

export default function Preview() {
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
            <CameraLive />
          </section>
        </div>

        <aside class={styles.controls} aria-label="Preview controls">
          <MechatronicsControls />

          <div class={styles.controlFooter}>
            <span>Modify your camera settings:</span>
            <a href="/calibration">Calibration</a>
          </div>
        </aside>
      </div>
    </PageLayout>
  )
}
