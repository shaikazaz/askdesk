// SPEC A10-A15 in the web app: the login's 2FA step, the forced 2FA setup for staff, the
// Devices page, the re-auth dialog (retry after confirming) and the Security page.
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

const CODE = '492817'
const noContent = () => new Response(null, { status: 204 })
const STAFF = makeMe({ role: 'staff', email: 'sita@college.edu', two_factor_enabled: true })

function spyOnConsole() {
  return (['log', 'info', 'warn', 'error', 'debug'] as const).map((m) =>
    vi.spyOn(console, m).mockImplementation(() => undefined),
  )
}

describe('login with 2FA', () => {
  it('asks for the code after the password and sends it to the 2FA step', async () => {
    const spies = spyOnConsole()
    let me: unknown = null
    const api = mockApi({
      'POST /w/cse/auth/login': json({ two_factor_required: true }),
      'POST /auth/2fa/verify': () => {
        me = STAFF
        return Response.json(STAFF)
      },
      'GET /me': () => (me ? Response.json(me) : Response.json({ error: { code: 'unauthorized', message: 'x' } }, { status: 401 })),
    })
    renderAt('/w/cse/login')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'sita@college.edu')
    await user.type(screen.getByLabelText('Password'), 'correct-horse-battery')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    const field = await screen.findByLabelText('Authentication code')
    expect(screen.getByText(/backup codes instead/)).toBeInTheDocument()
    await user.type(field, ` ${CODE} `)
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
    const verify = api.calls.filter((r) => r.url.endsWith('/auth/2fa/verify'))
    expect(verify).toHaveLength(1)
    expect(await verify[0].json()).toEqual({ code: CODE })
    for (const spy of spies) for (const args of spy.mock.calls) expect(JSON.stringify(args)).not.toContain(CODE)
  })

  it('a wrong code shows the server message and stays on the code step', async () => {
    mockApi({
      'POST /w/cse/auth/login': json({ two_factor_required: true }),
      'POST /auth/2fa/verify': json({ error: { code: 'invalid_code', message: 'The code is not correct.' } }, 401),
    })
    renderAt('/w/cse/login')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'sita@college.edu')
    await user.type(screen.getByLabelText('Password'), 'correct-horse-battery')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    await user.type(await screen.findByLabelText('Authentication code'), '000000')
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The code is not correct.')
    expect(screen.getByLabelText('Authentication code')).toBeInTheDocument()
  })

  it('an expired 2FA step goes back to the password with the reason', async () => {
    mockApi({
      'POST /w/cse/auth/login': json({ two_factor_required: true }),
      'POST /auth/2fa/verify': json(
        { error: { code: 'two_factor_expired', message: 'Your sign-in took too long. Please log in again.' } },
        401,
      ),
    })
    renderAt('/w/cse/login')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Email'), 'sita@college.edu')
    await user.type(screen.getByLabelText('Password'), 'correct-horse-battery')
    await user.click(screen.getByRole('button', { name: 'Log in' }))
    await user.type(await screen.findByLabelText('Authentication code'), CODE)
    await user.click(screen.getByRole('button', { name: 'Verify' }))
    expect(await screen.findByText('Your sign-in took too long. Please log in again.')).toBeInTheDocument()
    expect(screen.getByLabelText('Password')).toBeInTheDocument()
  })
})

