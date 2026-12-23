import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { rememberWorkspace } from '../auth/session'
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
  // 9C Q6: the password is chosen here; the token goes in the body, once.
  async function choose(password = 'my-new-pass-123', again = password) {
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Password'), password)
    await user.type(screen.getByLabelText('Password again'), again)
    await user.click(screen.getByRole('button', { name: 'Create account' }))
    return user
  }

  it('sends the fragment token with the chosen password, removes it from the URL and never logs it', async () => {
    const spies = spyOnConsole()
    const api = mockApi({ 'POST /auth/verify-email': json({ status: 'verified' }) })
    localStorage.setItem('askdesk.workspace', 'cse')
    renderAt(`/verify-email#token=${TOKEN}`)
    expect(window.location.hash).toBe('')
    await choose()
    expect(await screen.findByText(/Your email is confirmed and your password is set/)).toBeInTheDocument()
    const posts = api.calls.filter((r) => r.url.endsWith('/auth/verify-email'))
    expect(posts).toHaveLength(1)
    expect(await posts[0].json()).toEqual({ token: TOKEN, password: 'my-new-pass-123' })
    expect(window.location.href).not.toContain(TOKEN)
    expect(screen.getByRole('link', { name: 'Log in' })).toHaveAttribute('href', '/w/cse/login')
    neverLogged(spies, TOKEN)
  })

  it('checks that both passwords match before sending', async () => {
    const api = mockApi({ 'POST /auth/verify-email': json({ status: 'verified' }) })
    renderAt(`/verify-email#token=${TOKEN}`)
    await choose('my-new-pass-123', 'different-pass-1')
    expect(screen.getByRole('alert')).toHaveTextContent('The two passwords are different.')
    expect(api.calls.filter((r) => r.url.includes('verify-email'))).toHaveLength(0)
  })

  it('shows the server message for a used or expired link', async () => {
    mockApi({
      'POST /auth/verify-email': json(
        { error: { code: 'invalid_token', message: 'This link is invalid or has expired.' } },
        400,
      ),
    })
    renderAt(`/verify-email#token=${TOKEN}`)
    await choose()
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
    await choose()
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

  it('sign-up asks only the email, names the domain, and offers Resend', async () => {
    // 9C Q6 + ST12
    const api = mockApi({
      'GET /w/cse/public': json({ slug: 'cse', name: 'CSE Dept', email_domain: 'college.edu', signup_open: true }),
      'POST /w/cse/auth/signup': json(
        { status: 'accepted', message: 'If this email can be used, we have sent a link to it.' },
        202,
      ),
    })
    renderAt('/w/cse/signup')
    const user = userEvent.setup()
    const field = await screen.findByLabelText('College email')
    expect(await screen.findByText(/Use your @college.edu email/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
    await user.type(field, 'new@college.edu')
    await user.click(screen.getByRole('button', { name: 'Send the link' }))
    expect(await screen.findByRole('heading', { name: 'Check your email' })).toBeInTheDocument()
    expect(screen.getByText(/Check Spam; the link is valid for 24 hours/)).toBeInTheDocument()
    const sent = api.calls.find((r) => r.url.endsWith('/auth/signup'))!
    expect(await sent.json()).toEqual({ email: 'new@college.edu' })
    await user.click(screen.getByRole('button', { name: 'Resend the link' }))
    expect(await screen.findByText(/A new link is on its way/)).toBeInTheDocument()
    expect(api.calls.filter((r) => r.url.endsWith('/auth/signup'))).toHaveLength(2)
  })

  it('"confirm your email first" on login offers Resend instead of a dead end', async () => {
    mockApi({
      'POST /w/cse/auth/login': json(
        { error: { code: 'email_not_verified', message: 'Please confirm your email first. Check your inbox for the link.' } },
        403,
      ),
    })
    renderAt('/w/cse/login')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'old@college.edu')
    await user.type(screen.getByLabelText('Password'), 'some-password-1')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    expect(await screen.findByRole('button', { name: 'Resend the link' })).toBeInTheDocument()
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

  it('a bad department code is refused; a good one opens its login page', async () => {
    mockApi({})
    renderAt('/')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Department code'), 'Not A Slug!')
    await user.click(screen.getByRole('button', { name: 'Continue to log in' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Enter your department code')
    await user.clear(screen.getByLabelText('Department code'))
    await user.type(screen.getByLabelText('Department code'), 'CSE')
    await user.click(screen.getByRole('button', { name: 'Continue to log in' }))
    await waitFor(() => expect(window.location.pathname).toBe('/w/cse/login'))
  })

  it('a returning student opens their department in one tap (9D ST11)', async () => {
    rememberWorkspace('cse')
    mockApi({})
    renderAt('/')
    const link = await screen.findByRole('link', { name: 'Log in to CSE' })
    expect(link).toHaveAttribute('href', '/w/cse/login')
    expect(screen.getByLabelText('Another department code')).toHaveValue('')
  })

  it('the start page example is the chat answer itself; its source opens the real sentence (9D)', async () => {
    mockApi({})
    renderAt('/')
    const example = await screen.findByRole('figure', { name: 'An example answer' })
    const user = userEvent.setup()
    await user.click(within(example).getAllByRole('button', { name: /^Source 1 from Examination Rules 2026 \(Revised\)/ })[0])
    const dialog = await screen.findByRole('dialog', { name: 'Source 1' })
    expect(within(dialog).getByText(/more than 10 minutes after the start/, { selector: 'mark' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('a first visit has no department link, only the code field', async () => {
    mockApi({})
    renderAt('/')
    await screen.findByLabelText('Department code')
    expect(screen.queryByRole('link', { name: /^Log in to / })).toBeNull()
  })

  it('"Try the demo" starts a guest session and opens the chat', async () => {
    const guest = makeMe({
      is_guest: true,
      email: 'guest-x@guest.invalid',
      guest_expires_at: new Date(Date.now() + 7_200_000).toISOString(),
      workspace: { slug: 'demo', name: 'AskDesk Demo', is_demo: true, example_questions: [], demo_today: '2026-12-17' },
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
    const banner = await screen.findByText(/Demo session: public sample documents only/)
    expect(banner).toHaveTextContent("Fictional college. Don't type real personal information.") // 9E E4
    expect(banner).toHaveTextContent('Demo date: 17 Dec 2026.') // 9F: the demo's fixed date
    expect(screen.getByText(/Try these\. Each shows a different feature/)).toBeInTheDocument()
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
  it('staff see Documents, Escalations, Approvals, Glossary and Insights (SPEC G2)', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'GET /documents': json([]) })
    renderAt('/documents')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getByRole('link', { name: 'Documents' })).toBeInTheDocument()
    expect(within(nav).getByRole('link', { name: 'Escalations' })).toHaveAttribute('href', '/escalations')
    expect(within(nav).getByRole('link', { name: 'Approvals' })).toHaveAttribute('href', '/approvals')
    expect(within(nav).getByRole('link', { name: 'Glossary' })).toHaveAttribute('href', '/glossary')
    expect(within(nav).getByRole('link', { name: 'Insights' })).toHaveAttribute('href', '/insights')
    expect(within(nav).queryByRole('link', { name: 'Users' })).toBeNull()
  })

  it('members see no staff pages', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member' })) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getAllByRole('link').map((a) => a.textContent)).toEqual([
      'Ask',
      'Past chats', // D84
      'Library', // D84
      'My questions to coordinators', // 9D ST11
      'Devices',
      'Security',
      'Privacy',
    ])
    expect(within(nav).queryByText('Escalations')).toBeNull()
  })

  it('demo guests only see Ask (no coordinator: they have no email)', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member', is_guest: true, guest_expires_at: '2026-12-16T12:00:00Z' })) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getAllByRole('link').map((a) => a.textContent)).toEqual(['Ask', 'Past chats', 'Library', 'Privacy'])
    expect(screen.queryByRole('button', { name: 'Ask a coordinator' })).toBeNull()
  })

  it('admins also see Users', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'admin' })) })
    renderAt('/chat')
    const nav = (await screen.findAllByRole('navigation', { name: 'Main' }))[0]
    expect(within(nav).getByRole('link', { name: 'Users' })).toHaveAttribute('href', '/admin/users')
  })
})
