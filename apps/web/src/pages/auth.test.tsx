import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  resetHttpStateForTests()
  localStorage.clear()
})

const TOKEN = 'secret-token-abc123'

function spyOnConsole() {
  return (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) =>
    vi.spyOn(console, m).mockImplementation(() => undefined),
  )
}

function neverLogged(spies: ReturnType<typeof spyOnConsole>, secret: string) {
  for (const spy of spies) {
    for (const args of spy.mock.calls) expect(JSON.stringify(args)).not.toContain(secret)
  }
}

describe('verify email page (/verify-email#token=...)', () => {
  it('sends the fragment token once, removes it from the URL and never logs it', async () => {
    const spies = spyOnConsole()
    const api = mockApi({ 'POST /auth/verify-email': json({ status: 'verified' }) })
    localStorage.setItem('askdesk.workspace', 'cse')
    renderAt(`/verify-email#token=${TOKEN}`)
    expect(await screen.findByText('Your email is confirmed. You can log in now.')).toBeInTheDocument()
    const posts = api.calls.filter((r) => r.url.endsWith('/auth/verify-email'))
    expect(posts).toHaveLength(1) // StrictMode runs effects twice: still one request
    expect(await posts[0].json()).toEqual({ token: TOKEN })
    expect(window.location.hash).toBe('')
    expect(window.location.href).not.toContain(TOKEN)
    expect(screen.getByRole('link', { name: 'Log in' })).toHaveAttribute('href', '/w/cse/login')
    neverLogged(spies, TOKEN)
  })

  it('shows the server message for a used or expired link', async () => {
    mockApi({
      'POST /auth/verify-email': json(
        { error: { code: 'invalid_token', message: 'This link is invalid or has expired.' } },
        400,
      ),
    })
    renderAt(`/verify-email#token=${TOKEN}`)
    expect(await screen.findByRole('alert')).toHaveTextContent('This link is invalid or has expired.')
  })

  it('a link without a token sends nothing', async () => {
    const api = mockApi({})
    renderAt('/verify-email')
    expect(await screen.findByRole('alert')).toHaveTextContent('This link is not complete')
    expect(api.calls.filter((r) => r.url.includes('verify-email'))).toHaveLength(0)
  })

  it('the token is never sent as a query string', async () => {
    const api = mockApi({ 'POST /auth/verify-email': json({ status: 'verified' }) })
    renderAt(`/verify-email#token=${TOKEN}`)
    await screen.findByText(/Your email is confirmed/)
    for (const call of api.calls) expect(call.url).not.toContain(TOKEN)
  })
})

describe('reset password page (/reset-password#token=...)', () => {
  it('checks both passwords match, then sends token and password', async () => {
    const spies = spyOnConsole()
    const api = mockApi({ 'POST /auth/password-reset/confirm': () => new Response(null, { status: 204 }) })
    renderAt(`/reset-password#token=${TOKEN}`)
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('New password'), 'new-password-123')
    await user.type(screen.getByLabelText('New password again'), 'different-123')
    await user.click(screen.getByRole('button', { name: 'Save new password' }))
    expect(screen.getByRole('alert')).toHaveTextContent('The two passwords are different.')
    expect(api.calls.filter((r) => r.url.includes('password-reset'))).toHaveLength(0)

    await user.clear(screen.getByLabelText('New password again'))
    await user.type(screen.getByLabelText('New password again'), 'new-password-123')
    await user.click(screen.getByRole('button', { name: 'Save new password' }))
    expect(await screen.findByText(/Your password is changed/)).toBeInTheDocument()
    const sent = api.calls.find((r) => r.url.endsWith('/auth/password-reset/confirm'))!
    expect(await sent.json()).toEqual({ token: TOKEN, password: 'new-password-123' })
    expect(window.location.hash).toBe('')
    neverLogged(spies, TOKEN)
  })
})

