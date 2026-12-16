// Approvals (SPEC F2, F4): proposals waiting for approval and answers whose sources
// changed (needs review). Each shows who proposed it; your own can't be approved by you.
import { type FormEvent, useState } from 'react'
import { errorMessage } from '../api/client'
import { Alert, Button, Dialog, PageHeading } from '../components/ui'
import { type Verified, useApprove, usePropose, useReject, useVerifiedList } from '../trust/api'
import { AnswerFormDialog, Empty, Loading, ReviewTabs, TextArea, VerifiedCard } from '../trust/components'

function RejectDialog({ item, onClose }: { item: Verified; onClose: () => void }) {
  const reject = useReject()
  const [reason, setReason] = useState('')
  const submit = (event: FormEvent) => {
    event.preventDefault()
    reject.mutate({ id: item.id, reason }, { onSuccess: onClose })
  }
  return (
    <Dialog title="Reject this answer?" onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <p className="text-slate-700">{item.question}</p>
        <TextArea label="Reason (optional)" rows={3} max={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
        {reject.isError && <Alert>{errorMessage(reject.error)}</Alert>}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" variant="danger" busy={reject.isPending}>
            Reject
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

function Waiting({ items }: { items: Verified[] }) {
  const approve = useApprove()
  const [rejecting, setRejecting] = useState<Verified | null>(null)
  return (
    <ul className="flex flex-col gap-3">
      {items.map((item) => (
        <li key={item.id}>
          <VerifiedCard item={item}>
            {item.can_approve ? (
              <Button
                busy={approve.isPending && approve.variables === item.id}
                onClick={() => approve.mutate(item.id)}
              >
                {item.status === 'needs_review' ? 'Re-approve' : 'Approve'}
              </Button>
            ) : (
              <p className="w-full text-sm text-slate-600">
                You proposed this, so a different staff member must approve it.
              </p>
            )}
            <Button variant="secondary" onClick={() => setRejecting(item)}>
              Reject
            </Button>
          </VerifiedCard>
          {approve.isError && approve.variables === item.id && <Alert>{errorMessage(approve.error)}</Alert>}
        </li>
      ))}
      {rejecting && <RejectDialog item={rejecting} onClose={() => setRejecting(null)} />}
    </ul>
  )
}

export function ApprovalsPage() {
  const proposed = useVerifiedList({ status: 'proposed', kind: 'answer' })
  const review = useVerifiedList({ status: 'needs_review', kind: 'answer' })
  const propose = usePropose()
  const [proposing, setProposing] = useState(false)
  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-4">
      <PageHeading actions={<Button onClick={() => setProposing(true)}>Propose an answer</Button>}>Approvals</PageHeading>
      <ReviewTabs />
      {propose.isSuccess && !proposing && (
        <Alert kind="success">Proposed. A different staff member must approve it.</Alert>
      )}

      <section aria-labelledby="waiting" className="mb-6 flex flex-col gap-3">
        <h2 id="waiting" className="text-lg font-semibold text-slate-900">
          Waiting for approval
        </h2>
        {proposed.isPending && <Loading label="Loading…" />}
        {proposed.isError && <Alert>{errorMessage(proposed.error)}</Alert>}
        {proposed.data?.length === 0 && <Empty>No proposals waiting.</Empty>}
        {proposed.data && <Waiting items={proposed.data} />}
      </section>

      <section aria-labelledby="review" className="flex flex-col gap-3">
        <h2 id="review" className="text-lg font-semibold text-slate-900">
          Needs review (a source document changed)
        </h2>
        <p className="text-sm text-slate-600">
          These are not shown to students until someone checks them against the new document and re-approves.
        </p>
        {review.isPending && <Loading label="Loading…" />}
        {review.isError && <Alert>{errorMessage(review.error)}</Alert>}
        {review.data?.length === 0 && <Empty>Nothing needs review.</Empty>}
        {review.data && <Waiting items={review.data} />}
      </section>

      {proposing && (
        <AnswerFormDialog
          title="Propose a verified answer"
          mode="answer"
          initial={{}}
          submitLabel="Propose"
          busy={propose.isPending}
          error={propose.error}
          note={<Alert kind="info">A different staff member must approve it before students get it.</Alert>}
          onSubmit={(v) =>
            propose.mutate(
              { question: v.question, answer: v.answer, document_ids: v.documentIds, knowledge_gap: false },
              { onSuccess: () => setProposing(false) },
            )
          }
          onClose={() => setProposing(false)}
        />
      )}
    </div>
  )
}
