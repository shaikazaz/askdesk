// A student's own escalations and the coordinators' replies (SPEC F1). The API only ever
// returns the caller's own.
import { useEffect, useState } from 'react'
import { errorMessage } from '../api/client'
import { EscalateDialog } from '../chat/EscalateDialog'
import { Alert, Badge, Button, PageHeading } from '../components/ui'
import { useMe } from '../auth/session'
import { ESCALATION_LABEL, ESCALATION_TONE, formatWhen, markEscalationsSeen, useMyEscalations } from '../trust/api'
import { Empty, Loading } from '../trust/components'

export function MyEscalationsPage() {
  const list = useMyEscalations()
  const [asking, setAsking] = useState(false)
  const { data: me } = useMe()
  // 9C C9: opening this page reads the new answers (the menu badge goes away)
  useEffect(() => {
    if (me && list.data) markEscalationsSeen(me.id, list.data.map((e) => e.answered_at))
  }, [me, list.data])
  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-4">
      <PageHeading actions={<Button onClick={() => setAsking(true)}>Ask a coordinator</Button>}>
        My escalations
      </PageHeading>
      {list.isPending && <Loading label="Loading…" />}
      {list.isError && <Alert>{errorMessage(list.error)}</Alert>}
      {list.data?.length === 0 && (
        <Empty>No questions sent to a coordinator yet. When an answer says “not found”, tap “Ask a coordinator”.</Empty>
      )}
      <ul className="flex flex-col gap-3">
        {list.data?.map((e) => (
          <li key={e.id}>
            <article aria-label={e.question} className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-white p-4">
              <div className="flex flex-wrap items-center gap-2">
                <Badge tone={ESCALATION_TONE[e.status]}>{ESCALATION_LABEL[e.status]}</Badge>
                <span className="text-sm text-slate-500">Sent {formatWhen(e.created_at)}</span>
              </div>
              <h2 className="font-semibold text-slate-900">{e.question}</h2>
              {e.note && <p className="text-sm text-slate-600">Your note: {e.note}</p>}
              {e.answer ? (
                <div className="rounded-lg bg-green-50 p-3">
                  <p className="text-xs font-semibold uppercase tracking-wide text-green-800">
                    Coordinator&apos;s answer · {formatWhen(e.answered_at)}
                  </p>
                  <p className="whitespace-pre-wrap break-words text-slate-900">{e.answer}</p>
                </div>
              ) : (
                <p className="text-sm text-slate-600">Waiting for a coordinator. You will get an email.</p>
              )}
            </article>
          </li>
        ))}
      </ul>
      {asking && <EscalateDialog onClose={() => setAsking(false)} />}
    </div>
  )
}
