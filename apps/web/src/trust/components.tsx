// Shared pieces for escalations and verified answers (SPEC F1-F4). Phone first: 44 px
// targets, 16 px text in inputs, one column.
import { type FormEvent, type ReactNode, type TextareaHTMLAttributes, useId, useState } from 'react'
import { NavLink } from 'react-router'
import { errorMessage } from '../api/client'
import { formatDate } from '../chat/SourceViewer'
import { Alert, Badge, Button, Dialog, Spinner } from '../components/ui'
import { useDocuments } from '../documents/api'
import { VERIFIED_LABEL, VERIFIED_TONE, type Verified, formatWhen } from './api'

export function TextArea({
  label,
  hint,
  max,
  value,
  ...props
}: TextareaHTMLAttributes<HTMLTextAreaElement> & { label: string; hint?: string; max?: number; value: string }) {
  const id = useId()
  const tooLong = max !== undefined && value.trim().length > max
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-sm font-medium text-slate-700">
        {label}
      </label>
      <textarea
        id={id}
        rows={4}
        value={value}
        aria-describedby={`${id}-help`}
        aria-invalid={tooLong || undefined}
        className="min-h-11 w-full rounded-lg border border-slate-500 bg-white px-3 py-2 text-base text-slate-900 focus:border-blue-700 focus:outline-2 focus:outline-blue-700"
        {...props}
      />
      <p id={`${id}-help`} className="flex justify-between gap-2 text-sm text-slate-500">
        <span>{hint}</span>
        {max !== undefined && (
          <span className={tooLong ? 'font-semibold text-red-700' : undefined}>
            {value.trim().length}/{max}
          </span>
        )}
      </p>
    </div>
  )
}

