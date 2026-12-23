// Chat (SPEC K1): streaming answers with [S#] chips, a source viewer, badges and example
// questions. The text streamed as tokens is only a preview: when `done` arrives, its
// `content` replaces it, because the server's grounding check may drop sentences after
// streaming them (Prompt 5).
// SPEC F1: "Ask a coordinator" under a not-found answer (the server attaches the question
// and the documents tried) and in the header. SPEC F3: a verified answer says which
// question it answers; "Not my question" asks again with normal search. SPEC G1: thumbs
// up / down under every answer; a thumbs-down asks why and offers "Ask a coordinator".
import { type FormEvent, type KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { Check, Copy } from 'lucide-react'
import { Link } from 'react-router'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError, api, errorMessage, unwrap } from '../api/client'
import { chatStorageKey, isStaff, useMe } from '../auth/session'
import { AnswerMarkdown } from '../chat/AnswerMarkdown'
import { type AnswerType, type Citation, type Suggestion, type VerifiedSource, askStream, displayTitle, shownNumber } from '../chat/ask'
import { useOpenPastChat, usePastChats } from '../chat/pastChats'
import { EscalateDialog } from '../chat/EscalateDialog'
import { FeedbackBar } from '../chat/Feedback'
import { type PersonalKind, personalDataKinds, rollPattern } from '../chat/personalData'
import { OCR_NOTE, SourceViewer, formatDate, freshnessNote, placeLabel } from '../chat/SourceViewer'
import { Alert, Badge, Button, Spinner } from '../components/ui'
import { useLibrary } from './Library'
import { ProfileBar } from '../profile/Profile'

export const MAX_QUESTION = 500
export const DEFAULT_EXAMPLES = [
  'When do the end-semester exams start?',
  'What is the minimum attendance required?',
  'How do I apply for on-duty leave?',
]
const STOPPED = 'The answer stopped halfway. Please ask again.'

type UserMessage = { id: string; role: 'user'; text: string }
type AssistantMessage = {
  id: string
  role: 'assistant'
  asked: string // the question this answers
  messageId?: string // the server's id, for "Ask a coordinator"
  text: string
  streaming: boolean
  citations: Citation[]
  answerType?: AnswerType
  verifiedQuestion?: string | null
  verifiedOn?: string | null
  verifiedSources?: VerifiedSource[]
  notMine?: boolean // "Not my question" was pressed
  verifiedOnly?: boolean
  suggestions?: Suggestion[] // SPEC D12: closest documents
  offerCoordinator?: boolean // 9G G-E2: a close-call refusal
  standalone?: string | null // 9C C5: the follow-up as AskDesk understood it
  backup?: boolean // 9C C7: the backup AI answered
  removed?: number // 9D ST2: sentences the source check removed
  stable?: string // 9D motion: the streamed text before the newest chunk
  answeredAt?: string // 9D ST8
  partial?: boolean // D83: a part of the question has no answer
  withheld?: boolean // D84: an old answer whose source may not be read any more
}
type Message = UserMessage | AssistantMessage

let nextId = 0
const newId = () => `m${++nextId}`

function AnswerBadges({ message }: { message: AssistantMessage }) {
  const ocr = message.citations.some((c) => c.is_ocr)
  return (
    <div className="flex flex-wrap gap-1">
      {message.answerType === 'verified' && <Badge tone="green">Verified answer</Badge>}
      {message.partial && <Badge tone="amber">Partial answer</Badge>}
      {message.answerType === 'not_found' && <Badge tone="amber">Not found</Badge>}
      {message.answerType === 'clarify' && <Badge tone="blue">Please say a bit more</Badge>}
      {ocr && <Badge tone="amber">{OCR_NOTE}</Badge>}
      {message.verifiedOnly && <Badge tone="slate">Today: verified answers only</Badge>}
      {message.backup && message.answerType === 'answer' && (
        <Badge tone="amber">Backup AI answered: please check the source</Badge>
      )}
    </div>
  )
}

