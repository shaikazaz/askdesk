// One answer in the chat: the text with its source chips, the sources as cards, and what to do
// next. Failed, stopped and hidden answers have their own short form with one button.
import { Check, ChevronRight, Copy } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Alert, Badge, Button, Spinner } from '../components/ui'
import { formatWhen } from '../components/format'
import { AnswerMarkdown } from './AnswerMarkdown'
import { type Citation, type Suggestion, type VerifiedSource, displayTitle, shownNumber } from './ask'
import { FeedbackBar } from './Feedback'
import type { AssistantMessage } from './messages'
import { OCR_NOTE, formatDate, freshnessNote, placeLabel } from './SourceViewer'

type Actions = {
  busy: boolean
  onRetry: () => void
  onSearchInstead: () => void
  onOpen: (citation: Citation, answer: string) => void
}

function Badges({ message: m }: { message: AssistantMessage }) {
  const badges = [
    m.answerType === 'verified' && <Badge key="v" tone="green">Verified answer</Badge>,
    m.partial && <Badge key="p" tone="amber">Partial answer</Badge>,
    m.answerType === 'not_found' && <Badge key="n" tone="amber">Not found</Badge>,
    m.answerType === 'clarify' && <Badge key="c" tone="blue">Please say a bit more</Badge>,
    m.citations.some((c) => c.is_ocr) && <Badge key="o" tone="amber">{OCR_NOTE}</Badge>,
    m.verifiedOnly && <Badge key="d" tone="slate">Today: verified answers only</Badge>,
    m.backup && m.answerType === 'answer' && (
      <Badge key="b" tone="amber">Backup AI answered: please check the source</Badge>
    ),
  ].filter(Boolean)
  return badges.length ? <div className="flex flex-wrap gap-1">{badges}</div> : null
}

// 9D ST7: "From AY 2025-26" only on documents of an earlier academic year (July to June)
function olderYear(label: string | null | undefined): boolean {
  if (!label) return false
  const now = new Date()
  const start = now.getMonth() >= 6 ? now.getFullYear() : now.getFullYear() - 1
  return Number(label.slice(3, 7)) < start
}

const CARD =
  'flex min-h-11 w-full items-center gap-3 rounded-lg border border-ink-200 bg-ink-50 px-3 py-2 text-left transition-colors hover:border-seal-300 hover:bg-seal-50 focus-visible:outline-2 focus-visible:outline-seal-700'

export function Sources({ citations, onOpen }: { citations: Citation[]; onOpen: (c: Citation) => void }) {
  if (!citations.length) return null
  return (
    <section aria-label="Sources" className="flex flex-col gap-2">
      <h2 className="font-sans text-sm font-medium text-ink-700">Sources</h2>
      <ul className="flex flex-col gap-2">
        {[...citations]
          .sort((a, b) => shownNumber(a) - shownNumber(b))
          .map((c) => (
            <li key={c.n}>
              <button type="button" onClick={() => onOpen(c)} className={CARD}>
                <span className="flex size-6 shrink-0 items-center justify-center self-start rounded border border-seal-700 text-sm font-medium text-seal-800">
                  <span className="sr-only">Source </span>
                  {shownNumber(c)}
                </span>
                <span className="break-anywhere min-w-0 flex-1">
                  <span className="block font-serif text-base leading-snug text-ink-900">{displayTitle(c.title)}</span>
                  <span className="block text-sm text-ink-600">
                    {formatDate(c.doc_date)}
                    {placeLabel(c) && `, ${placeLabel(c).replace(/^Page/, 'page')}`}
                  </span>
                  {c.applies_to && <span className="block text-sm font-medium text-seal-800">{c.applies_to}</span>}
                  {olderYear(c.academic_year) && (
                    <span className="mt-1 inline-block rounded border border-ink-500 px-1 text-sm text-ink-700">
                      From {c.academic_year}
                    </span>
                  )}
                  {freshnessNote(c) && (
                    <span className="block text-sm font-medium text-warn-800">{freshnessNote(c)}</span>
                  )}
                </span>
                <ChevronRight aria-hidden="true" size={16} strokeWidth={1.75} className="shrink-0 text-ink-500" />
              </button>
            </li>
          ))}
      </ul>
    </section>
  )
}

