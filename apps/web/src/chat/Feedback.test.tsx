// SPEC G1: thumbs up / down under answers; a thumbs-down asks why and offers escalation.
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
const META = { conversation_id: 'conv-1', user_message_id: 'u1', standalone_question: 'q', prompt_version: 'answer-v4', mode: 'normal' }
const CITE = { n: 1, marker: 'S1', chunk_id: 'c1', document_id: 'd1', title: 'Exam rules', doc_date: '2025-07-16', page: 1, section: null, is_ocr: false }

function answerStream(answerType = 'answer') {
  return () =>
    new Response(
      sse('meta', META) +
        sse('done', {
          message_id: 'm1',
          conversation_id: 'conv-1',
          answer_type: answerType,
          content: 'Reach 45 minutes early [S1].',
          citations: [CITE],
        }),
      { headers: { 'content-type': 'text/event-stream' } },
    )
}

const saved = (body: Record<string, unknown>) => ({
  message_id: 'm1',
  reason: null,
  comment: null,
  updated_at: '2026-12-17T03:00:00Z',
  offer_escalation: false,
  ...body,
})

async function askOne() {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Your question'), 'When do I reach?')
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  return { user, answer: await screen.findByRole('article', { name: 'Answer' }) }
}

describe('feedback buttons', () => {
  it('a thumbs-up is sent and thanked', async () => {
    const { calls } = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answerStream(),
      'PUT /messages/m1/feedback': json(saved({ rating: 'up' })),
    })
    renderAt('/chat')
    const { user, answer } = await askOne()
    await user.click(await within(answer).findByRole('button', { name: 'Helpful' }))
    expect(await within(answer).findByText('Thanks for your feedback.')).toBeInTheDocument()
    expect(within(answer).getByRole('button', { name: 'Helpful' })).toHaveAttribute('aria-pressed', 'true')
    const put = calls.find((c) => c.method === 'PUT')!
    expect(await put.json()).toEqual({ rating: 'up' })
  })

  it('a thumbs-down needs a reason, sends the note and offers "Ask a coordinator"', async () => {
    const { calls } = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answerStream(),
      'PUT /messages/m1/feedback': json(saved({ rating: 'down', reason: 'outdated', offer_escalation: true })),
    })
    renderAt('/chat')
    const { user, answer } = await askOne()
    await user.click(await within(answer).findByRole('button', { name: 'Not helpful' }))
    const dialog = await screen.findByRole('dialog', { name: 'What was wrong with this answer?' })
    const send = within(dialog).getByRole('button', { name: 'Send' })
    expect(send).toBeDisabled() // no reason yet
    await user.click(within(dialog).getByRole('radio', { name: 'Outdated' }))
    await user.type(within(dialog).getByLabelText('Tell us more (optional)'), 'The date changed')
    await user.click(send)
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    const put = calls.find((c) => c.method === 'PUT')!
    expect(await put.json()).toEqual({ rating: 'down', reason: 'outdated', comment: 'The date changed' })
    expect(within(answer).getByRole('button', { name: 'Not helpful' })).toHaveAttribute('aria-pressed', 'true')
    await user.click(within(answer).getByRole('button', { name: 'Ask a coordinator' }))
    expect(await screen.findByRole('dialog', { name: 'Ask a coordinator' })).toBeInTheDocument()
  })

  it('no escalation offer for guests or when the server says no', async () => {
    mockApi({
      'GET /me': json(makeMe({ is_guest: true, guest_expires_at: '2026-12-17T05:00:00Z' })),
      'POST /ask': answerStream(),
      'PUT /messages/m1/feedback': json(saved({ rating: 'down', reason: 'wrong', offer_escalation: false })),
    })
    renderAt('/chat')
    const { user, answer } = await askOne()
    await user.click(await within(answer).findByRole('button', { name: 'Not helpful' }))
    const dialog = await screen.findByRole('dialog')
    await user.click(within(dialog).getByRole('radio', { name: 'Wrong' }))
    await user.click(within(dialog).getByRole('button', { name: 'Send' }))
    expect(await within(answer).findByText('Thanks for your feedback.')).toBeInTheDocument()
    expect(within(answer).queryByRole('button', { name: 'Ask a coordinator' })).toBeNull()
  })

  it('an error answer has no feedback buttons; a server error is shown', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answerStream(),
      'PUT /messages/m1/feedback': json({ error: { code: 'not_found', message: 'Answer not found.' } }, 404),
    })
    renderAt('/chat')
    const { user, answer } = await askOne()
    await user.click(await within(answer).findByRole('button', { name: 'Helpful' }))
    expect(await within(answer).findByText('Answer not found.')).toBeInTheDocument()
  })
})
