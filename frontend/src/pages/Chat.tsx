// Ask (SPEC K1): the chat. The work is in ../chat: useChat asks and streams, AnswerCard shows
// one answer, Composer is the question box, SourceViewer shows the text behind a source.
import { useEffect, useMemo, useState } from 'react'
import { Plus } from 'lucide-react'
import { Link } from 'react-router'
import { errorMessage } from '../api/client'
import { isStaff, useMe } from '../auth/session'
import { AnswerCard } from '../chat/AnswerCard'
import type { Citation } from '../chat/ask'
import { Composer } from '../chat/Composer'
import { loadChat } from '../chat/messages'
import { useOpenPastChat, usePastChats } from '../chat/pastChats'
import { rollPattern } from '../chat/personalData'
import { SourceViewer } from '../chat/SourceViewer'
import { useChat } from '../chat/useChat'
import { Alert, Button } from '../components/ui'

export const DEFAULT_EXAMPLES = [
  'When do the end-semester exams start?',
  'What is the minimum attendance required?',
  'How do I apply for on-duty leave?',
]
const ROW =
  'break-anywhere min-h-11 w-full rounded-lg border border-ink-200 bg-white px-4 py-2 text-left text-base text-ink-800 transition-colors hover:border-seal-300 hover:bg-seal-50 focus-visible:outline-2 focus-visible:outline-seal-700'

function Rows({ items, disabled, onPick }: { items: { id: string; text: string }[]; disabled: boolean; onPick: (id: string) => void }) {
  return (
    <ul className="flex flex-col gap-2">
      {items.map((item) => (
        <li key={item.id}>
          <button type="button" className={ROW} disabled={disabled} onClick={() => onPick(item.id)}>
            {item.text}
          </button>
        </li>
      ))}
    </ul>
  )
}

function Start({ examples, onAsk, onOpen, opening }: { examples: string[]; onAsk: (q: string) => void; onOpen: (id: string) => void; opening: boolean }) {
  const recent = usePastChats('', 3)
  return (
    <div className="flex flex-col gap-6 pt-2 md:pt-10">
      <div>
        <h1 className="text-3xl text-ink-900">What do you want to know?</h1>
        <p className="mt-1 text-ink-700">Every answer comes from an official document, and shows you which one.</p>
      </div>
      <section aria-label="Example questions">
        <Rows items={examples.map((text) => ({ id: text, text }))} disabled={opening} onPick={onAsk} />
      </section>
      {!!recent.data?.length && (
        <section aria-labelledby="recent" className="flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <h2 id="recent" className="text-xl text-ink-900">
              Your last chats
            </h2>
            <Link to="/past-chats" className="inline-flex min-h-11 items-center text-seal-800 underline">
              See all
            </Link>
          </div>
          <Rows items={recent.data.map((c) => ({ id: c.id, text: c.title }))} disabled={opening} onPick={onOpen} />
        </section>
      )}
    </div>
  )
}

export function ChatPage() {
  const { data: me } = useMe()
  const staff = isStaff(me)
  const [previewDrafts, setPreviewDrafts] = useState(false)
  const chat = useChat(me?.id, staff && previewDrafts)
  const past = useOpenPastChat(me?.id, () => chat.open(loadChat(me?.id)))
  const [source, setSource] = useState<{ citation: Citation; answer: string } | null>(null)
  const roll = useMemo(() => rollPattern(me?.workspace.roll_number_pattern), [me?.workspace.roll_number_pattern])
  const examples = me?.workspace.example_questions?.length ? me.workspace.example_questions : DEFAULT_EXAMPLES

  // A new question moves to the top of the screen and its answer grows below it. Nothing else
  // moves the page, so an earlier answer can be read while a new one is written.
  const newest = chat.messages.filter((m) => m.role === 'user').at(-1)?.id
  useEffect(() => {
    if (newest) document.getElementById(`question-${newest}`)?.scrollIntoView?.({ block: 'start' })
  }, [newest])

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-1 flex-col">
      {(staff || chat.messages.length > 0) && (
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 pt-2">
          {chat.messages.length > 0 ? <h1 className="text-xl text-ink-900">Ask</h1> : <span />}
          <div className="flex items-center gap-3">
            {staff && (
              <label className="flex min-h-11 items-center gap-2 text-sm text-ink-700">
                <input
                  type="checkbox"
                  className="size-5"
                  checked={previewDrafts}
                  onChange={(e) => setPreviewDrafts(e.target.checked)}
                />
                Include drafts
              </label>
            )}
            {chat.messages.length > 0 && (
              <Button
                variant="ghost"
                className="px-3"
                disabled={chat.busy}
                onClick={() => chat.open({ conversationId: null, messages: [] })}
              >
                <Plus aria-hidden="true" size={16} strokeWidth={1.75} />
                New chat
              </Button>
            )}
          </div>
        </div>
      )}
      <p className="sr-only" role="status">
        {chat.status}
      </p>

      <section aria-label="Conversation" className="flex flex-1 flex-col gap-4 px-4 py-4">
        {chat.messages.length === 0 && (
          <>
            {past.isError && <Alert>{errorMessage(past.error)}</Alert>}
            <Start examples={examples} opening={past.isPending} onAsk={(q) => void chat.ask(q)} onOpen={(id) => past.mutate(id)} />
          </>
        )}
        {chat.messages.map((m, i) =>
          m.role === 'user' ? (
            <div
              key={m.id}
              id={`question-${m.id}`}
              className="ml-10 scroll-mt-16 self-end rounded-lg bg-seal-100 px-4 py-2 text-ink-900 sm:ml-24 md:scroll-mt-4"
            >
              <span className="sr-only">You asked: </span>
              <p className="break-anywhere whitespace-pre-wrap">{m.text}</p>
            </div>
          ) : (
            // the last answer keeps free space below it, so its question can reach the top
            <div key={m.id} className={i === chat.messages.length - 1 ? 'min-h-[65dvh]' : ''}>
              <AnswerCard
                message={m}
                busy={chat.busy}
                onRetry={() => void chat.ask(m.asked, { retry: m })}
                onSearchInstead={() => {
                  chat.markNotMine(m.id)
                  void chat.ask(m.asked, { retry: m, skipVerified: true })
                }}
                onOpen={(citation, answer) => setSource({ citation, answer })}
              />
            </div>
          ),
        )}
      </section>

      <Composer busy={chat.busy} left={chat.left} rollNumber={roll} onAsk={(q) => void chat.ask(q)} onStop={chat.stop} />

      {source && (
        <SourceViewer
          citation={source.citation}
          answer={source.answer}
          previewDrafts={staff && previewDrafts}
          onClose={() => setSource(null)}
        />
      )}
    </div>
  )
}