// SPEC D12: not a dead end. Each closest document opens in the source viewer.
function ClosestDocuments({ suggestions, onOpen }: { suggestions: Suggestion[]; onOpen: (c: Citation) => void }) {
  if (!suggestions.length) return null
  return (
    <section aria-label="Closest documents" className="flex flex-col gap-1 border-t border-ink-200 pt-2">
      <p className="text-sm font-medium text-ink-700">Closest documents</p>
      <ul className="flex flex-col gap-1">
        {suggestions.map((s, i) => (
          <li key={s.chunk_id}>
            <button
              type="button"
              onClick={() =>
                onOpen({
                  n: i + 1,
                  marker: `D${i + 1}`,
                  chunk_id: s.chunk_id,
                  document_id: s.document_id,
                  title: s.title,
                  doc_date: s.doc_date,
                  page: s.page,
                  section: null,
                  is_ocr: false,
                })
              }
              className="flex min-h-11 w-full items-center rounded-lg px-3 text-left text-base text-seal-800 underline-offset-2 hover:bg-seal-50 hover:underline focus-visible:outline-2 focus-visible:outline-seal-700"
            >
              {displayTitle(s.title)}
              {s.doc_date && <span className="ml-1 text-sm text-ink-500">· {formatDate(s.doc_date)}</span>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

export function SourcesList({ citations, onOpen }: { citations: Citation[]; onOpen: (c: Citation) => void }) {
  if (!citations.length) return null
  return (
    <div className="mt-2 border-t border-ink-200 pt-2">
      <p className="mb-1 text-sm font-medium text-ink-700">Sources</p>
      <ul className="flex flex-col gap-1">
        {[...citations].sort((a, b) => shownNumber(a) - shownNumber(b)).map((c) => (
          <li key={c.n}>
            <button
              type="button"
              onClick={() => onOpen(c)}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 py-1 text-left text-sm hover:bg-ink-100 focus-visible:outline-2 focus-visible:outline-seal-700"
            >
              <span className="shrink-0 rounded border border-seal-700 px-2 text-sm font-medium text-seal-800">
                Source {shownNumber(c)}
              </span>
              <span className="break-anywhere min-w-0 border-l-2 border-seal-700 pl-2">
                <span className="block font-serif text-base text-ink-900">{displayTitle(c.title)}</span>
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
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}

function VerifiedSources({ sources }: { sources: VerifiedSource[] }) {
  if (!sources.length) return null
  return (
    <div className="border-t border-ink-200 pt-2">
      <p className="mb-1 text-sm font-medium text-ink-700">Checked against</p>
      <ul className="text-sm text-ink-700">
        {sources.map((s) => (
          <li key={s.document_id}>
            {displayTitle(s.title)}, {formatDate(s.doc_date)}
          </li>
        ))}
      </ul>
    </div>
  )
}

// 9C2 ST5: the chat survives a page refresh (phones reload tabs often). It is kept per tab in
// sessionStorage (gone when the tab closes), per user, at most the last 40 messages, and is
// cleared on logout (clearSavedChats in auth/session).
const MAX_SAVED = 40
type SavedChat = { conversationId: string | null; messages: Message[] }

function loadChat(userId: string | undefined): SavedChat {
  if (!userId) return { conversationId: null, messages: [] }
  try {
    const raw = sessionStorage.getItem(chatStorageKey(userId))
    const saved = raw ? (JSON.parse(raw) as SavedChat) : null
    if (saved && Array.isArray(saved.messages)) {
      for (const m of saved.messages) {
        const n = Number(m.id.slice(1))
        if (n > nextId) nextId = n // new ids must not repeat restored ones
      }
      return { conversationId: saved.conversationId ?? null, messages: saved.messages }
    }
  } catch {
    // a damaged entry: start fresh
  }
  return { conversationId: null, messages: [] }
}

// 9D: "What's new": the newest documents this user can see (GET /whats-new: the D13 catalog
// through the permission filter), so a student sees a new circular without asking first.
function WhatsNew() {
  const latest = useQuery({
    queryKey: ['whats-new'],
    queryFn: () => unwrap(api.GET('/whats-new')),
    staleTime: 5 * 60_000,
    retry: false,
  })
  if (!latest.data?.length) return null
  return (
    <section aria-labelledby="whats-new" className="mt-2 flex flex-col gap-2 border-t border-ink-300 pt-3">
      <h2 id="whats-new" className="text-xl text-ink-900">
        What&apos;s new
      </h2>
      <ul className="flex flex-col gap-1">
        {latest.data.map((d) => (
          <HomeRow key={d.document_id} to={`/library/${d.document_id}`} title={displayTitle(d.title)} date={d.doc_date} />
        ))}
      </ul>
    </section>
  )
}

function HomeRow({ to, title, date }: { to: string; title: string; date: string | null }) {
  return (
    <li className="border-b border-ink-200">
      <Link
        to={to}
        className="break-anywhere flex min-h-11 flex-wrap items-center justify-between gap-x-3 py-1 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-seal-700"
      >
        <span className="font-serif text-base text-ink-900">{title}</span>
        <span className="text-sm text-ink-600">{formatDate(date)}</span>
      </Link>
    </li>
  )
}

// D84: the documents answers used most in the last 90 days
function ReadOften() {
  const popular = useLibrary({ sort: 'popular', limit: 3 })
  if (!popular.data?.items.length) return null
  return (
    <section aria-labelledby="read-often" className="mt-2 flex flex-col gap-2 border-t border-ink-300 pt-3">
      <h2 id="read-often" className="text-xl text-ink-900">
        Used most often
      </h2>
      <ul className="flex flex-col gap-1">
        {popular.data.items.map((d) => (
          <HomeRow key={d.id} to={`/library/${d.id}`} title={displayTitle(d.title)} date={d.doc_date} />
        ))}
      </ul>
    </section>
  )
}

// D84: the last three chats, to go on where you stopped
function RecentChats({ onOpen, busy }: { onOpen: (id: string) => void; busy: boolean }) {
  const chats = usePastChats('', 3)
  if (!chats.data?.length) return null
  return (
    <section aria-labelledby="recent" className="mt-2 flex flex-col gap-2 border-t border-ink-300 pt-3">
      <h2 id="recent" className="text-xl text-ink-900">
        Your last chats
      </h2>
      <ul className="flex flex-col gap-1">
        {chats.data.map((c) => (
          <li key={c.id} className="border-b border-ink-200">
            <button
              type="button"
              disabled={busy}
              onClick={() => onOpen(c.id)}
              className="break-anywhere min-h-11 w-full py-1 text-left text-base text-ink-900 underline-offset-2 hover:underline focus-visible:outline-2 focus-visible:outline-seal-700"
            >
              {c.title}
            </button>
          </li>
        ))}
      </ul>
      <Link to="/past-chats" className="inline-flex min-h-11 items-center self-start text-seal-800 underline">
        All past chats
      </Link>
    </section>
  )
}

// 9D motion: the streamed draft; only the newest chunk fades in (no typing dots). Markers
// read "[Source 1]" until the checked answer replaces the draft with real chips.
const draftText = (t: string) => t.replace(/\[S(\d{1,2})\]/g, '[Source $1]')
function StreamingDraft({ stable, text }: { stable: string; text: string }) {
  const all = draftText(text)
  const head = draftText(stable)
  const kept = all.startsWith(head) ? head : ''
  return (
    <p className="max-w-[68ch] whitespace-pre-wrap font-serif text-base leading-relaxed">
      {kept}
      <span key={text.length} className="animate-fade-in">
        {all.slice(kept.length)}
      </span>
    </p>
  )
}

// 9D ST7: "From AY 2025-26" only on documents of an earlier academic year (July to June)
function olderYear(label: string | null | undefined): boolean {
  if (!label) return false
  const now = new Date()
  const start = now.getMonth() >= 6 ? now.getFullYear() : now.getFullYear() - 1
  return Number(label.slice(3, 7)) < start
}

// 9D ST8 + ST9: when it was answered, and a copy with its sources and that date
function AnsweredLine({ message }: { message: AssistantMessage }) {
  const [copied, setCopied] = useState(false)
  const day = new Date(message.answeredAt ?? Date.now()).toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
  const copy = async () => {
    const sorted = [...message.citations].sort((a, b) => shownNumber(a) - shownNumber(b))
    const sources = sorted.map(
      (c) => `Source ${shownNumber(c)}: ${displayTitle(c.title)}, ${formatDate(c.doc_date)}${c.page ? `, page ${c.page}` : ''}`,
    )
    const shownOf = new Map(message.citations.map((c) => [c.n, shownNumber(c)]))
    const body = message.text.replace(/\[S(\d{1,2})\]/g, (_, n: string) => `[Source ${shownOf.get(Number(n)) ?? n}]`)
    const text = [body, sources.length ? `Sources:\n${sources.join('\n')}` : '', `Answered ${formatDate(day)} by AskDesk`]
      .filter(Boolean)
      .join('\n\n')
    try {
      await navigator.clipboard.writeText(text)
      setCopied(true)
    } catch {
      setCopied(false)
    }
  }
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-ink-600">
      <span>Answered {formatDate(day)}</span>
      <Button variant="ghost" className="min-h-11 px-2 text-sm" onClick={() => void copy()}>
        {copied ? (
          <Check aria-hidden="true" size={16} strokeWidth={1.75} className="animate-fade-in" />
        ) : (
          <Copy aria-hidden="true" size={16} strokeWidth={1.75} />
        )}
        {copied ? 'Copied' : 'Copy answer'}
      </Button>
    </div>
  )
}

export function ChatPage() {
  const { data: me } = useMe()
  const [restored] = useState(() => loadChat(me?.id))
  const [messages, setMessages] = useState<Message[]>(restored.messages)
  const [question, setQuestion] = useState('')
  const [conversationId, setConversationId] = useState<string | null>(restored.conversationId)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [previewDrafts, setPreviewDrafts] = useState(false)
  const [left, setLeft] = useState<{ left: number; limit: number } | null>(null) // 9C2 ST10
  const queryClient = useQueryClient()
  // D84: a past chat is put where this page looks for its own chat, then read from there
  const past = useOpenPastChat(me?.id, () => {
    const chat = loadChat(me?.id)
    setMessages(chat.messages)
    setConversationId(chat.conversationId)
  })
  const [open, setOpen] = useState<Citation | null>(null)
  const [openFrom, setOpenFrom] = useState('') // 9D ST6: the answer, to highlight its sentence
  const openSource = (c: Citation, answer: string) => {
    setOpenFrom(answer)
    setOpen(c)
  }
  const [escalating, setEscalating] = useState<{ messageId?: string; question?: string } | null>(null)
  // SPEC I4: a gentle warning before a question that looks like personal information.
  const [personal, setPersonal] = useState<PersonalKind[] | null>(null)
  const roll = useMemo(() => rollPattern(me?.workspace.roll_number_pattern), [me?.workspace.roll_number_pattern])
  const abort = useRef<AbortController | null>(null)
  const bottom = useRef<HTMLDivElement>(null)
  const staff = isStaff(me)
  const canEscalate = !!me && !me.is_guest // guests have no email to answer to
  const workspaceExamples = me?.workspace.example_questions ?? []
  const examples = workspaceExamples.length ? workspaceExamples : DEFAULT_EXAMPLES

  useEffect(() => () => abort.current?.abort(), [])
  useEffect(() => {
    if (!me?.id || messages.some((m) => m.role === 'assistant' && m.streaming)) return
    const saved: SavedChat = { conversationId, messages: messages.slice(-MAX_SAVED) }
    try {
      sessionStorage.setItem(chatStorageKey(me.id), JSON.stringify(saved))
    } catch {
      // storage full or blocked: the chat still works, it just won't survive a reload
    }
  }, [me?.id, messages, conversationId])
  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: 'end' })
  }, [messages])

  const update = (id: string, change: (m: AssistantMessage) => AssistantMessage) =>
    setMessages((all) => all.map((m) => (m.id === id && m.role === 'assistant' ? change(m) : m)))

  async function ask(text: string, { skipVerified = false, instead }: { skipVerified?: boolean; instead?: string } = {}) {
    const clean = text.trim()
    if (!clean || busy) return
    if (clean.length > MAX_QUESTION) return
    const answerId = newId()
    const answer: AssistantMessage = { id: answerId, role: 'assistant', asked: clean, text: '', streaming: true, citations: [] }
    // "Not my question" answers the same question again: no second question bubble.
    // D84: "Try again" and "Ask again" put the new answer in the place of the old one.
    setMessages((all) => [
      ...all.filter((m) => m.id !== instead),
      ...(skipVerified || instead ? [] : [{ id: newId(), role: 'user' as const, text: clean }]),
      answer,
    ])
    if (!skipVerified && !instead) setQuestion('')
    setBusy(true)
    setStatus('Answering…')
    const controller = new AbortController()
    abort.current = controller
    let finished = false
    try {
      const body = {
        question: clean,
        conversation_id: conversationId,
        preview_drafts: staff && previewDrafts,
        skip_verified: skipVerified,
      }
      for await (const event of askStream(body, controller.signal)) {
        if (event.type === 'meta') {
          setConversationId(event.data.conversation_id)
          const { remaining_today: remaining, daily_limit: limit } = event.data
          if (remaining != null && limit != null) setLeft({ left: remaining, limit })
          const standalone = event.data.standalone_question
          const rewritten = standalone && standalone.trim().toLowerCase() !== clean.trim().toLowerCase()
          update(answerId, (m) => ({
            ...m,
            verifiedOnly: event.data.mode === 'verified_only',
            standalone: rewritten ? standalone : null,
          }))
        } else if (event.type === 'token') {
          update(answerId, (m) => ({ ...m, stable: m.text, text: m.text + event.data.text }))
        } else if (event.type === 'citation') {
          const cite = event.data
          update(answerId, (m) =>
            m.citations.some((c) => c.n === cite.n) ? m : { ...m, citations: [...m.citations, cite] },
          )
        } else if (event.type === 'done') {
          finished = true
          const done = event.data
          update(answerId, (m) => ({
            ...m,
            text: done.content, // the checked final text replaces the streamed preview
            messageId: done.message_id,
            citations: done.citations,
            answerType: done.answer_type,
            verifiedQuestion: done.verified?.question ?? null,
            verifiedOn: done.verified?.verified_on ?? null,
            verifiedSources: done.verified?.sources ?? [],
            suggestions: done.suggestions ?? [],
            partial: done.partial === true,
            offerCoordinator: done.offer_coordinator === true,
            backup: done.backup_provider === true,
            removed: (done.checks?.dropped_uncited ?? 0) + (done.checks?.dropped_ungrounded ?? 0),
            answeredAt: new Date().toISOString(),
            streaming: false,
          }))
        } else if (event.type === 'error') {
          finished = true
          const err = event.data
          update(answerId, (m) => ({
            ...m,
            text: err.message,
            messageId: err.message_id,
            citations: err.citations ?? [],
            answerType: 'error',
            streaming: false,
          }))
        }
      }
      if (!finished) update(answerId, (m) => ({ ...m, text: STOPPED, answerType: 'error', streaming: false }))
      setStatus('Answer ready.')
    } catch (error) {
      if (controller.signal.aborted) return
      const message = error instanceof ApiError ? error.message : STOPPED
      update(answerId, (m) => ({ ...m, text: message, answerType: 'error', citations: [], streaming: false }))
      setStatus('')
    } finally {
      if (abort.current === controller) abort.current = null
      setBusy(false)
      void queryClient.invalidateQueries({ queryKey: ['conversations'] })
    }
  }

  // Typed questions are checked first; "Send anyway" skips the check for this text.
  const send = (force = false) => {
    const kinds = force ? [] : personalDataKinds(question, roll)
    if (kinds.length) {
      setPersonal(kinds)
      return
    }
    setPersonal(null)
    void ask(question)
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    send()
  }
  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      send()
    }
  }
  const newChat = () => {
    setMessages([])
    setConversationId(null)
    setStatus('')
  }
  const tooLong = question.trim().length > MAX_QUESTION
  const notMine = (m: AssistantMessage) => {
    update(m.id, (x) => ({ ...x, notMine: true }))
    void ask(m.asked, { skipVerified: true })
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col">
      <div className="flex items-center justify-between gap-2 px-4 pt-4">
        <h1 className="text-3xl text-ink-900">Ask</h1>
        <div className="flex flex-wrap justify-end gap-2">
          {canEscalate && (
            <Button variant="ghost" onClick={() => setEscalating({})}>
              Ask a coordinator
            </Button>
          )}
          {messages.length > 0 && (
            <Button variant="secondary" onClick={newChat} disabled={busy}>
              New chat
            </Button>
          )}
        </div>
      </div>
      {me && me.role === 'member' && (
        <div className="px-4 pt-2">
          <ProfileBar me={me} />
        </div>
      )}
      <p className="sr-only" role="status">
        {status}
      </p>

      <section aria-label="Conversation" className="flex flex-1 flex-col gap-4 px-4 py-4">
        {messages.length === 0 && (
          <div className="flex flex-col gap-3">
            <p className="text-ink-600">
              Ask about rules, dates and notices. Every answer shows the documents it comes from.
            </p>
            <p className="text-sm font-medium text-ink-700">
              {me?.workspace.is_demo
                ? 'Try these. Each shows a different feature, and they answer at once:' // 9E E4
                : 'Try one of these:'}
            </p>
            <ul className="flex flex-col gap-2">
              {examples.map((example) => (
                <li key={example}>
                  <button
                    type="button"
                    onClick={() => void ask(example)}
                    disabled={busy}
                    className="min-h-11 w-full rounded-lg border border-ink-300 bg-white px-4 py-2 text-left text-base text-ink-800 transition-colors hover:bg-seal-50 focus-visible:outline-2 focus-visible:outline-seal-700"
                  >
                    {example}
                  </button>
                </li>
              ))}
            </ul>
            {past.isError && <Alert>{errorMessage(past.error)}</Alert>}
            <div className="grid gap-x-8 gap-y-2 md:grid-cols-2">
              <RecentChats busy={past.isPending} onOpen={(id) => past.mutate(id)} />
              <WhatsNew />
              <ReadOften />
            </div>
          </div>
        )}

        {messages.map((m) =>
          m.role === 'user' ? (
            <div key={m.id} className="ml-8 self-end rounded-lg rounded-br bg-ink-900 px-4 py-2 text-ink-50 sm:ml-24">
              <span className="sr-only">You asked: </span>
              <p className="whitespace-pre-wrap break-words">{m.text}</p>
            </div>
          ) : (
            <article
              key={m.id}
              aria-busy={m.streaming}
              aria-label="Answer"
              className="break-anywhere mr-2 flex flex-col gap-2 rounded-lg rounded-bl border border-ink-300 bg-white px-4 py-3 sm:mr-16"
            >
              {m.standalone && <p className="text-sm text-ink-600">Answering: &ldquo;{m.standalone}&rdquo;</p>}
              <AnswerBadges message={m} />
              {m.answerType === 'verified' && m.verifiedQuestion && (
                <p className="text-sm text-ok-800">
                  Verified answer to: &ldquo;{m.verifiedQuestion}&rdquo;
                  {m.verifiedOn && <>, Verified on {formatDate(m.verifiedOn)}</>}
                </p>
              )}
              {m.answerType === 'error' ? (
                <div className="flex flex-col items-start gap-2">
                  <Alert>{m.text}</Alert>
                  <Button variant="secondary" disabled={busy} onClick={() => void ask(m.asked, { instead: m.id })}>
                    Try again
                  </Button>
                </div>
              ) : m.withheld ? (
                <div className="flex flex-col items-start gap-2">
                  <p className="text-ink-700">
                    This old answer is hidden: a document it used was replaced or is no longer published.
                  </p>
                  <Button variant="secondary" disabled={busy} onClick={() => void ask(m.asked, { instead: m.id })}>
                    Ask again
                  </Button>
                </div>
              ) : m.text ? (
                // 9D ST2: while it streams the text is a grey draft; the checked text replaces it
                m.streaming ? (
                  <div className="text-ink-500">
                    <p className="mb-1 flex items-center gap-2 text-sm text-ink-600">
                      <Spinner /> Checking sources…
                    </p>
                    <StreamingDraft stable={m.stable ?? ''} text={m.text} />
                  </div>
                ) : (
                  <AnswerMarkdown text={m.text} citations={m.citations} onOpen={(c) => openSource(c, m.text)} />
                )
              ) : (
                <p className="flex items-center gap-2 text-ink-500">
                  <Spinner /> Searching the documents…
                </p>
              )}
              {!m.streaming && !!m.removed && (
                <p className="text-sm text-ink-600">
                  {m.removed === 1 ? '1 sentence removed' : `${m.removed} sentences removed`}: its source didn&apos;t
                  support it.
                </p>
              )}
              {!m.streaming && <SourcesList citations={m.citations} onOpen={(c) => openSource(c, m.text)} />}
              {m.answerType === 'verified' && <VerifiedSources sources={m.verifiedSources ?? []} />}
              {!m.streaming && <ClosestDocuments suggestions={m.suggestions ?? []} onOpen={(c) => openSource(c, '')} />}
              {!m.streaming && m.answerType === 'verified' && !m.notMine && (
                <div>
                  <Button variant="secondary" onClick={() => notMine(m)} disabled={busy}>
                    Search the documents instead
                  </Button>
                </div>
              )}
              {!m.streaming && (m.answerType === 'not_found' || m.answerType === 'personal' || (m.answerType === 'refused' && m.offerCoordinator)) && canEscalate && m.messageId && (
                <div className="flex flex-col gap-1 border-t border-ink-200 pt-2">
                  <p className="text-sm text-ink-600">A coordinator can answer this for you.</p>
                  <div>
                    <Button
                      variant="secondary"
                      onClick={() => setEscalating({ messageId: m.messageId, question: m.asked })}
                    >
                      Ask a coordinator
                    </Button>
                  </div>
                </div>
              )}
              {!m.streaming && !m.withheld && m.answerType && m.answerType !== 'error' && m.answeredAt && (
                <AnsweredLine message={m} />
              )}
              {!m.streaming && !m.withheld && m.messageId && m.answerType && m.answerType !== 'error' && (
                <FeedbackBar
                  messageId={m.messageId}
                  // 9F: a not-found or personal-record answer already offers the button
                  canEscalate={canEscalate && m.answerType !== 'not_found' && m.answerType !== 'personal' && !(m.answerType === 'refused' && m.offerCoordinator)}
                  onEscalate={() => setEscalating({ messageId: m.messageId, question: m.asked })}
                />
              )}
            </article>
          ),
        )}
        <div ref={bottom} />
      </section>

      <form
        onSubmit={submit}
        className="sticky bottom-0 flex flex-col gap-2 border-t border-ink-200 bg-ink-50 px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]"
      >
        <label htmlFor="question" className="sr-only">
          Your question
        </label>
        <div className="flex items-end gap-2">
          <textarea
            id="question"
            rows={2}
            value={question}
            onChange={(e) => {
              setQuestion(e.target.value)
              setPersonal(null)
            }}
            onKeyDown={onKeyDown}
            placeholder="Your question"
            aria-describedby="question-help"
            className="min-h-11 flex-1 resize-none rounded-lg border border-ink-500 bg-white px-3 py-2 text-base focus:border-seal-700 focus:outline-2 focus:outline-seal-700"
          />
          <Button type="submit" busy={busy} disabled={!question.trim() || tooLong}>
            Ask
          </Button>
        </div>
        <div id="question-help" className="flex flex-wrap items-center justify-between gap-2 text-sm text-ink-500">
          {/* 9D: the note and its link sit side by side, so the 44 px link no longer stretches the note's lines */}
          <span className="flex flex-wrap items-center gap-x-1">
            Don&apos;t type personal information (phone numbers, roll numbers, addresses).
            <Link to="/privacy" className="inline-flex min-h-11 min-w-11 items-center justify-center underline">
              Privacy
            </Link>
          </span>
          <span className="flex gap-3">
            {left && <span>{`${left.left} of ${left.limit} questions left today`}</span>}
            <span className={`tabular-nums ${tooLong ? 'font-semibold text-danger-700' : ''}`}>
              {question.trim().length}/{MAX_QUESTION}
            </span>
          </span>
        </div>
        {personal && (
          <div role="alert" className="flex flex-col gap-2 rounded-lg border border-warn-300 bg-warn-50 p-3 text-sm text-warn-900">
            <p>
              Your question seems to contain a {personal.join(' and a ')}. AskDesk doesn&apos;t need it to answer, and
              questions are stored. Remove it, or send anyway.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button type="button" variant="secondary" onClick={() => send(true)}>
                Send anyway
              </Button>
              <Button type="button" variant="ghost" onClick={() => setPersonal(null)}>
                Edit question
              </Button>
            </div>
          </div>
        )}
        {staff && (
          <label className="flex min-h-11 items-center gap-2 text-sm text-ink-700">
            <input
              type="checkbox"
              className="size-5"
              checked={previewDrafts}
              onChange={(e) => setPreviewDrafts(e.target.checked)}
            />
            Include drafts (staff preview)
          </label>
        )}
      </form>

      {escalating && (
        <EscalateDialog
          messageId={escalating.messageId}
          question={escalating.question}
          onClose={() => setEscalating(null)}
        />
      )}
      {open && (
        <SourceViewer citation={open} answer={openFrom} previewDrafts={staff && previewDrafts} onClose={() => setOpen(null)} />
      )}
    </div>
  )
}
