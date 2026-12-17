// One escalation (SPEC F1): the question, the student's note, the documents search tried;
// take it, answer it (the student gets an email), then optionally turn the answer into a
// verified answer or record a knowledge gap (SPEC F2).
import { type FormEvent, useMemo, useState } from 'react'
import { Link, useParams } from 'react-router'
import { errorMessage } from '../api/client'
import { useMe } from '../auth/session'
import { maskPersonalData, rollPattern } from '../chat/personalData'
import { formatDate, placeLabel } from '../chat/SourceViewer'
import { Alert, Badge, Button, PageHeading } from '../components/ui'
import {
  ESCALATION_LABEL,
  ESCALATION_TONE,
  duration,
  formatWhen,
  useAnswerEscalation,
  useEscalation,
  usePropose,
  useTakeEscalation,
} from '../trust/api'
import { ANSWER_MAX, AnswerFormDialog, Loading, TextArea } from '../trust/components'

export function EscalationDetailPage() {
  const { escalationId = '' } = useParams()
  const escalation = useEscalation(escalationId)
  const take = useTakeEscalation(escalationId)
  const answer = useAnswerEscalation(escalationId)
  const propose = usePropose()
  const [text, setText] = useState('')
  const [proposing, setProposing] = useState<'answer' | 'gap' | null>(null)
  const e = escalation.data
  const { data: me } = useMe()
  const roll = useMemo(() => rollPattern(me?.workspace.roll_number_pattern), [me?.workspace.roll_number_pattern])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (text.trim() && text.trim().length <= ANSWER_MAX) answer.mutate(text.trim())
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-4">
      <p className="mb-2">
        <Link to="/escalations" className="inline-flex min-h-11 items-center text-blue-800 underline">
          ← Escalations
        </Link>
      </p>
      {escalation.isPending && <Loading label="Loading…" />}
      {escalation.isError && <Alert>{errorMessage(escalation.error)}</Alert>}
      {e && (
        <div className="flex flex-col gap-4">
          <PageHeading>{e.question}</PageHeading>
          <div className="flex flex-wrap items-center gap-2 text-sm text-slate-600">
            <Badge tone={ESCALATION_TONE[e.status]}>{ESCALATION_LABEL[e.status]}</Badge>
            <span>
              Asked by {e.asked_by_email ?? 'a student (only the staff member who takes it sees who)'} ·{' '}
              {formatWhen(e.created_at)}
            </span>
            {e.taken_by_email && e.status === 'in_progress' && <span>· taken by {e.taken_by_email}</span>}
          </div>
          {e.note && (
            <p className="rounded-lg bg-slate-100 p-3 text-slate-800">
              <span className="font-medium">Student&apos;s note:</span> {e.note}
            </p>
          )}

          <section aria-label="Documents tried">
            <h2 className="mb-1 font-semibold text-slate-900">Documents search tried</h2>
            {e.sources_tried.length === 0 ? (
              <p className="text-sm text-slate-600">None (asked directly, not from an answer).</p>
            ) : (
              <ul className="text-sm text-slate-700">
                {e.sources_tried.map((s) => (
                  <li key={s.chunk_id}>
                    {s.title} · {formatDate(s.doc_date)}
                    {placeLabel(s) && ` · ${placeLabel(s)}`}
                  </li>
                ))}
              </ul>
            )}
          </section>

          {e.status === 'answered' ? (
            <section aria-label="Answer" className="flex flex-col gap-3">
              <div className="rounded-lg bg-green-50 p-3">
                <p className="text-sm font-medium text-green-800">
                  Answered by {e.answered_by_email ?? 'Deleted user'} · {formatWhen(e.answered_at)}
                  {e.response_seconds != null && ` · response time ${duration(e.response_seconds)}`}
                </p>
                <p className="whitespace-pre-wrap break-words text-slate-900">{e.answer}</p>
              </div>
              <p className="text-sm text-slate-600">
                {e.email_sent_at
                  ? 'The student was emailed.'
                  : 'Email not confirmed yet (AskDesk tries again every hour); the student also sees the answer in My questions to coordinators.'}
              </p>
              {propose.isSuccess ? (
                <Alert kind="success">
                  Saved.{' '}
                  {propose.data.is_knowledge_gap ? (
                    <Link to="/knowledge-gaps" className="underline">See knowledge gaps</Link>
                  ) : (
                    <Link to="/approvals" className="underline">Another staff member must approve it</Link>
                  )}
                  .
                </Alert>
              ) : (
                <div className="flex flex-wrap gap-2">
                  <Button variant="secondary" onClick={() => setProposing('answer')}>
                    Propose as a verified answer
                  </Button>
                  <Button variant="ghost" onClick={() => setProposing('gap')}>
                    Mark as a knowledge gap
                  </Button>
                </div>
              )}
            </section>
          ) : (
            <form onSubmit={submit} className="flex flex-col gap-3">
              {e.status === 'open' && (
                <div>
                  <Button variant="secondary" busy={take.isPending} onClick={() => take.mutate()}>
                    Take it (mark in progress)
                  </Button>
                </div>
              )}
              {take.isError && <Alert>{errorMessage(take.error)}</Alert>}
              <TextArea
                label="Your answer to the student"
                rows={6}
                max={ANSWER_MAX}
                value={text}
                onChange={(ev) => setText(ev.target.value)}
                hint="The student gets it by email and in My questions to coordinators."
              />
              {answer.isError && <Alert>{errorMessage(answer.error)}</Alert>}
              <div>
                <Button type="submit" busy={answer.isPending} disabled={!text.trim() || text.trim().length > ANSWER_MAX}>
                  Send answer
                </Button>
              </div>
            </form>
          )}
        </div>
      )}
      {e && proposing && (
        <AnswerFormDialog
          title={proposing === 'gap' ? 'Mark as a knowledge gap' : 'Propose a verified answer'}
          mode={proposing}
          initial={{ question: maskPersonalData(e.question, roll), answer: proposing === 'gap' ? '' : (e.answer ?? '') }}
          submitLabel={proposing === 'gap' ? 'Save the gap' : 'Propose'}
          busy={propose.isPending}
          error={propose.error}
          note={
            proposing === 'answer' ? (
              <Alert kind="info">A different staff member must approve it before students get it.</Alert>
            ) : undefined
          }
          onSubmit={(v) =>
            propose.mutate(
              {
                question: v.question,
                answer: v.answer || null,
                document_ids: proposing === 'gap' ? [] : v.documentIds,
                knowledge_gap: proposing === 'gap',
                escalation_id: e.id,
              },
              { onSuccess: () => setProposing(null) },
            )
          }
          onClose={() => setProposing(null)}
        />
      )}
    </div>
  )
}
