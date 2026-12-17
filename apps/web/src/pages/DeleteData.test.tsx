// SPEC I4: "Delete my data" on the Security page and "Delete user data" for admins.
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const TWO_FA_OFF = json({ enabled: false, required: false, backup_codes_left: 0 })

describe('delete my data', () => {
  it('needs the typed word, then deletes and shows the login page with a message', async () => {
    const api = mockApi({
      'GET /me': json(makeMe()),
      'GET /me/2fa': TWO_FA_OFF,
      'DELETE /me': () => new Response(null, { status: 204 }),
    })
    renderAt('/security')
    const section = await screen.findByRole('region', { name: 'Delete my data' })
    const button = within(section).getByRole('button', { name: 'Delete my data' })
    expect(button).toBeDisabled()
    const user = userEvent.setup()
    await user.type(within(section).getByLabelText('Type DELETE to confirm'), 'delete')
    expect(button).toBeDisabled() // exact word, capital letters
    await user.clear(within(section).getByLabelText('Type DELETE to confirm'))
    await user.type(within(section).getByLabelText('Type DELETE to confirm'), 'DELETE')
    await user.click(button)
    await waitFor(() => expect(window.location.pathname).toBe('/w/cse/login'))
    expect(await screen.findByText(/Your data was deleted/)).toBeInTheDocument()
    expect(api.calls.filter((r) => r.method === 'DELETE' && r.url.endsWith('/me'))).toHaveLength(1)
  })

  it('shows the server refusal (last admin) and stays on the page', async () => {
    mockApi({
      'GET /me': json(makeMe({ role: 'admin', two_factor_enabled: true })),
      'GET /me/2fa': json({ enabled: true, required: true, backup_codes_left: 10 }),
      'DELETE /me': json(
        { error: { code: 'last_admin', message: 'A workspace needs at least one admin. Make someone else admin first.' } },
        409,
      ),
    })
    renderAt('/security')
    const section = await screen.findByRole('region', { name: 'Delete my data' })
    const user = userEvent.setup()
    await user.type(within(section).getByLabelText('Type DELETE to confirm'), 'DELETE')
    await user.click(within(section).getByRole('button', { name: 'Delete my data' }))
    expect(await within(section).findByText(/at least one admin/)).toBeInTheDocument()
    expect(window.location.pathname).toBe('/security')
  })
})

describe('admin: delete user data', () => {
  const ADMIN = makeMe({ id: 'admin-1', role: 'admin', email: 'admin@college.edu', two_factor_enabled: true })
  const people = [
    { id: 'admin-1', email: 'admin@college.edu', role: 'admin', is_active: true, created_at: '2026-12-01T00:00:00Z', last_login_at: null, two_factor_enabled: true },
    { id: 'u2', email: 'priya@college.edu', role: 'member', is_active: true, created_at: '2026-12-01T00:00:00Z', last_login_at: null, two_factor_enabled: false },
  ]

  it('asks first, then deletes; never offered for yourself', async () => {
    const api = mockApi({
      'GET /me': json(ADMIN),
      'GET /admin/users': json(people),
      'DELETE /admin/users/u2/data': () => new Response(null, { status: 204 }),
    })
    renderAt('/admin/users')
    const button = await screen.findByRole('button', { name: 'Delete user data of priya@college.edu' })
    expect(screen.queryByRole('button', { name: 'Delete user data of admin@college.edu' })).toBeNull()
    const user = userEvent.setup()
    await user.click(button)
    const dialog = screen.getByRole('dialog', { name: /Delete the data of priya@college.edu/ })
    await user.click(within(dialog).getByRole('button', { name: 'Delete user data' }))
    expect(await screen.findByText(/Their data was deleted/)).toBeInTheDocument()
    expect(api.calls.filter((r) => r.method === 'DELETE')).toHaveLength(1)
  })

  it('cancel deletes nothing', async () => {
    const api = mockApi({ 'GET /me': json(ADMIN), 'GET /admin/users': json(people) })
    renderAt('/admin/users')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Delete user data of priya@college.edu' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    expect(api.calls.filter((r) => r.method === 'DELETE')).toHaveLength(0)
  })
})
