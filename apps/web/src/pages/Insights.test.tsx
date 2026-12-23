// SPEC G2, G3: the staff insights page and the weekly review download.
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const INSIGHTS = {
  days: 7,
  since: '2026-12-10T03:00:00Z',
  questions: 4,
  answers: 4,
  not_found: 2,
  thumbs_up: 1,
  thumbs_down: 2,
  helpful_rate: 33.3,
  escalations: 2,
  escalation_rate: 50,
  median_response_seconds: 7200,
  escalations_answered: 1,
  median_answer_ms: 650,
  knowledge_gaps: [
    { question: 'When is the DBMS exam date?', count: 2, not_found: 1, thumbs_down: 1, examples: ['When is the DBMS exam date?', 'dbms exam date?'] },
  ],
  common_questions: [],
  used_documents: [],
  not_found_no_match: 1,
  not_found_no_answer: 1,
  thumbs_down_list: [
    {
      message_id: 'm4',
      question: 'When is the convocation?',
      answer: 'On 8 December [S1].',
      answer_type: 'answer',
      sources: [{ title: 'Notification 51', page: 1 }],
      reason: 'outdated',
      comment: 'the date is old',
      created_at: '2026-12-16T10:00:00Z',
      escalated: true,
    },
  ],
}
const REVIEW = { id: 'r1', created_at: '2026-12-17T03:00:00Z', days: 7, count: 20 }

describe('insights page', () => {
  it('shows the numbers, the knowledge gaps and the thumbs-down list', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'GET /insights': json(INSIGHTS), 'GET /reviews': json([]) })
    renderAt('/insights')
    const numbers = await screen.findByRole('region', { name: 'Numbers' })
    expect(within(numbers).getByText('33.3%')).toBeInTheDocument()
    expect(within(numbers).getByText('50%')).toBeInTheDocument()
    expect(within(numbers).getByText('2 h')).toBeInTheDocument()
    expect(within(numbers).getByText(/AskDesk answers in 0.7 s/)).toBeInTheDocument()
    expect(screen.getByText('Not found: 1')).toBeInTheDocument()
    expect(screen.getByText(/Also asked as: dbms exam date\?/)).toBeInTheDocument()
    expect(screen.getByText('Outdated')).toBeInTheDocument()
    expect(screen.getByText('“the date is old”')).toBeInTheDocument()
    expect(screen.getByText('Escalated')).toBeInTheDocument()
    expect(screen.getByText(/Notification 51, page 1/)).toBeInTheDocument()
  })

  it('still renders when the first load is slow (a busy CI runner or laptop)', async () => {
    // 9C known issue: this page's first test once timed out under load. Testing Library waits
    // 1 s by default; a cold first render on a loaded machine can take longer. setup.ts now
    // waits up to 5 s, so only a page that never appears fails.
    mockApi({
      'GET /me': json(makeMe({ role: 'staff' })),
      'GET /insights': async () => {
        await new Promise((r) => setTimeout(r, 1500))
        return json(INSIGHTS)()
      },
      'GET /reviews': json([]),
    })
    renderAt('/insights')
    expect(await screen.findByRole('region', { name: 'Numbers' })).toBeInTheDocument()
  })

  it('switches to 30 days', async () => {
    const { calls } = mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'GET /insights': json(INSIGHTS), 'GET /reviews': json([]) })
    renderAt('/insights')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Last 30 days' }))
    await screen.findByRole('button', { name: 'Last 30 days', pressed: true })
    expect(calls.some((c) => c.url.includes('days=30'))).toBe(true)
  })

  it('makes a review CSV and downloads it; only admins see the key', async () => {
    const createObjectURL = vi.fn(() => 'blob:x')
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }))
    const { calls } = mockApi({
      'GET /me': json(makeMe({ role: 'staff' })),
      'GET /insights': json(INSIGHTS),
      'GET /reviews': json([REVIEW]),
      'POST /reviews': json(REVIEW, 201),
      'GET /reviews/r1/answers.csv': () => new Response('id,question\r\nR01,Q\r\n', { headers: { 'content-type': 'text/csv' } }),
    })
    renderAt('/insights')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Make a review CSV' }))
    await vi.waitFor(() => expect(createObjectURL).toHaveBeenCalled())
    expect(calls.some((c) => c.method === 'POST' && c.url.endsWith('/reviews'))).toBe(true)
    expect(await screen.findByRole('button', { name: 'Download CSV' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Download key' })).toBeNull()
  })

  it('keeps the UTF-8 BOM so Excel shows ₹ and Hindi right (9C2 WE3)', async () => {
    const blobs: Blob[] = []
    const createObjectURL = vi.fn((b: Blob) => {
      blobs.push(b)
      return 'blob:x'
    })
    const revokeObjectURL = vi.fn()
    vi.stubGlobal('URL', Object.assign(URL, { createObjectURL, revokeObjectURL }))
    const bom = new Uint8Array([0xef, 0xbb, 0xbf, ...new TextEncoder().encode('id,q\r\nR01,₹500\r\n')])
    mockApi({
      'GET /me': json(makeMe({ role: 'staff' })),
      'GET /insights': json(INSIGHTS),
      'GET /reviews': json([REVIEW]),
      'GET /reviews/r1/answers.csv': () => new Response(bom, { headers: { 'content-type': 'text/csv' } }),
    })
    renderAt('/insights')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Download CSV' }))
    await vi.waitFor(() => expect(createObjectURL).toHaveBeenCalled())
    const bytes = new Uint8Array(await blobs[0].arrayBuffer())
    expect([...bytes.slice(0, 3)]).toEqual([0xef, 0xbb, 0xbf])
    expect(revokeObjectURL).not.toHaveBeenCalled() // later: Safari starts the download after click()
  })

  it('admins can download the key', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'admin' })), 'GET /insights': json(INSIGHTS), 'GET /reviews': json([REVIEW]) })
    renderAt('/insights')
    expect(await screen.findByRole('button', { name: 'Download key' })).toBeInTheDocument()
  })

  it('a member opening /insights is sent to the chat', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member' })) })
    renderAt('/insights')
    await vi.waitFor(() => expect(window.location.pathname).toBe('/chat'))
  })
})


describe('the "since" day (9C2 WE10)', () => {
  it('is the day in India, not the UTC day', async () => {
    const { indiaDay } = await import('./Insights')
    expect(indiaDay('2026-12-16T20:00:00Z')).toBe('2026-12-17') // 01:30 on 17 Dec in India
    expect(indiaDay('2026-12-16T10:00:00Z')).toBe('2026-12-16')
  })
})
