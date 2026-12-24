// "Check an answer" (DECISIONS D80): staff type a question and see every step behind its
// answer: the searches, the parts found, what the AI was given, what it wrote and what the
// source check removed. Nothing is saved. The API refuses members and guests.
import { useMutation } from '@tanstack/react-query'
import { type FormEvent, type ReactNode, useState } from 'react'
import { Link } from 'react-router'
import { ApiError, type Schemas, api, errorMessage, unwrap } from '../api/client'
import { Alert, Badge, Button, PageHeading, SkeletonRows, TextField } from '../components/ui'

type Result = Schemas['DebugOut']

const REMOVED: Record<string, string> = {
  no_citation: 'No source named',
  not_in_source: 'Not in the named source',
  empty: 'Empty line',
  dates_of_another_row: 'Dates of another table row',
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="flex flex-col gap-2">
      <h2 className="text-xl font-semibold text-ink-900">{title}</h2>
      {children}
    </section>
  )
}

function Fold({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details className="rounded-lg border border-ink-200 bg-white">
      <summary className="flex min-h-11 cursor-pointer items-center px-3 font-medium text-seal-800">{title}</summary>
      <pre className="overflow-x-auto border-t border-ink-200 p-3 font-sans text-sm whitespace-pre-wrap break-words text-ink-800">
        {children}
      </pre>
    </details>
  )
}

function List({ items }: { items: string[] }) {
  return (
    <ul className="list-disc pl-5 text-sm break-words text-ink-800">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  )
}

// D83: what our own code read from the tables before the AI wrote anything
type Evidence = {
  route?: string // D87: why code did or did not answer alone
  needs?: string[]
  rows?: { named: string; document: string; complete: boolean; rows: string[] } | null
  differences?: { label: string; dates: { title: string; date: string }[] }[]
  plan?: { complete: boolean; missing: string[]; form?: string[]; facts: { group: string; text: string; from: string[] }[] } | null
}

function EvidenceFound({ evidence: e }: { evidence: Evidence }) {
  const needs = e.needs ?? []
  const differences = e.differences ?? []
  if (!needs.length && !e.rows && !differences.length && !e.plan) return null
  return (
    <Section title="What the code found itself">
      {e.route && <p className="text-sm break-words text-ink-600">Who answered: {e.route}</p>}
      {needs.length > 0 && (
        <>
          <p className="text-sm font-medium text-ink-700">A complete answer needs</p>
          <List items={needs} />
        </>
      )}
      {e.rows && (
        <>
          <p className="text-sm font-medium text-ink-700">
            {e.rows.rows.length} table rows{e.rows.named && ` for ${e.rows.named}`} in {e.rows.document}
            {!e.rows.complete && ' (the table may have more)'}
          </p>
          <List items={e.rows.rows} />
        </>
      )}
      {e.plan && (
        <>
          <p className="text-sm font-medium text-ink-700">
            Facts looked up in the tables ({e.plan.complete ? 'all found' : 'some are missing'})
          </p>
          <List items={e.plan.facts.map((f) => `${f.group ? `${f.group}: ` : ''}${f.text} (${f.from.join('; ')})`)} />
          {e.plan.missing.length > 0 && (
            <>
              <p className="text-sm font-medium text-ink-700">Not found in the tables</p>
              <List items={e.plan.missing} />
            </>
          )}
          {(e.plan.form ?? []).length > 0 && (
            <>
              <p className="text-sm font-medium text-ink-700">Read as a wish about the form, not as a fact</p>
              <List items={e.plan.form ?? []} />
            </>
          )}
        </>
      )}
      {differences.map((d) => (
        <div key={d.label}>
          <p className="text-sm font-medium text-ink-700">Documents give different dates for {d.label}</p>
          <List items={d.dates.map((x) => `${x.date}: ${x.title}`)} />
        </div>
      ))}
    </Section>
  )
}

const score = (value: number | null | undefined) => (value == null ? '–' : value.toFixed(3))

