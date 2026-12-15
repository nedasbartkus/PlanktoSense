import Stream from "../Stream.jsx"
import PageLayout from "../../../components/PageLayout.jsx"

export default function PreviewNodeRed() {
  return (
    <PageLayout title="Preview stream">
      <section class="panel">
        <Stream />
      </section>
    </PageLayout>
  )
}
