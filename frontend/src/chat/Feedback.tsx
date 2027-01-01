// Feedback on an answer (SPEC G1): thumbs up / down. A thumbs-down asks why (wrong, outdated,
// not my question, incomplete, other + optional words). One vote per answer: pressing the
// other thumb changes it.
import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { type Schemas, api, errorMessage, unwrap } from '../api/client'
import { Alert, Button, Dialog, TextArea } from '../components/ui'

export type Rating = Schemas['FeedbackIn']['rating']
export type Reason = NonNullable<Schemas['FeedbackIn']['reason']>
export const COMMENT_MAX = 500
export const REASONS: { value: Reason; label: string }[] = [
  { value: 'wrong', label: 'Wrong' },
  { value: 'outdated', label: 'Outdated' },
  { value: 'not_my_question', label: 'Answered a different question' },
  { value: 'incomplete', label: 'Incomplete' },
  { value: 'other', label: 'Other' },
]

export function useSendFeedback(messageId: string) {
  return useMutation({
    mutationFn: (body: Schemas['FeedbackIn']) =>
      unwrap(api.PUT('/messages/{message_id}/feedback', { params: { path: { message_id: messageId } }, body })),
  })
}

const THUMB =
  'flex min-h-11 min-w-11 items-center justify-center rounded-lg transition-colors focus-visible:outline-2 focus-visible:outline-seal-700 disabled:opacity-50'

export function FeedbackBar({ messageId }: { messageId: string }) {
  const send = useSendFeedback(messageId)
  const [rating, setRating] = useState<Rating | null>(null)
  const [asking, setAsking] = useState(false) // the reason dialog is open
  return (
    <>
      <button
        type="button"
        aria-label="Helpful"
        title="Helpful"
        aria-pressed={rating === 'up'}
        disabled={send.isPending}
        onClick={() => send.mutate({ rating: 'up' }, { onSuccess: () => setRating('up') })}
        className={`${THUMB} ${rating === 'up' ? 'bg-ok-100 text-ok-800' : 'text-ink-700 hover:bg-ink-100'}`}
      >
        <ThumbsUp aria-hidden="true" size={16} strokeWidth={1.75} />
      </button>
      <button
        type="button"
        aria-label="Not helpful"
        title="Not helpful"
        aria-pressed={rating === 'down'}
        disabled={send.isPending}
        onClick={() => setAsking(true)}
        className={`${THUMB} ${rating === 'down' ? 'bg-danger-50 text-danger-800' : 'text-ink-700 hover:bg-ink-100'}`}
      >
        <ThumbsDown aria-hidden="true" size={16} strokeWidth={1.75} />
      </button>
      {rating && !asking && (
        <p role="status" className="w-full text-sm text-ink-600">
          Thanks for your feedback.
        </p>
      )}
      {send.isError && !asking && (
        <div className="w-full">
          <Alert>{errorMessage(send.error)}</Alert>
        </div>
      )}
      {asking && (
        <ReasonDialog
          messageId={messageId}
          onClose={() => setAsking(false)}
          onSent={() => {
            setRating('down')
            setAsking(false)
          }}
        />
      )}
    </>
  )
}

function ReasonDialog({
  messageId,
  onClose,
  onSent,
}: {
  messageId: string
  onClose: () => void
  onSent: () => void
}) {
  const send = useSendFeedback(messageId)
  const [reason, setReason] = useState<Reason | null>(null)
  const [comment, setComment] = useState('')
  const tooLong = comment.trim().length > COMMENT_MAX

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (!reason || tooLong) return
    send.mutate(
      { rating: 'down', reason, comment: comment.trim() || null },
      { onSuccess: onSent },
    )
  }

  return (
    <Dialog title="What was wrong with this answer?" onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <fieldset className="flex flex-col gap-1">
          <legend className="mb-1 text-sm font-medium text-ink-700">Pick one reason</legend>
          {REASONS.map((r) => (
            <label key={r.value} className="flex min-h-11 items-center gap-3 rounded-lg px-2 hover:bg-ink-50">
              <input
                type="radio"
                name="reason"
                value={r.value}
                checked={reason === r.value}
                onChange={() => setReason(r.value)}
                className="size-5"
              />
              <span className="text-base text-ink-800">{r.label}</span>
            </label>
          ))}
        </fieldset>
        <TextArea
          label="Tell us more (optional)"
          hint="Please don't type personal information."
          rows={3}
          max={COMMENT_MAX}
          value={comment}
          onChange={(e) => setComment(e.target.value)}
        />
        {send.isError && <Alert>{errorMessage(send.error)}</Alert>}
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" busy={send.isPending} disabled={!reason || tooLong}>
            Send
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