const STATUS_TEXT: Record<string, string> = {
  COMPLETE: 'Complete',
  PARTIAL: 'Partly answered',
  CONFLICT: 'Documents disagree',
  NOT_AVAILABLE: 'Not in the documents',
  NOT_VERIFIED: 'Found, but not verified',
  ERROR: 'Failed',
}

// D87: every reply of an AI, also the ones a later reply replaced
type Attempt = { provider: string; model: string; raw_answer: string; context: string; removed: { text: string; reason: string }[] }

function Attempts({ attempts }: { attempts: Attempt[] }) {
  return (
    <>
      {attempts.map((a, i) => (
        <div key={i} className="flex flex-col gap-2">
          <p className="text-sm font-medium text-ink-700">
            Reply {i + 1} of {attempts.length}, {a.model}
          </p>
          <Fold title={`Reply ${i + 1}, as the AI wrote it`}>{a.raw_answer}</Fold>
          <Fold title={`Sources for reply ${i + 1}`}>{a.context}</Fold>
          {a.removed.map((x) => (
            <p key={x.text} className="text-sm break-words text-ink-800">
              <Badge tone="red">{REMOVED[x.reason] ?? x.reason}</Badge> {x.text}
            </p>
          ))}
        </div>
      ))}
    </>
  )
}

// D88: who gave the final answer
const ROUTE_TEXT: Record<string, string> = {
  code: 'taken from the table rows by code',
  code_after_ai: 'taken from the table rows by code, the AI gave no usable answer',
  ai: 'written by the AI and checked',
  ai_and_code: 'written by the AI, facts it left out were added by code',
  daily_cap: "today's AI answers are used up",
  ai_unavailable: 'no AI answered',
}

