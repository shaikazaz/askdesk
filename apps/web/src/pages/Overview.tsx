// The staff start page (D84): what waits for someone, then how the last 30 days went.
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router'
import { type DocStatus, type Schemas, api, errorMessage, unwrap } from '../api/client'
import { Alert, PageHeading, SkeletonRows } from '../components/ui'
import { STATUS_LABEL } from '../documents/api'
import { CommonQuestions, Numbers, UsedDocuments, useInsights } from './Insights'

type Overview = Schemas['OverviewOut']
const DAYS = 30

export function waiting(o: Overview): { label: string; count: number; to: string }[] {
  const rows = [
    { label: 'Questions from students without an answer', count: o.open_escalations, to: '/escalations' },
    { label: 'Drafts to check and publish', count: o.by_status.draft ?? 0, to: '/documents?status=draft' },
    { label: 'Documents that could not be read', count: o.by_status.failed ?? 0, to: '/documents?status=failed' },
    { label: 'Verified answers to approve', count: o.answers_to_approve, to: '/approvals' },
    { label: 'Verified answers whose source changed', count: o.answers_to_review, to: '/verified-answers' },
  ]
  return rows.filter((r) => r.count > 0)
}

function Waiting({ data }: { data: Overview }) {
  const rows = waiting(data)
  return (
    <section aria-labelledby="waiting" className="flex flex-col gap-2">
      <h2 id="waiting" className="text-xl font-semibold text-ink-900">
        Waiting for you
      </h2>
      {rows.length === 0 && <p className="text-ink-600">Nothing. Every question is answered and every draft is handled.</p>}
      <ul className="divide-y divide-ink-200 rounded-lg border border-ink-200 bg-white empty:hidden">
        {rows.map((r) => (
          <li key={r.label}>
            <Link
              to={r.to}
              className="flex min-h-11 items-center justify-between gap-3 px-4 py-2 text-ink-900 hover:bg-seal-50 focus-visible:outline-2 focus-visible:outline-seal-700"
            >
              <span>
                {r.label}
                {r.to === '/documents?status=draft' && data.personal_data_to_check > 0 && (
                  <span className="block text-sm text-warn-800">{data.personal_data_to_check} with personal data to check</span>
                )}
              </span>
              <span className="font-serif text-xl font-semibold tabular-nums">{r.count}</span>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  )
}

const SHOWN: DocStatus[] = ['published', 'draft', 'processing', 'failed', 'replaced', 'unpublished']

function DocumentCounts({ data }: { data: Overview }) {
  return (
    <section aria-labelledby="counts" className="flex flex-col gap-2">
      <h2 id="counts" className="text-xl font-semibold text-ink-900">
        Documents
      </h2>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-1 rounded-lg border border-ink-200 bg-white p-4 sm:grid-cols-3">
        {SHOWN.map((s) => (
          <div key={s} className="flex justify-between gap-2 border-b border-ink-200 py-1">
            <dt className="text-ink-700">{STATUS_LABEL[s]}</dt>
            <dd className="font-semibold tabular-nums text-ink-900">{data.by_status[s] ?? 0}</dd>
          </div>
        ))}
      </dl>
      <p className="text-sm text-ink-600">
        {data.documents} in all.{' '}
        <Link to="/documents" className="inline-flex min-h-11 items-center text-seal-800 underline">
          Open the documents
        </Link>
      </p>
    </section>
  )
}

export function OverviewPage() {
  const overview = useQuery({ queryKey: ['overview'], queryFn: () => unwrap(api.GET('/overview')) })
  const insights = useInsights(DAYS)
  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-4 py-4">
      <PageHeading>Overview</PageHeading>
      {overview.isPending && <SkeletonRows label="Loading the overview" />}
      {overview.isError && <Alert>{errorMessage(overview.error)}</Alert>}
      {overview.data && <Waiting data={overview.data} />}
      {insights.isError && <Alert>{errorMessage(insights.error)}</Alert>}
      {insights.data && (
        <>
          <div className="flex flex-col gap-2">
            <h2 className="text-xl font-semibold text-ink-900">Last {DAYS} days</h2>
            <Numbers data={insights.data} />
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            <CommonQuestions data={insights.data} />
            <UsedDocuments data={insights.data} />
          </div>
        </>
      )}
      {overview.data && <DocumentCounts data={overview.data} />}
    </div>
  )
}
