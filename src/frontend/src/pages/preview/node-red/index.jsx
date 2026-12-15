import PlanktocamViewer from "../PlanktocamViewer.jsx"
import PageLayout from "../../../components/PageLayout.jsx"

export default function PreviewNodeRed() {
  return (
    <PageLayout title="PlanktoCam preview">
      <section class="panel">
        <PlanktocamViewer />
      </section>
    </PageLayout>
  )
}