function Steps({ result: r }: { result: Result }) {
  const hits = r.hits ?? []
  const dropped = r.dropped ?? []
  const attempts = (r.attempts ?? []) as Attempt[]
  return (
    <div className="flex flex-col gap-6">
      <Section title="Answer the student gets">
        {r.not_found_explained && (
          <Alert kind="warning">
            Why not found: {r.not_found_explained} ({r.not_found_reason})
          </Alert>
        )}
        <p className="rounded-lg border border-ink-200 bg-white p-3 whitespace-pre-wrap break-words text-ink-900">{r.answer}</p>
        <p className="text-sm text-ink-600">
          {[r.status && STATUS_TEXT[r.status], r.model === 'table-rows' ? 'taken from the table rows, no AI' : r.model, r.prompt_version, r.latency_ms == null ? null : `${(r.latency_ms / 1000).toFixed(1)} s`]
            .filter(Boolean)
            .join(', ')}
        </p>
        {r.final_route && <p className="text-sm text-ink-600">Final answer: {ROUTE_TEXT[r.final_route] ?? r.final_route}</p>}
        {(r.providers_skipped ?? []).map((x, i) => (
          <p key={i} className="text-sm break-words text-ink-600">
            Did not answer: {String(x.provider)} {String(x.model)} ({String(x.reason)})
          </p>
        ))}
        {r.trace_id && <p className="break-all text-sm text-ink-600">Trace ID in the logs: {r.trace_id}</p>}
      </Section>
      <Section title="Search">
        <p className="text-sm font-medium text-ink-700">Searched for</p>
        <List items={r.queries ?? []} />
        {(r.named_documents ?? []).length > 0 && (
          <>
            <p className="text-sm font-medium text-ink-700">Documents named in the question</p>
            <List items={r.named_documents ?? []} />
          </>
        )}
        <p className="text-sm text-ink-600">
          Best similarity {score(r.best_similarity)}. AI reranking is {r.rerank ? 'on' : 'off'}.
        </p>
      </Section>
      <EvidenceFound evidence={(r.evidence ?? {}) as Evidence} />
      <Section title={`Parts found (${hits.length})`}>
        <ul className="flex flex-col gap-2">
          {hits.map((h) => (
            <li key={h.chunk_id} className="rounded-lg border border-ink-200 bg-white p-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-sm tabular-nums text-ink-600">{h.rank}.</span>
                <Link to={`/documents/${h.document_id}`} className="inline-flex min-h-11 max-w-full items-center font-medium break-words text-seal-800 underline">
                  {h.title}
                </Link>
                {h.source != null && <Badge tone="green">Given to the AI as S{h.source}</Badge>}
              </div>
              <p className="mt-1 text-sm break-words tabular-nums text-ink-600">
                {h.page != null && `Page ${h.page}. `}
                Similarity {score(h.similarity)}, meaning rank {h.vector_rank ?? '–'}, word rank {h.keyword_rank ?? '–'}, score{' '}
                {h.score.toFixed(4)}
              </p>
              <details className="mt-1">
                <summary className="flex min-h-11 cursor-pointer items-center text-sm text-seal-800">Show the text</summary>
                <p className="text-sm whitespace-pre-wrap break-words text-ink-800">{h.content}</p>
                <p className="mt-1 text-sm break-all text-ink-500">Chunk {h.chunk_id}</p>
              </details>
            </li>
          ))}
        </ul>
      </Section>
      {r.raw_answer != null && (
        <Section title="What the AI wrote">
          <Fold title="Answer before the source check">{r.raw_answer}</Fold>
          {(attempts.length > 1 || attempts.some((a) => a.removed.length > 0)) && <Attempts attempts={attempts} />}
          {dropped.length === 0 && <p className="text-sm text-ink-600">The source check removed nothing.</p>}
          <ul className="flex flex-col gap-2">
            {dropped.map((d, i) => (
              <li key={i} className="rounded-lg border border-ink-200 bg-white p-3">
                <Badge tone="red">{REMOVED[d.reason] ?? d.reason}</Badge>
                <p className="mt-1 text-sm whitespace-pre-wrap break-words text-ink-800">{d.text}</p>
                {d.numbers.length > 0 && (
                  <p className="mt-1 text-sm text-ink-600">Numbers without a source: {d.numbers.join(', ')}</p>
                )}
                {d.kept_part && <p className="mt-1 text-sm text-ink-600">The rest of this list was kept.</p>}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {(r.prompt ?? []).length > 0 && (
        <Section title="What the AI was given">
          {(r.notes ?? []).length > 0 && <Fold title="Notes from AskDesk">{(r.notes ?? []).join('\n')}</Fold>}
          <Fold title="Sources">{r.context}</Fold>
          <Fold title="Full prompt">{(r.prompt ?? []).map((m) => `[${m.role}]\n${m.content}`).join('\n\n')}</Fold>
        </Section>
      )}
    </div>
  )
}

export function AnswerCheckPage() {
  const [question, setQuestion] = useState('')
  const [asStudent, setAsStudent] = useState(true)
  const check = useMutation({
    mutationFn: () => unwrap(api.POST('/debug/ask', { body: { question, as_student: asStudent } })),
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (question.trim()) check.mutate()
  }
  const off = check.error instanceof ApiError && check.error.status === 404
  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-4">
      <PageHeading>Check an answer</PageHeading>
      <p className="mb-3 text-sm text-ink-600">
        See every step behind an answer. Nothing is saved, but each check uses one AI answer of today’s limit.
      </p>
      <form onSubmit={submit} className="mb-6 flex flex-col gap-3">
        <TextField label="Question" value={question} maxLength={500} onChange={(e) => setQuestion(e.target.value)} />
        <label className="flex min-h-11 items-center gap-2 text-ink-800">
          <input
            type="checkbox"
            checked={asStudent}
            onChange={(e) => setAsStudent(e.target.checked)}
            className="size-5 accent-seal-800"
          />
          Search only what a student can see
        </label>
        <div>
          <Button type="submit" busy={check.isPending} disabled={!question.trim()}>
            Check
          </Button>
        </div>
      </form>
      {check.isPending && <SkeletonRows label="Checking…" />}
      {check.isError && <Alert>{off ? 'This check is switched off on this server.' : errorMessage(check.error)}</Alert>}
      {check.data && !check.isPending && <Steps result={check.data} />}
    </div>
  )
}
