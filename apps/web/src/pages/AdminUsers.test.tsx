import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { UserOut } from '../api/client'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const ADMIN = makeMe({ id: 'admin-1', role: 'admin', email: 'admin@college.edu' })
const user = (o: Partial<UserOut>): UserOut => ({
  id: 'u2',
  email: 'priya@college.edu',
  role: 'member',
  is_active: true,
  created_at: '2026-12-01T00:00:00Z',
  last_login_at: null,
  two_factor_enabled: false,
  ...o,
})

describe('admin users page', () => {
  it('lists users and changes a role after confirming', async () => {
    let body: unknown = null
    mockApi({
      'GET /me': json(ADMIN),
      'GET /admin/users': json([
        user({ id: 'admin-1', email: 'admin@college.edu', role: 'admin', last_login_at: '2026-12-15T10:00:00Z' }),
        user({}),
        user({ id: 'u3', email: 'new@college.edu', is_active: false }),
      ]),
      'PATCH /admin/users/u2': async (req) => {
        body = await req.json()
        return Response.json(user({ role: 'staff' }))
      },
    })
    renderAt('/admin/users')
    expect(await screen.findByText('(you)')).toBeInTheDocument()
    expect(screen.getByText('Email not confirmed')).toBeInTheDocument()
    const user1 = userEvent.setup()
    await user1.selectOptions(screen.getByLabelText('Role of priya@college.edu'), 'staff')
    const dialog = screen.getByRole('dialog', { name: 'Make priya@college.edu staff?' })
    expect(dialog).toHaveTextContent('can also upload, publish and manage documents')
    await user1.click(within(dialog).getByRole('button', { name: 'Change role' }))
    await waitFor(() => expect(body).toEqual({ role: 'staff' }))
  })

  it('cancel sends nothing', async () => {
    const api = mockApi({ 'GET /me': json(ADMIN), 'GET /admin/users': json([user({})]) })
    renderAt('/admin/users')
    const u = userEvent.setup()
    await u.selectOptions(await screen.findByLabelText('Role of priya@college.edu'), 'admin')
    await u.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    expect(api.calls.filter((r) => r.method === 'PATCH')).toHaveLength(0)
  })

  it('shows the last-admin refusal and warns before demoting yourself', async () => {
    mockApi({
      'GET /me': json(ADMIN),
      'GET /admin/users': json([user({ id: 'admin-1', email: 'admin@college.edu', role: 'admin' })]),
      'PATCH /admin/users/admin-1': json({ error: { code: 'last_admin', message: 'A workspace needs at least one admin.' } }, 409),
    })
    renderAt('/admin/users')
    const u = userEvent.setup()
    await u.selectOptions(await screen.findByLabelText('Role of admin@college.edu'), 'member')
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('You will lose admin access yourself.')
    await u.click(within(dialog).getByRole('button', { name: 'Change role' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('A workspace needs at least one admin.')
  })

  it('demoting yourself updates your own menu at once (9C2 WE8)', async () => {
    let role: 'admin' | 'staff' = 'admin'
    const api = mockApi({
      'GET /me': () => json(makeMe({ ...ADMIN, role }))(),
      'GET /admin/users': json([
        user({ id: 'admin-1', email: 'admin@college.edu', role: 'admin' }),
        user({ id: 'u9', email: 'other@college.edu', role: 'admin' }),
      ]),
      'PATCH /admin/users/admin-1': () => {
        role = 'staff'
        return json(user({ id: 'admin-1', email: 'admin@college.edu', role: 'staff' }))()
      },
    })
    renderAt('/admin/users')
    const u = userEvent.setup()
    await u.selectOptions(await screen.findByLabelText('Role of admin@college.edu'), 'staff')
    const before = api.calls.filter((r) => r.method === 'GET' && new URL(r.url).pathname.endsWith('/me')).length
    await u.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Change role' }))
    await waitFor(() =>
      expect(api.calls.filter((r) => r.method === 'GET' && new URL(r.url).pathname.endsWith('/me')).length).toBeGreaterThan(before),
    )
  })

  it('staff cannot open the page', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'staff' })) })
    renderAt('/admin/users')
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
  })
})
