// Knowledge gaps (SPEC F2, F4): questions the documents don't answer. Staff write an answer
// (it goes to approval, and the gap closes when it is approved) or close the gap.
import { useState } from 'react'
import { Link } from 'react-router'
import { errorMessage } from '../api/client'
import { Alert, Button, ConfirmDialog, PageHeading } from '../components/ui'
import { type Verified, useArchive, useEditVerified, usePropose, useVerifiedList } from '../trust/api'
import { AnswerFormDialog, Empty, Loading, ReviewTabs, VerifiedCard } from '../trust/components'

export function KnowledgeGapsPage() {
  const gaps = useVerifiedList({ status: 'proposed', kind: 'gap' })
  const edit = useEditVerified()
  const propose = usePropose()
  const archive = useArchive()
  const [answering, setAnswering] = useState<Verified | null>(null)
  const [adding, setAdding] = useState(false)
  const [closing, setClosing] = useState<Verified | null>(null)
  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-4">
      <PageHeading actions={<Button onClick={() => setAdding(true)}>Record a gap</Button>}>Knowledge gaps</PageHeading>
      <ReviewTabs />
      <p className="mb-3 text-sm text-slate-600">
        Questions students ask that no document answers. Upload or update a document, then write the answer.
      </p>
      {edit.isSuccess && !answering && (
        <Alert kind="success">
          Answer proposed. The gap closes when <Link to="/approvals" className="underline">a different staff member approves it</Link>.
        </Alert>
      )}
      {gaps.isPending && <Loading label="Loading…" />}
      {gaps.isError && <Alert>{errorMessage(gaps.error)}</Alert>}
      {gaps.data?.length === 0 && <Empty>No open knowledge gaps.</Empty>}
      <ul className="flex flex-col gap-3">
        {gaps.data?.map((gap) => (
          <li key={gap.id}>
            <VerifiedCard item={gap}>
              <Button variant="secondary" onClick={() => setAnswering(gap)}>
                Write an answer
              </Button>
              <Button variant="ghost" onClick={() => setClosing(gap)}>
                Close
              </Button>
            </VerifiedCard>
          </li>
        ))}
      </ul>
      {answering && (
        <AnswerFormDialog
          title="Answer this gap"
          mode="answer"
          initial={{ question: answering.question }}
          submitLabel="Propose"
          busy={edit.isPending}
          error={edit.error}
          onSubmit={(v) =>
            edit.mutate(
              { id: answering.id, question: v.question, answer: v.answer, document_ids: v.documentIds },
              { onSuccess: () => setAnswering(null) },
            )
          }
          onClose={() => setAnswering(null)}
        />
      )}
      {adding && (
        <AnswerFormDialog
          title="Record a knowledge gap"
          mode="gap"
          initial={{}}
          submitLabel="Save the gap"
          busy={propose.isPending}
          error={propose.error}
          onSubmit={(v) =>
            propose.mutate(
              { question: v.question, answer: v.answer || null, knowledge_gap: true },
              { onSuccess: () => setAdding(false) },
            )
          }
          onClose={() => setAdding(false)}
        />
      )}
      {closing && (
        <ConfirmDialog
          title="Close this gap?"
          message={
            <>
              <p className="font-medium">{closing.question}</p>
              {archive.isError && <Alert>{errorMessage(archive.error)}</Alert>}
            </>
          }
          confirmLabel="Close gap"
          busy={archive.isPending}
          onConfirm={() => archive.mutate(closing.id, { onSuccess: () => setClosing(null) })}
          onCancel={() => setClosing(null)}
        />
      )}
    </div>
  )
}
