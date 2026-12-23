// Staff insights (SPEC G2) and the weekly blind review (SPEC G3). Numbers come from the
// viewer's own workspace. The review CSV has no model names; only admins download the key.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { type Schemas, api, errorMessage, unwrap } from '../api/client'
import { isAdmin, useMe } from '../auth/session'
import { displayTitle } from '../chat/ask'
import { formatDate } from '../chat/SourceViewer'
import { REASONS } from '../chat/Feedback'
import { Alert, Badge, Button, PageHeading } from '../components/ui'
import { Empty, Loading } from '../trust/components'
import { duration, formatWhen } from '../trust/api'

type Insights = Schemas['InsightsOut']
type Review = Schemas['ReviewOut']
const REVIEWS_KEY = ['reviews'] as const
const PERIODS = [7, 30] as const

export function useInsights(days: number) {
  return useQuery({
    queryKey: ['insights', days],
    queryFn: () => unwrap(api.GET('/insights', { params: { query: { days } } })),
  })
}

// 9C2 WE10: "since" is a UTC time; its day in India (Asia/Kolkata), not the UTC day.
export function indiaDay(iso: string): string {
  return new Date(iso).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' }) // YYYY-MM-DD
}

const reasonLabel = (reason: string | null | undefined) =>
  REASONS.find((r) => r.value === reason)?.label ?? 'No reason'

// The browser saves a CSV the API sent (the cookie and the no-store rule still apply).
// 9C2 WE3: read the body as a Blob (bytes as sent): reading it as text dropped the UTF-8 BOM
// that tells Excel the file is UTF-8 (₹, Hindi and Telugu came out garbled). The object URL
// is revoked a little later: Safari starts the download after click() returns.
export async function downloadCsv(path: 'answers.csv' | 'key.csv', review: Review): Promise<void> {
  const url = path === 'answers.csv' ? '/reviews/{review_id}/answers.csv' : '/reviews/{review_id}/key.csv'
  const blob = await unwrap(
    api.GET(url, { params: { path: { review_id: review.id } }, parseAs: 'blob' }) as Promise<{
      data?: Blob
      error?: unknown
      response: Response
    }>,
  )
  const day = review.created_at.slice(0, 10)
  const name = path === 'answers.csv' ? `askdesk-review-${day}.csv` : `askdesk-review-${day}-key.csv`
  const link = document.createElement('a')
  link.href = URL.createObjectURL(new Blob([blob], { type: 'text/csv;charset=utf-8' }))
  link.download = name
  document.body.appendChild(link)
  link.click()
  link.remove()
  const href = link.href
  setTimeout(() => URL.revokeObjectURL(href), 60_000)
}

function Stat({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="rounded-lg border border-ink-200 bg-white p-4">
      <p className="text-sm text-ink-600">{label}</p>
      <p className="mt-1 font-serif text-3xl font-semibold tabular-nums text-ink-900">{value}</p>
      {detail && <p className="mt-1 text-sm text-ink-500">{detail}</p>}
    </div>
  )
}

const pct = (value: number | null | undefined) => (value == null ? '–' : `${value}%`)

export function Numbers({ data }: { data: Insights }) {
  return (
    <section aria-label="Numbers" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      <Stat
        label="Questions"
        value={String(data.questions)}
        detail={`${data.answers - data.not_found} answered, ${data.not_found} not found`}
      />
      <Stat
        label="Helpful rate"
        value={pct(data.helpful_rate)}
        detail={`${data.thumbs_up} thumbs up, ${data.thumbs_down} thumbs down`}
      />
      <Stat label="Escalation rate" value={pct(data.escalation_rate)} detail={`${data.escalations} escalations`} />
      <Stat
        label="Median response time"
        value={data.median_response_seconds == null ? '–' : duration(data.median_response_seconds)}
        detail={
          `${data.escalations_answered} answered by staff` +
          (data.median_answer_ms == null ? '' : `, AskDesk answers in ${(data.median_answer_ms / 1000).toFixed(1)} s`)
        }
      />
    </section>
  )
}

