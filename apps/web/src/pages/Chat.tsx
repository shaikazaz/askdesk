// Chat (SPEC K1): streaming answers with [S#] chips, a source viewer, badges and example
// questions. The text streamed as tokens is only a preview: when `done` arrives, its
// `content` replaces it, because the server's grounding check may drop sentences after
// streaming them (Prompt 5).
// SPEC F1: "Ask a coordinator" under a not-found answer (the server attaches the question
// and the documents tried) and in the header. SPEC F3: a verified answer says which
// question it answers; "Not my question" asks again with normal search. SPEC G1: thumbs
// up / down under every answer; a thumbs-down asks why and offers "Ask a coordinator".
import { type FormEvent, type KeyboardEvent, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router'
import { ApiError } from '../api/client'
import { chatStorageKey, isStaff, useMe } from '../auth/session'
import { AnswerMarkdown } from '../chat/AnswerMarkdown'
import { type AnswerType, type Citation, type Suggestion, type VerifiedSource, askStream } from '../chat/ask'
import { EscalateDialog } from '../chat/EscalateDialog'
import { FeedbackBar } from '../chat/Feedback'
import { type PersonalKind, personalDataKinds, rollPattern } from '../chat/personalData'
import { OCR_NOTE, SourceViewer, formatDate, freshnessNote, placeLabel } from '../chat/SourceViewer'
import { Alert, Badge, Button, Spinner } from '../components/ui'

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
  standalone?: string | null // 9C C5: the follow-up as AskDesk understood it
  backup?: boolean // 9C C7: the backup AI answered
}
type Message = UserMessage | AssistantMessage

let nextId = 0
const newId = () => `m${++nextId}`

function AnswerBadges({ message }: { message: AssistantMessage }) {
  const ocr = message.citations.some((c) => c.is_ocr)
  return (
    <div className="flex flex-wrap gap-1">
      {message.answerType === 'verified' && <Badge tone="green">Verified answer</Badge>}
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
    <section aria-label="Closest documents" className="flex flex-col gap-1 border-t border-slate-200 pt-2">
      <p className="text-sm font-medium text-slate-700">Closest documents</p>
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
              className="flex min-h-11 w-full items-center rounded-lg px-3 text-left text-base text-blue-800 underline-offset-2 hover:bg-blue-50 hover:underline focus-visible:outline-2 focus-visible:outline-blue-700"
            >
              {s.title}
              {s.doc_date && <span className="ml-1 text-sm text-slate-500">· {formatDate(s.doc_date)}</span>}
            </button>
          </li>
        ))}
      </ul>
    </section>
  )
}

