// Staff escalation queue (SPEC F1): oldest first, filter by status.
import { useState } from 'react'
import { Link } from 'react-router'
import { errorMessage } from '../api/client'
import { Alert, Badge, PageHeading } from '../components/ui'
import { ESCALATION_LABEL, ESCALATION_TONE, type EscalationStatus, timeAgo, useEscalationQueue } from '../trust/api'
import { Empty, FilterChips, Loading } from '../trust/components'

type Filter = EscalationStatus | 'all'
const FILTERS: { value: Filter; label: string }[] = [
  { value: 'open', label: 'Open' },
  { value: 'in_progress', label: 'In progress' },
  { value: 'answered', label: 'Answered' },
  { value: 'all', label: 'All' },
]

export function EscalationQueuePage() {
  const [filter, setFilter] = useState<Filter>('open')
  const queue = useEscalationQueue(filter === 'all' ? undefined : filter)
  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-4">
      <PageHeading>Escalations</PageHeading>
      <FilterChips label="Filter by status" options={FILTERS} value={filter} onChange={setFilter} />
      {queue.isPending && <Loading label="Loading the queue…" />}
      {queue.isError && <Alert>{errorMessage(queue.error)}</Alert>}
      {queue.data?.length === 0 && <Empty>Nothing here. Well done!</Empty>}
      <ul className="flex flex-col gap-2">
        {queue.data?.map((e) => (
          <li key={e.id}>
            <Link
              to={`/escalations/${e.id}`}
              className="flex min-h-11 flex-col gap-1 rounded-xl border border-slate-200 bg-white p-3 hover:border-blue-300 focus-visible:outline-2 focus-visible:outline-blue-700"
            >
              <span className="flex flex-wrap items-center gap-2">
                <Badge tone={ESCALATION_TONE[e.status]}>{ESCALATION_LABEL[e.status]}</Badge>
                <span className="text-sm text-slate-500">{timeAgo(e.created_at)}</span>
              </span>
              <span className="font-semibold text-slate-900">{e.question}</span>
              <span className="text-sm text-slate-500">
                {e.asked_by_email ?? 'A student'}
                {e.taken_by_email && e.status === 'in_progress' && ` · taken by ${e.taken_by_email}`}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </div>
  )
}
