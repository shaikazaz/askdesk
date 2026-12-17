// 9C C9: the menu shows how many coordinator answers the student hasn't opened yet.
import { screen, waitFor, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
  localStorage.clear()
})

const ANSWERED = {
  id: 'e1',
  question: 'Can I get the hall ticket late?',
  note: null,
  status: 'answered',
  answer: 'Yes, from the office.',
  created_at: '2026-12-16T09:00:00Z',
  answered_at: '2026-12-16T10:00:00Z',
}

describe('unread coordinator answers', () => {
  it('shows a badge until My escalations is opened', async () => {
    mockApi({ 'GET /me': json(makeMe()), 'GET /me/escalations': json([ANSWERED]) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    const link = await within(nav).findByRole('link', { name: /My questions to coordinators/ })
    await waitFor(() => expect(link).toHaveTextContent('1 new answer'))
    link.click()
    expect(await screen.findByText('Yes, from the office.')).toBeInTheDocument()
    await waitFor(() => expect(link).not.toHaveTextContent('new answer'))
    expect(localStorage.getItem('askdesk.escalations.seen.user-1')).toBe('2026-12-16T10:00:00Z')
  })

  it('open questions are not counted', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'GET /me/escalations': json([{ ...ANSWERED, status: 'open', answer: null, answered_at: null }]),
    })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    const link = await within(nav).findByRole('link', { name: /My questions to coordinators/ })
    await new Promise((r) => setTimeout(r, 100))
    expect(link).not.toHaveTextContent('new answer')
  })
})