function SourcesList({ citations, onOpen }: { citations: Citation[]; onOpen: (c: Citation) => void }) {
  if (!citations.length) return null
  return (
    <div className="mt-2 border-t border-slate-200 pt-2">
      <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Sources</p>
      <ul className="flex flex-col gap-1">
        {citations.map((c) => (
          <li key={c.n}>
            <button
              type="button"
              onClick={() => onOpen(c)}
              className="flex min-h-11 w-full items-center gap-2 rounded-lg px-2 py-1 text-left text-sm hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-blue-700"
            >
              <span className="shrink-0 rounded-full border border-blue-300 bg-blue-50 px-2 text-xs font-semibold text-blue-900">
                S{c.n}
              </span>
              <span className="min-w-0">
                <span className="block truncate font-medium text-slate-800">{c.title}</span>
                <span className="block text-xs text-slate-500">
                  {formatDate(c.doc_date)}
                  {placeLabel(c) && ` · ${placeLabel(c)}`}
                </span>
                {freshnessNote(c) && (
                  <span className="block text-xs font-medium text-amber-800">{freshnessNote(c)}</span>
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
    <div className="border-t border-slate-200 pt-2">
      <p className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">Checked against</p>
      <ul className="text-sm text-slate-700">
        {sources.map((s) => (
          <li key={s.document_id}>
            {s.title} · {formatDate(s.doc_date)}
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
  const [open, setOpen] = useState<Citation | null>(null)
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

  async function ask(text: string, { skipVerified = false } = {}) {
    const clean = text.trim()
    if (!clean || busy) return
    if (clean.length > MAX_QUESTION) return
    const answerId = newId()
    const answer: AssistantMessage = { id: answerId, role: 'assistant', asked: clean, text: '', streaming: true, citations: [] }
    // "Not my question" answers the same question again: no second question bubble.
    setMessages((all) => [...all, ...(skipVerified ? [] : [{ id: newId(), role: 'user' as const, text: clean }]), answer])
    if (!skipVerified) setQuestion('')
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
          update(answerId, (m) => ({ ...m, text: m.text + event.data.text }))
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
            backup: done.backup_provider === true,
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
        <h1 className="text-2xl font-bold tracking-tight text-slate-900">Ask</h1>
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
      <p className="sr-only" role="status">
        {status}
      </p>

      <section aria-label="Conversation" className="flex flex-1 flex-col gap-4 px-4 py-4">
        {messages.length === 0 && (
          <div className="flex flex-col gap-3">
            <p className="text-slate-600">
              Ask about rules, dates and notices. Every answer shows the documents it comes from.
            </p>
            <p className="text-sm font-semibold text-slate-700">Try one of these:</p>
            <ul className="flex flex-col gap-2">
              {examples.map((example) => (
                <li key={example}>
                  <button
                    type="button"
                    onClick={() => void ask(example)}
                    disabled={busy}
                    className="min-h-11 w-full rounded-xl border border-slate-200 bg-white px-4 py-2 text-left text-base text-slate-800 hover:bg-blue-50 focus-visible:outline-2 focus-visible:outline-blue-700"
                  >
                    {example}
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}

        {messages.map((m) =>
          m.role === 'user' ? (
            <div key={m.id} className="ml-8 self-end rounded-2xl rounded-br-sm bg-blue-800 px-4 py-2 text-white sm:ml-24">
              <span className="sr-only">You asked: </span>
              <p className="whitespace-pre-wrap break-words">{m.text}</p>
            </div>
          ) : (
            <article
              key={m.id}
              aria-busy={m.streaming}
              aria-label="Answer"
              className="mr-2 flex flex-col gap-2 rounded-2xl rounded-bl-sm border border-slate-200 bg-white px-4 py-3 shadow-sm sm:mr-16"
            >
              {m.standalone && <p className="text-sm text-slate-600">Answering: &ldquo;{m.standalone}&rdquo;</p>}
              <AnswerBadges message={m} />
              {m.answerType === 'verified' && m.verifiedQuestion && (
                <p className="text-sm text-green-800">
                  Verified answer to: &ldquo;{m.verifiedQuestion}&rdquo;
                  {m.verifiedOn && <> · Verified on {formatDate(m.verifiedOn)}</>}
                </p>
              )}
              {m.answerType === 'error' ? (
                <Alert>{m.text}</Alert>
              ) : m.text ? (
                <AnswerMarkdown text={m.text} citations={m.citations} onOpen={setOpen} />
              ) : (
                <p className="flex items-center gap-2 text-slate-500">
                  <Spinner /> Searching the documents…
                </p>
              )}
              {!m.streaming && <SourcesList citations={m.citations} onOpen={setOpen} />}
              {m.answerType === 'verified' && <VerifiedSources sources={m.verifiedSources ?? []} />}
              {!m.streaming && <ClosestDocuments suggestions={m.suggestions ?? []} onOpen={setOpen} />}
              {!m.streaming && m.answerType === 'verified' && !m.notMine && (
                <div>
                  <Button variant="secondary" onClick={() => notMine(m)} disabled={busy}>
                    Not my question
                  </Button>
                </div>
              )}
              {!m.streaming && (m.answerType === 'not_found' || m.answerType === 'clarify') && canEscalate && m.messageId && (
                <div className="flex flex-col gap-1 border-t border-slate-200 pt-2">
                  <p className="text-sm text-slate-600">A coordinator can answer this for you.</p>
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
              {!m.streaming && m.messageId && m.answerType && m.answerType !== 'error' && (
                <FeedbackBar
                  messageId={m.messageId}
                  canEscalate={canEscalate}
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
        className="sticky bottom-0 flex flex-col gap-2 border-t border-slate-200 bg-slate-50/95 px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] backdrop-blur"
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
            placeholder="Type your question…"
            aria-describedby="question-help"
            className="min-h-11 flex-1 resize-none rounded-xl border border-slate-300 bg-white px-3 py-2 text-base focus:border-blue-700 focus:outline-2 focus:outline-blue-200"
          />
          <Button type="submit" busy={busy} disabled={!question.trim() || tooLong}>
            Ask
          </Button>
        </div>
        <div id="question-help" className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
          <span>
            Don&apos;t type personal information (phone numbers, roll numbers, addresses).{' '}
            <Link to="/privacy" className="inline-flex min-h-11 min-w-11 items-center justify-center underline">
              Privacy
            </Link>
          </span>
          <span className={tooLong ? 'font-semibold text-red-700' : undefined}>
            {left && `${left.left} of ${left.limit} questions left today · `}
            {question.trim().length}/{MAX_QUESTION}
          </span>
        </div>
        {personal && (
          <div role="alert" className="flex flex-col gap-2 rounded-xl border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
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
          <label className="flex min-h-11 items-center gap-2 text-sm text-slate-700">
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
      {open && <SourceViewer citation={open} previewDrafts={staff && previewDrafts} onClose={() => setOpen(null)} />}
    </div>
  )
}
