// SPEC I4: "Delete my data" on the Account page.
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
    renderAt('/account')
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
    renderAt('/account')
    const section = await screen.findByRole('region', { name: 'Delete my data' })
    const user = userEvent.setup()
    await user.type(within(section).getByLabelText('Type DELETE to confirm'), 'DELETE')
    await user.click(within(section).getByRole('button', { name: 'Delete my data' }))
    expect(await within(section).findByText(/at least one admin/)).toBeInTheDocument()
    expect(window.location.pathname).toBe('/account')
  })
})
