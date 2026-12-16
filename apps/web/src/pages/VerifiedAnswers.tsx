// Verified answers (SPEC F2-F4): filter by status (needs review included). Editing makes a
// new revision that needs approval again; archiving stops it being served. Admins can turn
// "verified answers before search" (F3) on or off for the workspace.
import { useState } from 'react'
import { errorMessage } from '../api/client'
import { isAdmin, useMe } from '../auth/session'
import { Alert, Button, ConfirmDialog, PageHeading } from '../components/ui'
import {
  type Verified,
  type VerifiedStatus,
  useArchive,
  useEditVerified,
  useFlags,
  useSetFlag,
  useVerifiedList,
} from '../trust/api'
import { AnswerFormDialog, Empty, FilterChips, Loading, ReviewTabs, VerifiedCard } from '../trust/components'

type Filter = VerifiedStatus | 'all'
const FILTERS: { value: Filter; label: string }[] = [
  { value: 'approved', label: 'Approved' },
  { value: 'needs_review', label: 'Needs review' },
  { value: 'proposed', label: 'Waiting' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'archived', label: 'Archived' },
  { value: 'all', label: 'All' },
]

function MatchingSwitch() {
  const flags = useFlags(true)
  const setFlag = useSetFlag()
  const flag = flags.data?.find((f) => f.key === 'verified_matching')
  if (!flag) return null
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white p-3">
      <p className="text-sm text-slate-700">
        <span className="font-semibold">Verified answers before search: {flag.enabled ? 'On' : 'Off'}.</span>{' '}
        {flag.description}
      </p>
      <Button
        variant="secondary"
        busy={setFlag.isPending}
        onClick={() => setFlag.mutate({ key: flag.key, enabled: !flag.enabled })}
      >
        Turn {flag.enabled ? 'off' : 'on'}
      </Button>
      {setFlag.isError && <Alert>{errorMessage(setFlag.error)}</Alert>}
    </div>
  )
}

export function VerifiedAnswersPage() {
  const { data: me } = useMe()
  const [filter, setFilter] = useState<Filter>('approved')
  const list = useVerifiedList({ status: filter === 'all' ? undefined : filter, kind: 'answer' })
  const edit = useEditVerified()
  const archive = useArchive()
  const [editing, setEditing] = useState<Verified | null>(null)
  const [archiving, setArchiving] = useState<Verified | null>(null)
  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-4">
      <PageHeading>Verified answers</PageHeading>
      <ReviewTabs />
      {isAdmin(me) && <MatchingSwitch />}
      <FilterChips label="Filter by status" options={FILTERS} value={filter} onChange={setFilter} />
      {edit.isSuccess && !editing && <Alert kind="success">Saved as a new revision. It needs approval again.</Alert>}
      {list.isPending && <Loading label="Loading…" />}
      {list.isError && <Alert>{errorMessage(list.error)}</Alert>}
      {list.data?.length === 0 && <Empty>No verified answers here.</Empty>}
      <ul className="flex flex-col gap-3">
        {list.data?.map((item) => (
          <li key={item.id}>
            <VerifiedCard item={item}>
              {item.status !== 'archived' && (
                <>
                  <Button variant="secondary" onClick={() => setEditing(item)}>
                    Edit
                  </Button>
                  <Button variant="ghost" onClick={() => setArchiving(item)}>
                    Archive
                  </Button>
                </>
              )}
            </VerifiedCard>
          </li>
        ))}
      </ul>
      {editing && (
        <AnswerFormDialog
          title="Edit verified answer"
          mode="answer"
          initial={{
            question: editing.question,
            answer: editing.answer,
            documentIds: editing.sources.filter((s) => s.status === 'published').map((s) => s.document_id),
          }}
          submitLabel="Save as new revision"
          busy={edit.isPending}
          error={edit.error}
          note={
            <Alert kind="info">
              Your edit is a new revision. A different staff member must approve it; until then students get the current
              approved text.
            </Alert>
          }
          onSubmit={(v) =>
            edit.mutate(
              { id: editing.id, question: v.question, answer: v.answer, document_ids: v.documentIds },
              { onSuccess: () => setEditing(null) },
            )
          }
          onClose={() => setEditing(null)}
        />
      )}
      {archiving && (
        <ConfirmDialog
          title="Archive this answer?"
          message={
            <>
              <p className="font-medium">{archiving.question}</p>
              <p className="mt-2">Students will no longer get it. This can&apos;t be undone (propose it again instead).</p>
              {archive.isError && <Alert>{errorMessage(archive.error)}</Alert>}
            </>
          }
          confirmLabel="Archive"
          danger
          busy={archive.isPending}
          onConfirm={() => archive.mutate(archiving.id, { onSuccess: () => setArchiving(null) })}
          onCancel={() => setArchiving(null)}
        />
      )}
    </div>
  )
}