function VerifiedSources({ sources }: { sources: VerifiedSource[] }) {
  if (!sources.length) return null
  return (
    <div className="text-sm text-ink-700">
      <p className="mb-1 font-medium">Checked against</p>
      <ul>
        {sources.map((s) => (
          <li key={s.document_id}>
            {displayTitle(s.title)}, {formatDate(s.doc_date)}
          </li>
        ))}
      </ul>
    </div>
  )
}

// SPEC D12: not a dead end. Each closest document opens in the source viewer.
function ClosestDocuments({ suggestions, onOpen }: { suggestions: Suggestion[]; onOpen: (c: Citation) => void }) {
  if (!suggestions.length) return null
  return (
    <section aria-label="Closest documents" className="flex flex-col gap-2">
      <h2 className="font-sans text-sm font-medium text-ink-700">Closest documents</h2>
      <ul className="flex flex-col gap-2">
        {suggestions.map((s, i) => (
          <li key={s.chunk_id}>
            <button
              type="button"
              onClick={() => onOpen({ ...s, n: i + 1, marker: `D${i + 1}`, section: null, is_ocr: false })}
              className={CARD}
            >
              <span className="break-anywhere min-w-0 flex-1">
                <span className="block font-serif text-base leading-snug text-ink-900">{displayTitle(s.title)}</span>
                {s.doc_date && <span className="block text-sm text-ink-600">{formatDate(s.doc_date)}</span>}
              </span>
              <ChevronRight aria-hidden="true" size={16} strokeWidth={1.75} className="shrink-0 text-ink-500" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

// The streamed draft; only the newest piece fades in. Markers read "[Source 1]" until the
// checked answer replaces the draft with real chips.
const draftText = (t: string) => t.replace(/\[S(\d{1,2})\]/g, '[Source $1]')
function StreamingDraft({ stable, text }: { stable: string; text: string }) {
  const all = draftText(text)
  const head = draftText(stable)
  const kept = all.startsWith(head) ? head : ''
  return (
    <div className="text-ink-600">
      <p className="mb-1 flex items-center gap-2 text-sm">
        <Spinner /> Writing, then checking the sources…
      </p>
      <p className="max-w-[68ch] whitespace-pre-wrap font-serif text-base leading-relaxed">
        {kept}
        <span key={text.length} className="animate-fade-in">
          {all.slice(kept.length)}
        </span>
      </p>
    </div>
  )
}

const indiaDay = (iso: string) => new Date(iso).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })

// 9D ST8 + ST9: when it was answered, and a copy with its sources and that date
function CopyAnswer({ message, answeredAt }: { message: AssistantMessage; answeredAt: string }) {
  const [copied, setCopied] = useState(false)
  const day = formatDate(indiaDay(answeredAt))
  const copy = async () => {
    const shownOf = new Map(message.citations.map((c) => [c.n, shownNumber(c)]))
    const body = message.text.replace(/\[S(\d{1,2})\]/g, (_, n: string) => `[Source ${shownOf.get(Number(n)) ?? n}]`)
    const sources = [...message.citations]
      .sort((a, b) => shownNumber(a) - shownNumber(b))
      .map((c) => `Source ${shownNumber(c)}: ${displayTitle(c.title)}, ${formatDate(c.doc_date)}${c.page ? `, page ${c.page}` : ''}`)
    const text = [body, sources.length ? `Sources:\n${sources.join('\n')}` : '', `Answered ${day} by AskDesk`]
    try {
      await navigator.clipboard.writeText(text.filter(Boolean).join('\n\n'))
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }
  const Icon = copied ? Check : Copy
  return (
    <>
      <span className="mr-auto">Answered {day}</span>
      <Button variant="ghost" className="px-2 text-sm" onClick={() => void copy()}>
        <Icon aria-hidden="true" size={16} strokeWidth={1.75} />
        {copied ? 'Copied' : 'Copy answer'}
      </Button>
    </>
  )
}

function OneButton({ label, busy, onClick, children }: { label: string; busy: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-3">
      {children}
      <Button variant="secondary" disabled={busy} onClick={onClick}>
        {label}
      </Button>
    </div>
  )
}

function Body({ message: m, busy, onRetry, onSearchInstead, onOpen }: { message: AssistantMessage } & Actions) {
  if (m.answerType === 'stopped') {
    return (
      <OneButton label="Ask again" busy={busy} onClick={onRetry}>
        <p className="text-ink-700">You stopped this answer.</p>
      </OneButton>
    )
  }
  if (m.answerType === 'error') {
    return (
      <OneButton label="Try again" busy={busy} onClick={onRetry}>
        <Alert>
          {m.text}
          {m.retryAt && <> The AI service has room again from about {formatWhen(m.retryAt)}.</>}
        </Alert>
      </OneButton>
    )
  }
  if (m.withheld) {
    return (
      <OneButton label="Ask again" busy={busy} onClick={onRetry}>
        <p className="text-ink-700">
          This old answer is hidden: a document it used was replaced or is no longer published.
        </p>
      </OneButton>
    )
  }
  if (m.streaming) {
    if (m.text) return <StreamingDraft stable={m.stable ?? ''} text={m.text} />
    return (
      <p className="flex items-center gap-2 text-ink-600">
        <Spinner /> Searching the documents…
      </p>
    )
  }
  return (
    <>
      <AnswerMarkdown text={m.text} citations={m.citations} onOpen={(c) => onOpen(c, m.text)} />
      {!!m.removed && (
        <p className="text-sm text-ink-600">
          {m.removed === 1 ? '1 sentence removed' : `${m.removed} sentences removed`}: its source didn&apos;t support
          it.
        </p>
      )}
      <Sources citations={m.citations} onOpen={(c) => onOpen(c, m.text)} />
      {m.answerType === 'verified' && <VerifiedSources sources={m.verifiedSources ?? []} />}
      <ClosestDocuments suggestions={m.suggestions ?? []} onOpen={(c) => onOpen(c, '')} />
      {m.answerType === 'verified' && !m.notMine && (
        <Button variant="secondary" className="self-start" onClick={onSearchInstead} disabled={busy}>
          Search the documents instead
        </Button>
      )}
      {m.answeredAt && (
        <div className="flex flex-wrap items-center gap-1 border-t border-ink-200 pt-1 text-sm text-ink-600">
          <CopyAnswer message={m} answeredAt={m.answeredAt} />
          {m.messageId && <FeedbackBar messageId={m.messageId} />}
        </div>
      )}
    </>
  )
}

export function AnswerCard({ message: m, ...actions }: { message: AssistantMessage } & Actions) {
  return (
    <article
      aria-busy={m.streaming}
      aria-label="Answer"
      className="break-anywhere flex flex-col gap-3 rounded-lg border border-ink-200 bg-white p-4 sm:p-5"
    >
      {m.standalone && <p className="text-sm text-ink-600">Answering: &ldquo;{m.standalone}&rdquo;</p>}
      <Badges message={m} />
      {m.answerType === 'verified' && m.verifiedQuestion && (
        <p className="text-sm text-ok-800">
          Verified answer to: &ldquo;{m.verifiedQuestion}&rdquo;
          {m.verifiedOn && <>, Verified on {formatDate(m.verifiedOn)}</>}
        </p>
      )}
      <Body message={m} {...actions} />
    </article>
  )
}
