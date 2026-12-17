// 9E E1: the branch profile (two taps in the chat, the account page), the admin's college
// settings, "applies to" on uploads and on sources.
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import type { Me } from '../api/client'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const OPTIONS = { programmes: ['CSE', 'ECE', 'ME'], years: [1, 2, 3, 4], levels: ['UG', 'PG'] as ('UG' | 'PG')[] }
type Profile = NonNullable<Me['profile']>
const EMPTY: Profile = { programme: null, year: null, level: null, asked: false }

function student(profile: Profile = EMPTY, role: Me['role'] = 'member'): Me {
  return makeMe({
    role,
    two_factor_enabled: role !== 'member',
    workspace: { slug: 'cse', name: 'Demo College', is_demo: false, example_questions: [], profile_options: OPTIONS },
    profile,
  })
}

const bodyOf = async (calls: Request[], path: string) =>
  Promise.all(calls.filter((c) => c.url.endsWith(path) && c.method !== 'GET').map((c) => c.clone().json()))

describe('the branch question in the chat', () => {
  it('two taps: branch, then year; it is then one line with Change', async () => {
    const after = student({ programme: 'ECE', year: 2, level: null, asked: true })
    const api = mockApi({ 'GET /me': json(student()), 'PATCH /me/profile': json(after) })
    renderAt('/chat')
    const card = await screen.findByRole('region', { name: 'Which branch are you in?' })
    const user = userEvent.setup()
    await user.click(within(card).getByRole('button', { name: 'ECE' }))
    await user.click(await screen.findByRole('button', { name: '2nd year' }))
    expect(await screen.findByText('Your branch: ECE, 2nd year')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Change' })).toBeInTheDocument()
    expect(await bodyOf(api.calls, '/me/profile')).toEqual([{ programme: 'ECE', year: 2 }])
  })

  it('Skip asks nothing more and sends no branch', async () => {
    const api = mockApi({ 'GET /me': json(student()), 'PATCH /me/profile': json(student({ ...EMPTY, asked: true })) })
    renderAt('/chat')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Skip' }))
    expect(await screen.findByText('No branch set')).toBeInTheDocument()
    expect(await bodyOf(api.calls, '/me/profile')).toEqual([{}])
  })

  it('staff are not asked, and nothing shows when the college has no branch list', async () => {
    mockApi({ 'GET /me': json(student(EMPTY, 'staff')) })
    renderAt('/chat')
    await screen.findByLabelText('Your question')
    expect(screen.queryByRole('region', { name: 'Which branch are you in?' })).toBeNull()
  })

  it('no branch list: no question', async () => {
    mockApi({ 'GET /me': json(makeMe({ profile: EMPTY })) })
    renderAt('/chat')
    await screen.findByLabelText('Your question')
    expect(screen.queryByText(/Which branch/)).toBeNull()
  })
})

describe('the account page', () => {
  it('edits the branch, year and level', async () => {
    const api = mockApi({
      'GET /me': json(student({ programme: 'ECE', year: 2, level: null, asked: true })),
      'GET /me/2fa': json({ enabled: false, required: false, backup_codes_left: 0 }),
      'PATCH /me/profile': json(student({ programme: 'ME', year: 2, level: 'UG', asked: true })),
    })
    renderAt('/security')
    const user = userEvent.setup()
    await user.selectOptions(await screen.findByLabelText('Branch'), 'ME')
    await user.selectOptions(screen.getByLabelText('Level'), 'UG')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved.')).toBeInTheDocument()
    expect(await bodyOf(api.calls, '/me/profile')).toEqual([{ programme: 'ME', year: 2, level: 'UG' }])
  })
})

describe('college settings (admin)', () => {
  it('changes the name and the branch list', async () => {
    const api = mockApi({
      'GET /me': json(student(EMPTY, 'admin')),
      'GET /admin/workspace': json({ name: 'Demo College', ...OPTIONS }),
      'PATCH /admin/workspace': json({ name: 'Demo College Helpdesk', programmes: ['CSE', 'ECE', 'EEE'], years: [1, 2, 3, 4], levels: ['UG', 'PG'] }),
    })
    renderAt('/admin/college')
    const user = userEvent.setup()
    const name = await screen.findByLabelText('College name')
    await user.clear(name)
    await user.type(name, 'Demo College Helpdesk')
    const branches = screen.getByLabelText('Branches')
    await user.clear(branches)
    await user.type(branches, 'CSE, ECE , EEE,')
    await user.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved.')).toBeInTheDocument()
    expect(await bodyOf(api.calls, '/admin/workspace')).toEqual([
      { name: 'Demo College Helpdesk', programmes: ['CSE', 'ECE', 'EEE'], years: [1, 2, 3, 4], levels: ['UG', 'PG'] },
    ])
  })

  it('a member cannot open it', async () => {
    mockApi({ 'GET /me': json(student()) })
    renderAt('/admin/college')
    await waitFor(() => expect(window.location.pathname).not.toBe('/admin/college'))
  })
})

describe('applies to', () => {
  it('the upload sends who the document is for', async () => {
    const doc = { id: 'doc-9', status: 'processing' }
    const api = mockApi({
      'GET /me': json(student(EMPTY, 'staff')),
      'GET /documents': json([]),
      'POST /documents': json(doc, 201),
      'GET /documents/doc-9': () => new Promise<Response>(() => undefined),
    })
    renderAt('/documents')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Upload' }))
    const dialog = screen.getByRole('dialog', { name: 'Upload a document' })
    await user.upload(within(dialog).getByLabelText(/File \(PDF/), new File(['%PDF-1.4'], 'lab.pdf', { type: 'application/pdf' }))
    await user.click(within(dialog).getByRole('checkbox', { name: 'ECE' }))
    await user.click(within(dialog).getByRole('checkbox', { name: '2nd year' }))
    await user.click(within(dialog).getByRole('button', { name: 'Upload' }))
    await waitFor(() => expect(api.calls.some((c) => c.method === 'POST' && c.url.endsWith('/documents'))).toBe(true))
    const sent = api.calls.find((c) => c.method === 'POST' && c.url.endsWith('/documents'))!
    const form = await sent.formData()
    expect(JSON.parse(String(form.get('applies_to')))).toEqual({ programmes: ['ECE'], years: [2], levels: [] })
  })
})
