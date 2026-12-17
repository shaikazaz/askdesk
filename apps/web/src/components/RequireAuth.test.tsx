// 9C2 WE1: a failed /me (offline, 502 during a deploy) must not bounce between / and /chat.
import { screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

describe('route guard when /me fails', () => {
  it('shows an error with Retry instead of redirecting', async () => {
    let up = false
    mockApi({
      'GET /me': () => (up ? Response.json(makeMe()) : Response.json({ error: { code: 'bad_gateway', message: 'Bad gateway' } }, { status: 502 })),
    })
    renderAt('/chat')
    expect(await screen.findByText(/can.t be reached right now/)).toBeInTheDocument()
    expect(window.location.pathname).toBe('/chat') // no redirect loop
    up = true
    screen.getByRole('button', { name: 'Retry' }).click()
    await waitFor(() => expect(screen.getByLabelText('Your question')).toBeInTheDocument())
  })

  it('a confirmed logged-out user still goes to the start page', async () => {
    mockApi({})
    renderAt('/chat')
    await waitFor(() => expect(window.location.pathname).toBe('/'))
  })
})

describe('deep links survive the login (9C2 WE7)', () => {
  it('a logged-out link to /my-escalations opens it after login', async () => {
    let loggedIn = false
    mockApi({
      'GET /me': () => (loggedIn ? Response.json(makeMe()) : Response.json({ error: { code: 'unauthorized', message: 'x' } }, { status: 401 })),
      'POST /w/cse/auth/login': () => {
        loggedIn = true
        return Response.json(makeMe())
      },
      'GET /me/escalations': () => Response.json([]),
    })
    renderAt('/my-escalations')
    await waitFor(() => expect(window.location.pathname).toBe('/'))
    window.history.pushState({}, '', '/w/cse/login')
    window.dispatchEvent(new PopStateEvent('popstate'))
    const { default: userEvent } = await import('@testing-library/user-event')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'ravi@college.edu')
    await user.type(screen.getByLabelText('Password'), 'right-password')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    await waitFor(() => expect(window.location.pathname).toBe('/my-escalations'))
  })
})
