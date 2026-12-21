// "Ask a coordinator" (SPEC F1). From an answer, the server attaches the question and the
// documents search tried; without one, the student types the question.
import { type FormEvent, useState } from 'react'
import { Link } from 'react-router'
import { errorMessage } from '../api/client'
import { Alert, Button, Dialog } from '../components/ui'
import { useCreateEscalation } from '../trust/api'
import { TextArea } from '../trust/components'

const QUESTION_MAX = 500
const NOTE_MAX = 1000

export function EscalateDialog({
  messageId,
  question,
  onClose,
  onSent,
}: {
  messageId?: string // the answer being escalated
  question?: string // shown read-only when escalating an answer
  onClose: () => void
  onSent?: () => void
}) {
  const create = useCreateEscalation()
  const [text, setText] = useState('')
  const [note, setNote] = useState('')
  const fromAnswer = !!messageId
  const tooLong = text.trim().length > QUESTION_MAX || note.trim().length > NOTE_MAX
  const ready = (fromAnswer || text.trim().length > 0) && !tooLong

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!ready) return
    const body = fromAnswer
      ? { message_id: messageId, note: note.trim() || null }
      : { question: text.trim(), note: note.trim() || null }
    create.mutate(body, { onSuccess: () => onSent?.() })
  }

  if (create.isSuccess) {
    return (
      // Review P-FE4: its own key, so the dialog opens fresh and focus moves into it (the
      // Submit button that had focus is gone).
      <Dialog key="sent" title="A coordinator has your question" onClose={onClose}>
        <Alert kind="success">
          A coordinator will answer you. You will get an email, and the reply also shows in{' '}
          <Link to="/my-escalations" className="font-semibold underline">
            My questions to coordinators
          </Link>
          .
        </Alert>
        <div className="mt-4 flex justify-end">
          <Button onClick={onClose}>Close</Button>
        </div>
      </Dialog>
    )
  }

  return (
    <Dialog title="Ask a coordinator" onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        {fromAnswer ? (
          <div>
            <p className="text-sm font-medium text-ink-700">Your question</p>
            <p className="rounded-lg bg-ink-100 px-3 py-2 text-ink-800">{question}</p>
            <p className="mt-1 text-sm text-ink-500">
              The coordinator also sees which documents were searched.
            </p>
          </div>
        ) : (
          <TextArea
            label="Your question"
            rows={3}
            max={QUESTION_MAX}
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
        )}
        <TextArea
          label="Anything else the coordinator should know? (optional)"
          rows={3}
          max={NOTE_MAX}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          hint="Please don't type phone numbers or roll numbers."
        />
        {create.isError && <Alert>{errorMessage(create.error)}</Alert>}
        <div className="flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={create.isPending} disabled={!ready}>
            Send to a coordinator
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
