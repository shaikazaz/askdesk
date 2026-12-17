// Feedback on an answer (SPEC G1): thumbs up / down. A thumbs-down asks why (wrong,
// outdated, not my question, incomplete, other + optional words) and then offers "Ask a
// coordinator" (SPEC F1) when the server says it can follow. One vote per answer: pressing
// the other thumb changes it.
import { ThumbsDown, ThumbsUp } from 'lucide-react'
import { type FormEvent, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { type Schemas, api, errorMessage, unwrap } from '../api/client'
import { Alert, Button, Dialog } from '../components/ui'
import { TextArea } from '../trust/components'

export type Rating = Schemas['FeedbackIn']['rating']
export type Reason = NonNullable<Schemas['FeedbackIn']['reason']>
export const COMMENT_MAX = 500
export const REASONS: { value: Reason; label: string }[] = [
  { value: 'wrong', label: 'Wrong' },
  { value: 'outdated', label: 'Outdated' },
  { value: 'not_my_question', label: 'Not my question' },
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
  'flex min-h-11 min-w-11 items-center justify-center gap-1 rounded-lg border px-3 text-sm font-medium focus-visible:outline-2 focus-visible:outline-blue-700 disabled:opacity-50'

export function FeedbackBar({
  messageId,
  canEscalate,
  onEscalate,
}: {
  messageId: string
  canEscalate: boolean // accounts only: guests have no email to answer to
  onEscalate: () => void
}) {
  const send = useSendFeedback(messageId)
  const [rating, setRating] = useState<Rating | null>(null)
  const [asking, setAsking] = useState(false) // the reason dialog is open
  const [offer, setOffer] = useState(false)

  const up = () =>
    send.mutate(
      { rating: 'up' },
      {
        onSuccess: () => {
          setRating('up')
          setOffer(false)
        },
      },
    )

  return (
    <div className="flex flex-col gap-2 border-t border-slate-200 pt-2">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm text-slate-600">Was this helpful?</span>
        <button
          type="button"
          aria-pressed={rating === 'up'}
          aria-label="Helpful"
          disabled={send.isPending}
          onClick={up}
          className={`${THUMB} ${rating === 'up' ? 'border-green-700 bg-green-50 text-green-800' : 'border-slate-500 bg-white text-slate-800 hover:bg-slate-100'}`}
        >
          <ThumbsUp aria-hidden="true" size={16} strokeWidth={1.75} /> Yes
        </button>
        <button
          type="button"
          aria-pressed={rating === 'down'}
          aria-label="Not helpful"
          disabled={send.isPending}
          onClick={() => setAsking(true)}
          className={`${THUMB} ${rating === 'down' ? 'border-red-700 bg-red-50 text-red-800' : 'border-slate-500 bg-white text-slate-800 hover:bg-slate-100'}`}
        >
          <ThumbsDown aria-hidden="true" size={16} strokeWidth={1.75} /> No
        </button>
      </div>
      {rating && !asking && (
        <p role="status" className="text-sm text-slate-600">
          Thanks for your feedback.
        </p>
      )}
      {send.isError && !asking && <Alert>{errorMessage(send.error)}</Alert>}
      {offer && canEscalate && !asking && (
        <div className="flex flex-col gap-1">
          <p className="text-sm text-slate-600">A coordinator can answer this for you.</p>
          <div>
            <Button variant="secondary" onClick={onEscalate}>
              Ask a coordinator
            </Button>
          </div>
        </div>
      )}
      {asking && (
        <ReasonDialog
          messageId={messageId}
          onClose={() => setAsking(false)}
          onSent={(offered) => {
            setRating('down')
            setOffer(offered)
            setAsking(false)
          }}
        />
      )}
    </div>
  )
}

function ReasonDialog({
  messageId,
  onClose,
  onSent,
}: {
  messageId: string
  onClose: () => void
  onSent: (offerEscalation: boolean) => void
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
      { onSuccess: (saved) => onSent(saved.offer_escalation) },
    )
  }

  return (
    <Dialog title="What was wrong with this answer?" onClose={onClose}>
      <form onSubmit={submit} className="flex flex-col gap-4">
        <fieldset className="flex flex-col gap-1">
          <legend className="mb-1 text-sm font-medium text-slate-700">Pick one reason</legend>
          {REASONS.map((r) => (
            <label key={r.value} className="flex min-h-11 items-center gap-3 rounded-lg px-2 hover:bg-slate-50">
              <input
                type="radio"
                name="reason"
                value={r.value}
                checked={reason === r.value}
                onChange={() => setReason(r.value)}
                className="size-5"
              />
              <span className="text-base text-slate-800">{r.label}</span>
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