export function FilterChips<T extends string>({
  label,
  options,
  value,
  onChange,
}: {
  label: string
  options: { value: T; label: string }[]
  value: T
  onChange: (value: T) => void
}) {
  return (
    <div role="group" aria-label={label} className="-mx-4 mb-3 flex gap-2 overflow-x-auto px-4 pb-1">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={value === o.value}
          onClick={() => onChange(o.value)}
          className={`min-h-11 shrink-0 rounded-full border px-4 text-sm font-medium ${
            value === o.value ? 'border-blue-800 bg-blue-800 text-white' : 'border-slate-300 bg-white text-slate-700'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

// Approvals, Verified answers and Knowledge gaps are one area with three tabs.
export function ReviewTabs() {
  const tabs = [
    { to: '/approvals', label: 'Approvals' },
    { to: '/verified-answers', label: 'Verified answers' },
    { to: '/knowledge-gaps', label: 'Knowledge gaps' },
  ]
  return (
    <nav aria-label="Review" className="-mx-4 mb-4 flex gap-1 overflow-x-auto border-b border-slate-200 px-4">
      {tabs.map((t) => (
        <NavLink
          key={t.to}
          to={t.to}
          className={({ isActive }) =>
            `flex min-h-11 shrink-0 items-center border-b-2 px-3 text-sm font-medium ${
              isActive ? 'border-blue-800 text-blue-900' : 'border-transparent text-slate-600 hover:text-slate-900'
            }`
          }
        >
          {t.label}
        </NavLink>
      ))}
    </nav>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="rounded-xl border border-dashed border-slate-300 p-6 text-center text-slate-600">{children}</p>
}

export function Loading({ label }: { label: string }) {
  return (
    <p className="flex items-center gap-2 text-slate-500">
      <Spinner /> {label}
    </p>
  )
}

// Published documents to choose sources from (SPEC F2: a verified answer relies on them).
export function SourcePicker({ selected, onChange }: { selected: string[]; onChange: (ids: string[]) => void }) {
  const docs = useDocuments('published')
  const [filter, setFilter] = useState('')
  const toggle = (id: string) =>
    onChange(selected.includes(id) ? selected.filter((s) => s !== id) : [...selected, id])
  const shown = (docs.data ?? []).filter((d) => d.title.toLowerCase().includes(filter.trim().toLowerCase()))
  return (
    <fieldset className="flex flex-col gap-2">
      <legend className="text-sm font-medium text-slate-700">Source documents ({selected.length} chosen)</legend>
      <input
        type="search"
        aria-label="Filter documents"
        placeholder="Filter by title"
        value={filter}
        onChange={(e) => setFilter(e.target.value)}
        className="min-h-11 w-full rounded-lg border border-slate-500 bg-white px-3 text-base focus:outline-2 focus:outline-blue-700"
      />
      {docs.isPending && <Loading label="Loading documents…" />}
      {docs.isError && <Alert>{errorMessage(docs.error)}</Alert>}
      {docs.data && docs.data.length === 0 && <p className="text-sm text-slate-600">No published documents yet.</p>}
      <ul className="flex max-h-64 flex-col gap-1 overflow-y-auto">
        {shown.map((d) => (
          <li key={d.id}>
            <label className="flex min-h-11 items-center gap-3 rounded-lg px-2 hover:bg-slate-100">
              <input
                type="checkbox"
                className="size-5 shrink-0"
                checked={selected.includes(d.id)}
                onChange={() => toggle(d.id)}
              />
              <span className="min-w-0">
                <span className="break-anywhere block text-sm font-medium text-slate-800">{d.title}</span>
                <span className="block text-xs text-slate-500">
                  {formatDate(d.doc_date)}
                  {d.version > 1 && ` · version ${d.version}`}
                  {d.visibility === 'staff' && ' · staff only'}
                </span>
              </span>
            </label>
          </li>
        ))}
      </ul>
    </fieldset>
  )
}

export const QUESTION_MAX = 500
export const ANSWER_MAX = 5000

export type AnswerFormValues = { question: string; answer: string; documentIds: string[] }

// Propose, edit (new revision) or record a knowledge gap.
export function AnswerFormDialog({
  title,
  mode,
  initial,
  submitLabel,
  busy,
  error,
  note,
  onSubmit,
  onClose,
}: {
  title: string
  mode: 'answer' | 'gap'
  initial: Partial<AnswerFormValues>
  submitLabel: string
  busy: boolean
  error: unknown
  note?: ReactNode
  onSubmit: (values: AnswerFormValues) => void
  onClose: () => void
}) {
  const [question, setQuestion] = useState(initial.question ?? '')
  const [answer, setAnswer] = useState(initial.answer ?? '')
  const [documentIds, setDocumentIds] = useState<string[]>(initial.documentIds ?? [])
  const gap = mode === 'gap'
  const problem = !question.trim()
    ? 'Type the question.'
    : question.trim().length > QUESTION_MAX || answer.trim().length > ANSWER_MAX
      ? 'Too long.'
      : !gap && !answer.trim()
        ? 'Type the answer.'
        : !gap && documentIds.length === 0
          ? 'Choose at least one source document.'
          : null
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!problem) onSubmit({ question: question.trim(), answer: answer.trim(), documentIds })
  }
  return (
    <Dialog title={title} onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        {note}
        <TextArea
          label="Question"
          rows={2}
          max={QUESTION_MAX}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          hint="Write it the way students ask it. Remove names and numbers; other students will see this question."
        />
        <TextArea
          label={gap ? 'Note (optional)' : 'Answer'}
          max={ANSWER_MAX}
          value={answer}
          onChange={(e) => setAnswer(e.target.value)}
          hint={gap ? 'What is missing from the documents?' : 'Only what the chosen documents say.'}
        />
        {!gap && <SourcePicker selected={documentIds} onChange={setDocumentIds} />}
        {error != null && <Alert>{errorMessage(error)}</Alert>}
        {problem && <p className="text-sm text-slate-600">{problem}</p>}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={busy} disabled={!!problem}>
            {submitLabel}
          </Button>
        </div>
      </form>
    </Dialog>
  )
}

// One verified answer (or gap) with who proposed and approved it, and its sources.
export function VerifiedCard({ item, children }: { item: Verified; children?: ReactNode }) {
  return (
    <article
      aria-label={item.question}
      className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-white p-4"
    >
      <div className="flex flex-wrap items-center gap-2">
        {item.is_knowledge_gap ? (
          <Badge tone="purple">Knowledge gap</Badge>
        ) : (
          <Badge tone={VERIFIED_TONE[item.status]}>{VERIFIED_LABEL[item.status]}</Badge>
        )}
        {item.revision > 1 && <Badge>Revision {item.revision}</Badge>}
      </div>
      <h2 className="font-semibold text-slate-900">{item.question}</h2>
      {item.answer && <p className="whitespace-pre-wrap break-words text-slate-800">{item.answer}</p>}
      {item.review_reason && item.status === 'needs_review' && (
        <Alert kind="warning">{item.review_reason}</Alert>
      )}
      {item.sources.length > 0 && (
        <div>
          <p className="text-sm font-medium text-slate-700">Sources</p>
          <ul className="text-sm text-slate-700">
            {item.sources.map((s) => (
              <li key={s.document_id}>
                {s.title} · {formatDate(s.doc_date)}
                {s.version > 1 && ` · version ${s.version}`}
                {s.status !== 'published' && (
                  <span className="text-amber-800">
                    {' '}
                    ({s.status}
                    {s.published_version_id ? '; approving moves it to the published version' : ''})
                  </span>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}
      <p className="text-sm text-slate-500">
        Proposed by {item.proposed_by_email ?? 'Deleted user'} · {formatWhen(item.created_at)}
        {item.approved_by_email && item.status === 'approved' && ` · approved by ${item.approved_by_email}`}
        {item.rejected_by_email && item.status === 'rejected' && ` · rejected by ${item.rejected_by_email}`}
      </p>
      {item.reject_reason && item.status === 'rejected' && (
        <p className="text-sm text-red-800">Reason: {item.reject_reason}</p>
      )}
      {children && <div className="flex flex-wrap gap-2 pt-1">{children}</div>}
    </article>
  )
}
