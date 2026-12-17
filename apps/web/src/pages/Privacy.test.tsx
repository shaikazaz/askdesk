// SPEC I4: the privacy notice is public and linked from the auth pages and the app.
import { screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

describe('privacy page', () => {
  it('opens without logging in and covers the required sections', async () => {
    mockApi({})
    renderAt('/privacy')
    expect(await screen.findByRole('heading', { level: 1, name: /Privacy/ })).toBeInTheDocument()
    for (const name of ['What AskDesk stores', 'Why', 'How long we keep it', 'Who can see it', 'Outside services', 'Delete your data', 'Contact']) {
      expect(screen.getByRole('heading', { level: 2, name })).toBeInTheDocument()
    }
    expect(screen.getByText(/not legal advice/)).toBeInTheDocument()
    const table = screen.getByRole('table')
    expect(within(table).getByText('180 days, then deleted')).toBeInTheDocument()
    expect(within(table).getByText('365 days')).toBeInTheDocument()
    expect(within(table).getByText('24 hours after the session ends')).toBeInTheDocument()
    expect(screen.getByText(/Groq/)).toHaveTextContent('question')
    expect(screen.getByText(/Gemini/)).toHaveTextContent('public demo')
    // 9C P8: what the code really does
    expect(screen.getByText(/Gemini/)).toHaveTextContent('Google may use them')
    expect(screen.getByText(/Groq/)).toHaveTextContent('last few questions')
    expect(screen.queryByText(/Sentry/)).not.toBeInTheDocument()
    expect(screen.queryByText(/to be filled in/)).not.toBeInTheDocument()
    expect(screen.getByText(/show no names or emails/)).toBeInTheDocument()
    expect(within(table).getByText(/unanswered ones 360 days/)).toBeInTheDocument()
  })

  it('is linked from the login and signup pages', async () => {
    mockApi({})
    renderAt('/w/cse/login')
    expect(await screen.findByRole('link', { name: /Privacy/ })).toHaveAttribute('href', '/privacy')
  })

  it('is in the menu for members and guests', async () => {
    mockApi({ 'GET /me': json(makeMe()) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getByRole('link', { name: 'Privacy' })).toHaveAttribute('href', '/privacy')
  })
})