describe('login, sign-up and forgot password', () => {
  it('a wrong password shows the generic server message', async () => {
    mockApi({
      'POST /w/cse/auth/login': json(
        { error: { code: 'invalid_credentials', message: 'Email or password is incorrect.' } },
        401,
      ),
    })
    renderAt('/w/cse/login')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'ravi@college.edu')
    await user.type(screen.getByLabelText('Password'), 'wrong-password')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Email or password is incorrect.')
  })

  it('logging in opens the chat and remembers the workspace', async () => {
    const me = makeMe()
    mockApi({ 'POST /w/cse/auth/login': json(me), 'GET /me': json(me) })
    renderAt('/w/cse/login')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'ravi@college.edu')
    await user.type(screen.getByLabelText('Password'), 'right-password')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
    expect(localStorage.getItem('askdesk.workspace')).toBe('cse')
  })

  it('sign-up shows "check your email"', async () => {
    mockApi({
      'POST /w/cse/auth/signup': json(
        { status: 'accepted', message: 'If this email can be used, we have sent a link to it.' },
        202,
      ),
    })
    renderAt('/w/cse/signup')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('College email'), 'new@college.edu')
    await user.type(screen.getByLabelText('Password'), 'long-enough-pw')
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
  })

  it('forgot password always shows the same message', async () => {
    mockApi({
      'POST /w/cse/auth/password-reset': json({ status: 'accepted', message: 'If this email can be used, we have sent a link to it.' }, 202),
    })
    renderAt('/w/cse/forgot-password')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'who@college.edu')
    await user.click(screen.getByRole('button', { name: 'Send reset link' }))
    expect(await screen.findByRole('status')).toHaveTextContent('If this email can be used')
  })
})

describe('start page and route guards', () => {
  it('has one main landmark, the workspace form and the demo button', async () => {
    mockApi({})
    renderAt('/')
    expect(await screen.findByRole('heading', { level: 1, name: 'AskDesk' })).toBeInTheDocument()
    expect(screen.getAllByRole('main')).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Try the demo' })).toBeInTheDocument()
  })

  it('a bad workspace code is refused; a good one opens its login page', async () => {
    mockApi({})
    renderAt('/')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Workspace code'), 'Not A Slug!')
    await user.click(screen.getByRole('button', { name: 'Continue to log in' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter your workspace code')
    await user.clear(screen.getByLabelText('Workspace code'))
    await user.type(screen.getByLabelText('Workspace code'), 'CSE')
    await user.click(screen.getByRole('button', { name: 'Continue to log in' }))
    await waitFor(() => expect(window.location.pathname).toBe('/w/cse/login'))
  })

  it('"Try the demo" starts a guest session and opens the chat', async () => {
    const guest = makeMe({
      is_guest: true,
      email: 'guest-x@guest.invalid',
      guest_expires_at: new Date(Date.now() + 7_200_000).toISOString(),
      workspace: { slug: 'demo', name: 'AskDesk Demo', is_demo: true, example_questions: [] },
    })
    let started = false
    const api = mockApi({
      'POST /auth/guest': () => {
        started = true
        return Response.json(guest, { status: 201 })
      },
      'GET /me': () =>
        started ? Response.json(guest) : Response.json({ error: { code: 'unauthorized' } }, { status: 401 }),
    })
    renderAt('/')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Try the demo' }))
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
    expect(await screen.findByText(/Demo session: public sample documents only/)).toBeInTheDocument()
    expect(api.calls.some((r) => r.url.endsWith('/auth/guest') && r.method === 'POST')).toBe(true)
  })

  it('a logged-out visitor of /chat is sent to the start page', async () => {
    mockApi({})
    renderAt('/chat')
    await waitFor(() => expect(window.location.pathname).toBe('/'))
  })

  it('a member opening /documents is sent to the chat', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member' })) })
    renderAt('/documents')
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
  })
})

describe('menu', () => {
  it('staff see Documents, Escalations and Approvals; Insights is still "coming soon"', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'GET /documents': json([]) })
    renderAt('/documents')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getByRole('link', { name: 'Documents' })).toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: 'Escalations' })).toHaveAttribute('href', '/escalations')
    expect(within(nav).getByRole('link', { name: 'Approvals' })).toHaveAttribute('href', '/approvals')
    expect(within(nav).getByRole('link', { name: 'Glossary' })).toHaveAttribute('href', '/glossary')
    const insights = within(nav).getByText('Insights').closest('[aria-disabled]')
    expect(insights).toHaveAttribute('aria-disabled', 'true')
    expect(within(nav).queryByRole('link', { name: /Insights/ })).toBeNull()
    expect(within(nav).queryByRole('link', { name: 'Users' })).toBeNull()
  })

  it('members see Ask and My escalations only', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member' })) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getAllByRole('link').map((a) => a.textContent)).toEqual(['Ask', 'My escalations'])
    expect(within(nav).queryByText('Escalations')).toBeNull()
  })

  it('demo guests only see Ask (no coordinator: they have no email)', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member', is_guest: true, guest_expires_at: '2026-12-16T12:00:00Z' })) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getAllByRole('link').map((a) => a.textContent)).toEqual(['Ask'])
    expect(screen.queryByRole('button', { name: 'Ask a coordinator' })).toBeNull()
  })

  it('admins also see Users', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'admin' })) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getByRole('link', { name: 'Users' })).toHaveAttribute('href', '/admin/users')
  })
})
