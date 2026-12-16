import "../../index.css"
import MechatronicsControls from "../../components/MechatronicsControls.jsx"
import PageLayout from "../../components/PageLayout.jsx"
import CameraLive from "./CameraLive.jsx"
import styles from "./styles.module.css"

export default function Preview() {
  return (
    <PageLayout title="Preview">
      <div class={styles.previewPage}>
        <nav class={styles.steps} aria-label="Acquisition steps">
          <span class={styles.activeStep} aria-current="step">
            <span class={styles.stepNumber}>1</span>
            <span>
              <strong>Preview</strong>
              <small>Focus, expose and frame the sample</small>
            </span>
          </span>
          <span class={styles.stepLine} aria-hidden="true" />
          <a class={styles.nextStep} href="/segmentation">
            <span class={styles.stepNumber}>2</span>
            <span>
              <strong>Segmentation</strong>
              <small>Detect and classify particles</small>
            </span>
          </a>
        </nav>

        <div class={styles.mainColumn}>
          <CameraLive />
        </div>

        <aside class={styles.controls} aria-label="Preview controls">
          <MechatronicsControls />

          <a class={styles.calibrationLink} href="/calibration">
            <span>
              <strong>Calibration</strong>
              <small>Fine-tune the camera settings</small>
            </span>
            <span aria-hidden="true">→</span>
          </a>
        </aside>
      </div>
    </PageLayout>
  )
}