// D84: what people ask most, and the documents behind the answers
export function CommonQuestions({ data }: { data: Insights }) {
  return (
    <section aria-labelledby="common" className="flex min-w-0 flex-col gap-2">
      <h2 id="common" className="text-xl font-semibold text-ink-900">
        Asked more than once
      </h2>
      {data.common_questions.length === 0 && <Empty>No question was asked twice in this period.</Empty>}
      <CountedList rows={data.common_questions.map((q) => ({ key: q.question, text: q.question, count: q.count }))} />
    </section>
  )
}

export function UsedDocuments({ data }: { data: Insights }) {
  return (
    <section aria-labelledby="used" className="flex min-w-0 flex-col gap-2">
      <h2 id="used" className="text-xl font-semibold text-ink-900">
        Documents used most in answers
      </h2>
      {data.used_documents.length === 0 && <Empty>No answer used a document in this period.</Empty>}
      <CountedList
        rows={data.used_documents.map((d) => ({
          key: d.document_id,
          text: displayTitle(d.title),
          count: d.count,
          to: `/documents/${d.document_id}`,
        }))}
      />
    </section>
  )
}

function CountedList({ rows }: { rows: { key: string; text: string; count: number; to?: string }[] }) {
  if (!rows.length) return null
  return (
    <ol className="divide-y divide-ink-200 rounded-lg border border-ink-200 bg-white">
      {rows.map((r) => (
        <li key={r.key} className="flex min-h-11 items-center justify-between gap-3 px-4 py-1">
          {r.to ? (
            <Link to={r.to} className="break-anywhere inline-flex min-h-11 items-center text-seal-800 underline-offset-2 hover:underline">
              {r.text}
            </Link>
          ) : (
            <span className="break-anywhere text-ink-900">{r.text}</span>
          )}
          <span className="tabular-nums text-ink-700">{r.count}</span>
        </li>
      ))}
    </ol>
  )
}

