// The question box under the chat. One line that grows with the text, one short help line.
// While an answer is written, the Ask button is a Stop button.
import { ArrowUp, Square } from 'lucide-react'
import { type FormEvent, type KeyboardEvent, useLayoutEffect, useRef, useState } from 'react'
import { Button } from '../components/ui'
import { type PersonalKind, personalDataKinds } from './personalData'

export const MAX_QUESTION = 500
const SHOW_COUNT_FROM = 400

export function Composer({
  busy,
  left,
  rollNumber,
  onAsk,
  onStop,
}: {
  busy: boolean
  left: { left: number; limit: number } | null
  rollNumber: RegExp | null
  onAsk: (question: string) => void
  onStop: () => void
}) {
  const [question, setQuestion] = useState('')
  // SPEC I4: a gentle warning before a question that looks like personal information.
  const [personal, setPersonal] = useState<PersonalKind[]>([])
  const box = useRef<HTMLTextAreaElement>(null)
  const length = question.trim().length
  const tooLong = length > MAX_QUESTION

  useLayoutEffect(() => {
    if (!box.current) return
    box.current.style.height = 'auto'
    box.current.style.height = `${box.current.scrollHeight}px` // max-h-32 is the limit
  }, [question])

  const send = (force = false) => {
    if (busy || !length || tooLong) return
    const kinds = force ? [] : personalDataKinds(question, rollNumber)
    setPersonal(kinds)
    if (kinds.length) return
    onAsk(question)
    setQuestion('')
  }
  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      send()
    }
  }

  return (
    <form
      onSubmit={(event: FormEvent) => {
        event.preventDefault()
        send()
      }}
      className="sticky bottom-0 bg-ink-50 px-4 pt-2 pb-[max(0.5rem,env(safe-area-inset-bottom))]"
    >
      {personal.length > 0 && (
        <div role="alert" className="mb-2 flex flex-col gap-2 rounded-lg border border-warn-300 bg-warn-50 p-3 text-sm text-warn-900">
          <p>
            Your question seems to contain a {personal.join(' and a ')}. AskDesk doesn&apos;t need it to answer, and
            questions are stored. Remove it, or send anyway.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => send(true)}>
              Send anyway
            </Button>
            <Button variant="ghost" onClick={() => setPersonal([])}>
              Edit question
            </Button>
          </div>
        </div>
      )}
      <div className="flex items-end gap-2 rounded-lg border border-ink-500 bg-white p-1 focus-within:border-seal-700 focus-within:outline-2 focus-within:outline-seal-700">
        <label htmlFor="question" className="sr-only">
          Your question
        </label>
        <textarea
          ref={box}
          id="question"
          rows={1}
          value={question}
          onChange={(e) => {
            setQuestion(e.target.value)
            setPersonal([])
          }}
          onKeyDown={onKeyDown}
          placeholder="Ask about a rule, a date or a notice"
          aria-describedby="question-help"
          className="max-h-32 min-h-11 min-w-0 flex-1 resize-none bg-transparent px-3 py-2.5 text-base text-ink-900 outline-none placeholder:text-ink-500"
        />
        {busy ? (
          <Button variant="secondary" className="px-3" onClick={onStop}>
            <Square aria-hidden="true" size={16} strokeWidth={1.75} />
            Stop
          </Button>
        ) : (
          <Button type="submit" className="px-3" disabled={!length || tooLong}>
            <ArrowUp aria-hidden="true" size={16} strokeWidth={1.75} />
            Ask
          </Button>
        )}
      </div>
      <p id="question-help" className="flex justify-between gap-2 px-1 pt-1 text-sm text-ink-600">
        <span>Don&apos;t type personal details.</span>
        {length >= SHOW_COUNT_FROM ? (
          <span className={tooLong ? 'font-semibold text-danger-700' : ''}>
            {length}/{MAX_QUESTION}
          </span>
        ) : (
          left && <span>{`${left.left} of ${left.limit} questions left today`}</span>
        )}
      </p>
    </form>
  )
}
