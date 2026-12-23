// D84: the library, past chats, the overview, the activity log, and the chat's new states.
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { type Handler, json, makeMe, mockApi, renderAt } from '../test/render'
import { detailText } from './ActivityLog'

beforeEach(() => sessionStorage.clear())
afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
  sessionStorage.clear()
})

const EVERYONE = { programmes: [], years: [], levels: [] }
const DOC = {
  id: 'd1',
  title: '2026-08-24 Attendance Policy',
  doc_date: '2026-08-24',
  category: 'attendance',
  category_label: 'Attendance and leave',
  department: 'Registrar',
  page_count: 5,
  version: 1,
  staff_only: false,
  applies_to: EVERYONE,
}
const LIBRARY = {
  total: 1,
  items: [DOC],
  categories: [{ value: 'attendance', label: 'Attendance and leave', count: 1 }],
  departments: ['Registrar'],
}
const me = (role: 'member' | 'staff' | 'admin' = 'member') => ({ 'GET /me': json(makeMe({ role })) })

describe('library', () => {
  it('lists documents and sends the search and the category', async () => {
    const api = mockApi({ ...me(), 'GET /library': json(LIBRARY) })
    renderAt('/library')
    const row = await screen.findByRole('link', { name: /Attendance Policy/ })
    expect(row).toHaveAttribute('href', '/library/d1')
    expect(row).toHaveTextContent('24 Aug 2026, Attendance and leave, Registrar')
    fireEvent.change(screen.getByLabelText('Search by title'), { target: { value: 'leave' } })
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: 'attendance' } })
    await waitFor(() => {
      const last = new URL(api.calls.filter((c) => c.url.includes('/library')).at(-1)!.url).searchParams
      expect([last.get('q'), last.get('category')]).toEqual(['leave', 'attendance'])
    })
  })

  it('says so when nothing matches', async () => {
    mockApi({ ...me(), 'GET /library': json({ total: 0, items: [], categories: [], departments: [] }) })
    renderAt('/library')
    expect(await screen.findByText('No documents are published yet.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Department or office')).toBeNull()
  })

  it('opens a document at a page, turns pages, and names a later change', async () => {
    const part = (n: number): Handler => json({ document_id: 'd1', part: n, is_ocr: n === 3, content: `Text of page ${n}.` })
    mockApi({
      ...me(),
      'GET /library/d1': json({
        ...DOC,
        parts: [1, 3, 5],
        has_pages: true,
        changed_by: { document_id: 'd2', title: 'Notice 9', doc_date: '2026-09-01' },
        changes: null,
      }),
      'GET /library/d1/parts/3': part(3),
      'GET /library/d1/parts/5': part(5),
    })
    renderAt('/library/d1?part=4') // page 4 has no text: the nearest page before it opens
    expect(await screen.findByText('Text of page 3.')).toBeInTheDocument()
    expect(screen.getByText('Scanned text, may contain small errors')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Notice 9' })).toHaveAttribute('href', '/library/d2')
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(await screen.findByText('Text of page 5.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
    expect(window.location.search).toBe('?part=5')
  })

  it('a document that may not be read shows the error', async () => {
    mockApi({ ...me(), 'GET /library/x': json({ error: { code: 'not_found', message: 'Document not found.' } }, 404) })
    renderAt('/library/x')
    expect(await screen.findByText('Document not found.')).toBeInTheDocument()
  })
})

const CHAT = { id: 'c1', title: 'When do exams start?', updated_at: '2026-12-23T10:00:00Z', questions: 1 }
const detail = (withheld: boolean) => ({
  id: 'c1',
  title: CHAT.title,
  messages: [
    { id: 'u1', role: 'user', content: 'When do exams start?', created_at: '2026-12-23T10:00:00Z', answer_type: null, standalone_question: null, citations: [], withheld: false },
    {
      id: 'a1', role: 'assistant', content: withheld ? '' : 'On 5 January [S1].', created_at: '2026-12-23T10:00:05Z',
      answer_type: 'answer', standalone_question: null, withheld,
      citations: withheld ? [] : [{ n: 1, marker: 'S1', chunk_id: 'gone', document_id: 'd1', title: 'Exam rules', doc_date: '2026-07-16', page: 3, section: null, is_ocr: false, moved: true }],
    },
  ],
})
const stream = (...events: [string, unknown][]): Handler => () =>
  new Response(events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join(''), {
    headers: { 'content-type': 'text/event-stream' },
  })
const done = (extra: object = {}) => ({
  message_id: 'm9', conversation_id: 'c1', answer_type: 'answer', content: 'On 4 January [S1].', citations: [], ...extra,
})

describe('past chats', () => {
  it('opens a chat, goes on in the same conversation, and links to the page of a moved source', async () => {
    const api = mockApi({
      ...me(),
      'GET /conversations': json([CHAT]),
      'GET /conversations/c1': json(detail(false)),
      'POST /ask': stream(['done', done()]),
    })
    renderAt('/past-chats')
    await userEvent.click(await screen.findByRole('button', { name: /When do exams start\?.*1 question/ }))
    expect(await screen.findByText(/On 5 January/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Source 1 from Exam rules, 16 Jul 2026, page 3' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByRole('link', { name: 'Read the whole document' })).toHaveAttribute('href', '/library/d1?part=3')
    expect(api.calls.some((c) => c.url.includes('/sources/'))).toBe(false)
    await userEvent.keyboard('{Escape}')
    await userEvent.type(screen.getByLabelText('Your question'), 'And arrears?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await screen.findByText(/On 4 January/)
    const asked = api.calls.find((c) => c.method === 'POST' && c.url.endsWith('/ask'))!
    expect((await asked.json()).conversation_id).toBe('c1')
  })

  it('an answer whose source was withdrawn is hidden; "Ask again" replaces it', async () => {
    mockApi({
      ...me(),
      'GET /conversations': json([CHAT]),
      'GET /conversations/c1': json(detail(true)),
      'POST /ask': stream(['done', done()]),
    })
    renderAt('/past-chats')
    await userEvent.click(await screen.findByRole('button', { name: /1 question/ }))
    expect(await screen.findByText(/This old answer is hidden/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Copy answer' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(await screen.findByText(/On 4 January/)).toBeInTheDocument()
    expect(screen.queryByText(/This old answer is hidden/)).toBeNull()
    expect(screen.getAllByText('When do exams start?')).toHaveLength(1) // no second question bubble
  })

  it('deletes a chat after a confirm', async () => {
    let chats = [CHAT]
    const api = mockApi({
      ...me(),
      'GET /conversations': () => Response.json(chats),
      'DELETE /conversations/c1': () => {
        chats = []
        return new Response(null, { status: 204 })
      },
    })
    renderAt('/past-chats')
    await userEvent.click(await screen.findByRole('button', { name: 'Delete the chat "When do exams start?"' }))
    expect(api.calls.some((c) => c.method === 'DELETE')).toBe(false)
    await userEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText(/No chats yet/)).toBeInTheDocument()
  })
})

describe('chat start page and answer states', () => {
  it('offers the last chats, new and often used documents', async () => {
    mockApi({
      ...me(),
      'GET /conversations': json([CHAT]),
      'GET /conversations/c1': json(detail(false)),
      'GET /whats-new': json([{ title: 'Circular 12', doc_date: '2026-12-05', kind: 'Circular', document_id: 'd3' }]),
      'GET /library': json(LIBRARY),
    })
    renderAt('/chat')
    expect(await screen.findByRole('link', { name: /Circular 12/ })).toHaveAttribute('href', '/library/d3')
    expect(await screen.findByRole('link', { name: /Attendance Policy/ })).toHaveAttribute('href', '/library/d1')
    const recent = await screen.findByRole('region', { name: 'Your last chats' })
    await userEvent.click(within(recent).getByRole('button', { name: 'When do exams start?' }))
    expect(await screen.findByText(/On 5 January/)).toBeInTheDocument()
  })

  it('a partial answer has its own badge', async () => {
    mockApi({ ...me(), 'POST /ask': stream(['done', done({ partial: true })]) })
    renderAt('/chat')
    await userEvent.type(await screen.findByLabelText('Your question'), 'Odd and even?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByText('Partial answer')).toBeInTheDocument()
  })

  it('"Try again" after an error asks the same question once more', async () => {
    let n = 0
    mockApi({
      ...me(),
      'POST /ask': (req) =>
        n++ ? stream(['done', done()])(req) : Response.json({ error: { code: 'x', message: 'The AI is busy.' } }, { status: 503 }),
    })
    renderAt('/chat')
    await userEvent.type(await screen.findByLabelText('Your question'), 'Exams?')
    await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
    await screen.findByText('The AI is busy.')
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(/On 4 January/)).toBeInTheDocument()
    expect(screen.queryByText('The AI is busy.')).toBeNull()
    expect(screen.getAllByText('Exams?')).toHaveLength(1)
  })
})

const OVERVIEW = {
  documents: 7,
  by_status: { published: 4, draft: 2, failed: 0, processing: 0, replaced: 1, unpublished: 0 },
  personal_data_to_check: 1,
  open_escalations: 3,
  unassigned_escalations: 1,
  answers_to_approve: 0,
  answers_to_review: 0,
}
const INSIGHTS = {
  days: 30, since: '2026-11-23T00:00:00Z', questions: 10, answers: 10, not_found: 3, thumbs_up: 1, thumbs_down: 1,
  helpful_rate: 50, escalations: 1, escalation_rate: 10, median_response_seconds: null, escalations_answered: 0,
  median_answer_ms: 900, knowledge_gaps: [], thumbs_down_list: [],
  common_questions: [{ question: 'When do exams start?', count: 4 }],
  used_documents: [{ document_id: 'd1', title: 'Attendance Policy', count: 6 }],
  not_found_no_match: 2, not_found_no_answer: 1,
}

describe('staff pages', () => {
  it('the overview lists only what waits, with links', async () => {
    mockApi({ ...me('staff'), 'GET /overview': json(OVERVIEW), 'GET /insights': json(INSIGHTS) })
    renderAt('/overview')
    const waiting = await screen.findByRole('region', { name: 'Waiting for you' })
    const links = within(waiting).getAllByRole('link')
    expect(links.map((l) => l.getAttribute('href'))).toEqual(['/escalations', '/documents?status=draft'])
    expect(waiting).toHaveTextContent('1 with personal data to check')
    expect(await screen.findByText('7 answered, 3 not found')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Attendance Policy' })).toHaveAttribute('href', '/documents/d1')
  })

  it('a member is sent away from the overview and the activity log', async () => {
    for (const path of ['/overview', '/admin/activity']) {
      const api = mockApi(me())
      const { unmount } = renderAt(path)
      await waitFor(() => expect(window.location.pathname).toBe('/chat'))
      expect(api.calls.some((c) => /overview|audit/.test(c.url))).toBe(false)
      unmount()
    }
  })

  it('the activity log says who did what, and filters', async () => {
    const entry = {
      id: 'l1', action: 'publish', target_type: 'document', target_id: 'd1', actor_user_id: 'u', actor_email: 'asha@college.edu',
      details: { title: 'Exam rules', version: 2 }, created_at: '2026-12-23T10:00:00Z',
    }
    const api = mockApi({ ...me('admin'), 'GET /admin/audit-logs': json([entry, { ...entry, id: 'l2', actor_email: null, actor_user_id: null, action: 'retention_run', details: {} }]) })
    renderAt('/admin/activity')
    expect(await screen.findByText('Published a document: Exam rules, version 2')).toBeInTheDocument()
    expect(screen.getByText(/asha@college\.edu/)).toBeInTheDocument()
    expect(screen.getByText(/, the system$/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Show'), { target: { value: 'role_change' } })
    await waitFor(() => expect(api.calls.at(-1)!.url).toContain('action=role_change'))
    expect(detailText({ ...entry, details: { from: 'member', to: 'staff' } })).toBe('member to staff')
  })
})