function Gaps({ data }: { data: Insights }) {
  return (
    <section aria-labelledby="gaps" className="flex flex-col gap-2">
      <h2 id="gaps" className="text-xl font-semibold text-ink-900">
        Knowledge gaps
      </h2>
      <p className="text-sm text-ink-600">Questions that ended “not found” or got a thumbs-down, grouped by similar wording.</p>
      {data.not_found > 0 && (
        <p className="text-sm text-ink-600">
          Not found: {data.not_found_no_match} with no document close to the question (a document may be missing),{' '}
          {data.not_found_no_answer} where pages were read but did not have the answer.
        </p>
      )}
      {data.knowledge_gaps.length === 0 && <Empty>No gaps in this period.</Empty>}
      <ul className="flex flex-col gap-2">
        {data.knowledge_gaps.map((gap) => (
          <li key={gap.question} className="rounded-lg border border-ink-200 bg-white p-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="font-medium text-ink-900">{gap.question}</p>
              <span className="text-sm tabular-nums text-ink-600">
                {gap.count} {gap.count === 1 ? 'time' : 'times'}
              </span>
            </div>
            <div className="mt-1 flex flex-wrap gap-1">
              {gap.not_found > 0 && <Badge tone="amber">Not found: {gap.not_found}</Badge>}
              {gap.thumbs_down > 0 && <Badge tone="red">Thumbs down: {gap.thumbs_down}</Badge>}
            </div>
            {gap.examples.length > 1 && (
              <p className="mt-1 text-sm text-ink-600">Also asked as: {gap.examples.slice(1).join('; ')}</p>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

function ThumbsDown({ data }: { data: Insights }) {
  return (
    <section aria-labelledby="down" className="flex flex-col gap-2">
      <h2 id="down" className="text-xl font-semibold text-ink-900">
        Thumbs-down answers
      </h2>
      {data.thumbs_down_list.length === 0 && <Empty>No thumbs-down in this period.</Empty>}
      <ul className="flex flex-col gap-2">
        {data.thumbs_down_list.map((item) => (
          <li key={item.message_id} className="rounded-lg border border-ink-200 bg-white p-3">
            <p className="font-medium text-ink-900">{item.question || '(question not found)'}</p>
            <div className="mt-1 flex flex-wrap items-center gap-1">
              <Badge tone="red">{reasonLabel(item.reason)}</Badge>
              {item.escalated && <Badge tone="blue">Escalated</Badge>}
              <span className="text-sm text-ink-500">{formatWhen(item.created_at)}</span>
            </div>
            {item.comment && <p className="mt-1 text-sm text-ink-700">“{item.comment}”</p>}
            <details className="mt-2">
              <summary className="min-h-11 cursor-pointer content-center text-sm font-medium text-seal-800">
                Show the answer and its sources
              </summary>
              <p className="mt-1 whitespace-pre-wrap text-sm text-ink-800">{item.answer}</p>
              {item.sources.length > 0 && (
                <ul className="mt-1 text-sm text-ink-600">
                  {item.sources.map((s, i) => (
                    <li key={i}>
                      {s.title}
                      {s.page ? `, page ${s.page}` : ''}
                    </li>
                  ))}
                </ul>
              )}
            </details>
          </li>
        ))}
      </ul>
    </section>
  )
}

function WeeklyReview({ admin }: { admin: boolean }) {
  const queryClient = useQueryClient()
  const reviews = useQuery({ queryKey: REVIEWS_KEY, queryFn: () => unwrap(api.GET('/reviews')) })
  const [downloadError, setDownloadError] = useState<string | null>(null)
  const create = useMutation({
    mutationFn: () => unwrap(api.POST('/reviews')),
    onSuccess: async (review) => {
      await queryClient.invalidateQueries({ queryKey: REVIEWS_KEY })
      await get('answers.csv', review)
    },
  })
  const get = async (path: 'answers.csv' | 'key.csv', review: Review) => {
    setDownloadError(null)
    try {
      await downloadCsv(path, review)
    } catch (error) {
      setDownloadError(errorMessage(error))
    }
  }
  return (
    <section aria-labelledby="review" className="flex flex-col gap-2">
      <h2 id="review" className="text-xl font-semibold text-ink-900">
        Weekly review
      </h2>
      <p className="text-sm text-ink-600">
        20 random answers from the last 7 days as a CSV: grade each one and add a note. Model names are hidden so the review is
        fair{admin ? '; as an admin you can download the key' : ''}. Personal data is masked.
      </p>
      <div>
        <Button busy={create.isPending} onClick={() => create.mutate()}>
          Make a review CSV
        </Button>
      </div>
      {create.isError && <Alert>{errorMessage(create.error)}</Alert>}
      {downloadError && <Alert>{downloadError}</Alert>}
      {reviews.data && reviews.data.length > 0 && (
        <ul className="flex flex-col gap-2">
          {reviews.data.map((review) => (
            <li
              key={review.id}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-ink-200 bg-white p-3"
            >
              <span className="text-sm text-ink-700">
                {formatWhen(review.created_at)}, {review.count} answers
              </span>
              <span className="flex flex-wrap gap-2">
                <Button variant="secondary" onClick={() => void get('answers.csv', review)}>
                  Download CSV
                </Button>
                {admin && (
                  <Button variant="ghost" onClick={() => void get('key.csv', review)}>
                    Download key
                  </Button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

export function InsightsPage() {
  const { data: me } = useMe()
  const [days, setDays] = useState<number>(7)
  const insights = useInsights(days)
  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-4 py-4">
      <PageHeading
        actions={
          <div role="group" aria-label="Period" className="flex gap-1">
            {PERIODS.map((p) => (
              <Button key={p} variant={p === days ? 'primary' : 'secondary'} aria-pressed={p === days} onClick={() => setDays(p)}>
                Last {p} days
              </Button>
            ))}
          </div>
        }
      >
        Insights
      </PageHeading>
      {insights.isPending && <Loading label="Loading…" />}
      {insights.isError && <Alert>{errorMessage(insights.error)}</Alert>}
      {insights.data && (
        <>
          <p className="text-sm text-ink-600">Since {formatDate(indiaDay(insights.data.since))}.</p>
          <Numbers data={insights.data} />
          <div className="grid gap-6 lg:grid-cols-2">
            <CommonQuestions data={insights.data} />
            <UsedDocuments data={insights.data} />
          </div>
          <Gaps data={insights.data} />
          <ThumbsDown data={insights.data} />
        </>
      )}
      <WeeklyReview admin={!!me && isAdmin(me)} />
      <p className="text-sm text-ink-600">
        Did a question get a wrong answer or “not found”?{' '}
        <Link to="/answer-check" className="inline-flex min-h-11 items-center text-seal-800 underline">
          Check an answer
        </Link>{' '}
        shows every step behind it.
      </p>
    </div>
  )
}