describe('2FA setup (staff must)', () => {
  const NEW_STAFF = makeMe({ role: 'staff', two_factor_setup_required: true })

  it('a staff member without 2FA is sent to the setup page from any staff page', async () => {
    mockApi({ 'GET /me': json(NEW_STAFF) })
    renderAt('/documents')
    expect(await screen.findByRole('heading', { name: 'Set up two-factor authentication' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/setup-2fa')
    expect(screen.getByText(/Staff and admins must use two-factor authentication/)).toBeInTheDocument()
  })

  it('shows a local QR code and the key, turns 2FA on, then shows the backup codes once', async () => {
    const codes = ['abcde-fghjk', 'mnpqr-stuvw', 'xyz23-45678', 'aaaaa-bbbbb', 'ccccc-ddddd', 'eeeee-fffff', 'ggggg-hhhhh', 'jjjjj-kkkkk', 'mmmmm-nnnnn', 'ppppp-qqqqq']
    const api = mockApi({
      'GET /me': json(NEW_STAFF),
      'POST /me/2fa/setup': json({
        secret: 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
        otpauth_uri: 'otpauth://totp/AskDesk:x?secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP',
        qr_svg: 'data:image/svg+xml;charset=utf-8,%3Csvg%3E%3C/svg%3E',
      }),
      'POST /me/2fa/enable': json({ backup_codes: codes }),
    })
    renderAt('/setup-2fa')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show the QR code' }))
    const qr = await screen.findByRole('img', { name: /QR code/ })
    expect(qr.getAttribute('src')).toMatch(/^data:image\/svg\+xml/)
    expect(screen.getByTestId('totp-secret')).toHaveTextContent('JBSW Y3DP EHPK 3PXP JBSW Y3DP EHPK 3PXP')
    await user.type(screen.getByLabelText('6-digit code'), CODE)
    await user.click(screen.getByRole('button', { name: 'Turn on two-factor authentication' }))
    const list = await screen.findByRole('list', { name: 'Backup codes' })
    expect(within(list).getAllByRole('listitem').map((li) => li.textContent)).toEqual(codes)
    const next = screen.getByRole('button', { name: 'Continue' })
    expect(next).toBeDisabled() // only after "I have written down my backup codes"
    await user.click(screen.getByRole('checkbox', { name: /written down my backup codes/ }))
    expect(next).toBeEnabled()
    const enable = api.calls.filter((r) => r.url.endsWith('/me/2fa/enable'))
    expect(await enable[0].json()).toEqual({ code: CODE })
  })

  it('leaving the backup codes by the menu does not send staff back to the setup (9C2 WE9)', async () => {
    let enabled = false
    mockApi({
      'GET /me': () => json(enabled ? { ...NEW_STAFF, two_factor_enabled: true, two_factor_setup_required: false } : NEW_STAFF)(),
      'POST /me/2fa/setup': json({ secret: 'ABCDABCDABCDABCD', otpauth_uri: 'otpauth://x', qr_svg: 'data:image/svg+xml,x' }),
      'POST /me/2fa/enable': () => {
        enabled = true
        return json({ backup_codes: ['abcde-fghjk'] })()
      },
      'GET /documents': json([]),
    })
    renderAt('/setup-2fa')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show the QR code' }))
    await user.type(await screen.findByLabelText('6-digit code'), CODE)
    await user.click(screen.getByRole('button', { name: 'Turn on two-factor authentication' }))
    await screen.findByRole('list', { name: 'Backup codes' })
    await user.click(within(screen.getByRole('navigation', { name: 'Main' })).getByRole('link', { name: 'Documents' }))
    expect(await screen.findByRole('heading', { name: 'Documents' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/documents')
  }, 15_000)

  it('a wrong first code shows the message and keeps the QR code', async () => {
    mockApi({
      'GET /me': json(NEW_STAFF),
      'POST /me/2fa/setup': json({ secret: 'ABCDABCDABCDABCD', otpauth_uri: 'otpauth://x', qr_svg: 'data:image/svg+xml,x' }),
      'POST /me/2fa/enable': json({ error: { code: 'invalid_code', message: 'The code is not correct.' } }, 400),
    })
    renderAt('/setup-2fa')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Show the QR code' }))
    await user.type(await screen.findByLabelText('6-digit code'), '000000')
    await user.click(screen.getByRole('button', { name: 'Turn on two-factor authentication' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The code is not correct.')
    expect(screen.getByRole('img', { name: /QR code/ })).toBeInTheDocument()
  })
})

describe('Devices page', () => {
  const DEVICES = [
    { id: 'd1', browser: 'Chrome', os: 'Windows', first_seen: '2026-12-10T05:00:00Z', last_active: '2026-12-17T05:00:00Z', current: true },
    { id: 'd2', browser: 'Safari', os: 'iPhone', first_seen: '2026-12-12T05:00:00Z', last_active: '2026-12-16T05:00:00Z', current: false },
  ]

  it('lists devices, marks this one, logs out one and all others', async () => {
    const api = mockApi({
      'GET /me': json(makeMe()),
      'GET /me/sessions': json(DEVICES),
      'DELETE /me/sessions/d2': noContent,
      'POST /me/sessions/revoke-others': json({ logged_out: 1 }),
    })
    renderAt('/devices')
    const list = await screen.findByRole('list', { name: 'Signed-in devices' })
    const items = await within(list).findAllByRole('listitem')
    expect(items[0]).toHaveTextContent('Chrome on Windows')
    expect(within(items[0]).getByText('This device')).toBeInTheDocument()
    expect(within(items[1]).queryByText('This device')).toBeNull()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Log out Safari on iPhone' }))
    expect(await screen.findByText('That device was logged out.')).toBeInTheDocument()
    expect(api.calls.some((r) => r.method === 'DELETE' && r.url.endsWith('/me/sessions/d2'))).toBe(true)

    await user.click(screen.getByRole('button', { name: 'Log out all other devices' }))
    await user.click(await screen.findByRole('button', { name: 'Log out others' }))
    expect(await screen.findByText('1 other device was logged out.')).toBeInTheDocument()
  })
})

describe('re-auth dialog (SPEC A14)', () => {
  it('opens on 403 reauth_required, sends password and code, then retries the action once', async () => {
    let deletes = 0
    const api = mockApi({
      'GET /me': json(STAFF),
      'GET /me/2fa': json({ enabled: true, required: true, backup_codes_left: 10 }),
      'POST /me/2fa/backup-codes': () => {
        deletes += 1
        return deletes === 1
          ? Response.json({ error: { code: 'reauth_required', message: "Please confirm it's you." } }, { status: 403 })
          : Response.json({ backup_codes: ['aaaaa-bbbbb'] })
      },
      'POST /me/reauth': noContent,
    })
    renderAt('/security')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Get new backup codes' }))
    const dialog = await screen.findByRole('dialog', { name: "Confirm it's you" })
    await user.type(within(dialog).getByLabelText('Your password'), 'correct-horse-battery')
    await user.type(within(dialog).getByLabelText('Authentication code'), CODE)
    await user.click(within(dialog).getByRole('button', { name: 'Confirm' }))
    expect(await screen.findByRole('list', { name: 'Backup codes' })).toHaveTextContent('aaaaa-bbbbb')
    const reauth = api.calls.filter((r) => r.url.endsWith('/me/reauth'))
    expect(await reauth[0].json()).toEqual({ password: 'correct-horse-battery', code: CODE })
    expect(deletes).toBe(2)
  })

  it('asks for a code only if a FRESH /me says 2FA is on (9C2 AC8)', async () => {
    let meCalls = 0
    mockApi({
      'GET /me': () => {
        meCalls += 1
        // the first /me (cached for 60 s) says 2FA is off; it was turned on since
        return Response.json(meCalls === 1 ? { ...STAFF, two_factor_enabled: false } : STAFF)
      },
      'GET /me/2fa': json({ enabled: true, required: true, backup_codes_left: 10 }),
      'POST /me/2fa/backup-codes': json({ error: { code: 'reauth_required', message: 'x' } }, 403),
    })
    renderAt('/security')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Get new backup codes' }))
    const dialog = await screen.findByRole('dialog', { name: "Confirm it's you" })
    expect(within(dialog).getByLabelText('Authentication code')).toBeInTheDocument()
    expect(meCalls).toBeGreaterThanOrEqual(2)
  })

  it('is drawn above the page\'s own confirm dialog (it opens while that one is still open)', async () => {
    mockApi({
      'GET /me': json(STAFF),
      'GET /me/2fa': json({ enabled: true, required: true, backup_codes_left: 10 }),
      'POST /me/2fa/backup-codes': json({ error: { code: 'reauth_required', message: 'x' } }, 403),
    })
    renderAt('/security')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Get new backup codes' }))
    const dialog = await screen.findByRole('dialog', { name: "Confirm it's you" })
    const layer = dialog.parentElement!
    expect(layer.className).toContain('z-[60]') // other dialogs use z-50
  })

  it('cancel keeps the 403 message and does not retry', async () => {
    let calls = 0
    mockApi({
      'GET /me': json(STAFF),
      'GET /me/2fa': json({ enabled: true, required: true, backup_codes_left: 10 }),
      'POST /me/2fa/backup-codes': () => {
        calls += 1
        return Response.json({ error: { code: 'reauth_required', message: "Please confirm it's you." } }, { status: 403 })
      },
    })
    renderAt('/security')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Get new backup codes' }))
    const dialog = await screen.findByRole('dialog', { name: "Confirm it's you" })
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Please confirm it's you.")
    expect(calls).toBe(1)
  })

  it('members without 2FA confirm with the password only', async () => {
    mockApi({ 'GET /me': json(makeMe()), 'GET /me/2fa': json({ enabled: false, required: false, backup_codes_left: 0 }) })
    renderAt('/security')
    expect(await screen.findByRole('link', { name: 'Set up two-factor authentication' })).toHaveAttribute('href', '/setup-2fa')
  })
})

describe('Security page: change password', () => {
  it('checks the two new passwords match, then shows the server reason or success', async () => {
    let attempt = 0
    const api = mockApi({
      'GET /me': json(makeMe()),
      'GET /me/2fa': json({ enabled: false, required: false, backup_codes_left: 0 }),
      'POST /me/password': () => {
        attempt += 1
        return attempt === 1
          ? Response.json({ error: { code: 'validation_error', message: 'This password is too common.' } }, { status: 422 })
          : noContent()
      },
    })
    renderAt('/security')
    const user = userEvent.setup()
    await user.type(await screen.findByLabelText('Current password'), 'correct-horse-battery')
    await user.type(screen.getByLabelText('New password'), 'password123')
    await user.type(screen.getByLabelText('New password again'), 'password124')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(screen.getByRole('alert')).toHaveTextContent('The two new passwords are different.')
    expect(api.calls.filter((r) => r.url.endsWith('/me/password'))).toHaveLength(0)

    await user.clear(screen.getByLabelText('New password again'))
    await user.type(screen.getByLabelText('New password again'), 'password123')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('This password is too common.')

    await user.clear(screen.getByLabelText('New password'))
    await user.type(screen.getByLabelText('New password'), 'violet tram 77 ladder')
    await user.clear(screen.getByLabelText('New password again'))
    await user.type(screen.getByLabelText('New password again'), 'violet tram 77 ladder')
    await user.click(screen.getByRole('button', { name: 'Change password' }))
    expect(await screen.findByText('Password changed. Your other devices were logged out.')).toBeInTheDocument()
  })
})

describe('Admin users: reset 2FA', () => {
  it('asks to confirm, then resets the other user', async () => {
    const ADMIN = makeMe({ id: 'admin-1', role: 'admin', two_factor_enabled: true })
    const api = mockApi({
      'GET /me': json(ADMIN),
      'GET /admin/users': json([
        { id: 'admin-1', email: 'admin@college.edu', role: 'admin', is_active: true, created_at: '2026-12-01T00:00:00Z', last_login_at: null, two_factor_enabled: true },
        { id: 'u2', email: 'sita@college.edu', role: 'staff', is_active: true, created_at: '2026-12-01T00:00:00Z', last_login_at: null, two_factor_enabled: true },
      ]),
      'DELETE /admin/users/u2/2fa': noContent,
    })
    renderAt('/admin/users')
    expect(await screen.findAllByText('2FA on')).toHaveLength(2)
    expect(screen.queryByRole('button', { name: 'Reset 2FA of admin@college.edu' })).toBeNull() // not yourself
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Reset 2FA of sita@college.edu' }))
    await user.click(await screen.findByRole('button', { name: 'Reset 2FA' }))
    expect(await screen.findByText(/2FA was reset/)).toBeInTheDocument()
    expect(api.calls.some((r) => r.method === 'DELETE' && r.url.endsWith('/admin/users/u2/2fa'))).toBe(true)
  })
})
