// SPEC F1-F4 screens: ask a coordinator, My escalations, staff queue and answer, approvals
// (own proposal can't be approved), verified answers (edit, needs review, admin switch),
// knowledge gaps, and "Not my question" in the chat.
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut } from '../api/client'
import { resetHttpStateForTests } from '../api/http'
import type { Escalation, StaffEscalation, Verified } from '../trust/api'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const MEMBER = makeMe()
const STAFF = makeMe({ id: 'staff-a', role: 'staff', email: 'a@college.edu' })
const ADMIN = makeMe({ id: 'admin-1', role: 'admin', email: 'admin@college.edu' })

const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
const META = { conversation_id: 'conv-1', user_message_id: 'u1', standalone_question: 'q', prompt_version: 'answer-v2', mode: 'normal' }
const stream = (...events: [string, unknown][]) => () =>
  new Response(events.map(([e, d]) => sse(e, d)).join(''), { headers: { 'content-type': 'text/event-stream' } })
const done = (extra: Record<string, unknown>) => ({
  message_id: 'msg-9',
  conversation_id: 'conv-1',
  answer_type: 'answer',
  content: 'x',
  citations: [],
  ...extra,
})

const bodies = async (calls: Request[], match: string) =>
  Promise.all(calls.filter((r) => r.url.includes(match) && r.method !== 'GET').map((r) => r.json()))

async function ask(question: string) {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Your question'), question)
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  return user
}

const escalation = (o: Partial<StaffEscalation> = {}): StaffEscalation => ({
  id: 'e1',
  question: 'Can I change my elective?',
  note: null,
  status: 'open',
  answer: null,
  created_at: '2026-12-16T08:00:00Z',
  answered_at: null,
  asked_by_email: 'ravi@college.edu',
  message_id: 'msg-9',
  sources_tried: [
    { chunk_id: 'c1', document_id: 'd1', title: 'Academic Calendar', doc_date: '2026-07-02', page: 3, section: null },
  ],
  taken_by_email: null,
  taken_at: null,
  answered_by_email: null,
  response_seconds: null,
  email_sent_at: null,
  ...o,
})

const verified = (o: Partial<Verified> = {}): Verified => ({
  id: 'v1',
  group_id: 'v1',
  revision: 1,
  question: 'When are hall tickets issued?',
  answer: '3 days before the exam.',
  status: 'proposed',
  is_knowledge_gap: false,
  review_reason: null,
  escalation_id: null,
  proposed_by_email: 'b@college.edu',
  approved_by_email: null,
  approved_at: null,
  rejected_by_email: null,
  rejected_at: null,
  reject_reason: null,
  created_at: '2026-12-16T08:00:00Z',
  sources: [
    { document_id: 'd1', title: 'Exam rules', version: 1, status: 'published', doc_date: '2026-07-02', published_version_id: null },
  ],
  can_approve: true,
  ...o,
})

const doc = (o: Partial<DocumentOut>): DocumentOut => ({
  id: 'd1',
  version_group_id: 'g1',
  version: 1,
  title: 'Exam rules',
  category: 'exams',
  original_filename: 'rules.pdf',
  mime_type: 'application/pdf',
  size_bytes: 1000,
  page_count: 2,
  status: 'published',
  visibility: 'everyone',
  doc_date: '2026-07-02',
  failure_reason: null,
  personal_data: null,
  personal_data_confirmed_at: null,
  created_at: '2026-07-02T00:00:00Z',
  published_at: '2026-07-02T00:00:00Z',
  ...o,
})

describe('chat: ask a coordinator and Not my question', () => {
  it('a not-found answer can be sent to a coordinator with a note', async () => {
    const api = mockApi({
      'GET /me': json(MEMBER),
      'POST /ask': stream(['meta', META], ['done', done({ answer_type: 'not_found', content: 'Not found.' })]),
      'POST /escalations': json({ id: 'e1' }, 201),
    })
    renderAt('/chat')
    const user = await ask('Is the DBMS exam open book?')
    const answer = await screen.findByRole('article', { name: 'Answer' })
    await user.click(await within(answer).findByRole('button', { name: 'Ask a coordinator' }))
    const dialog = screen.getByRole('dialog', { name: 'Ask a coordinator' })
    expect(dialog).toHaveTextContent('Is the DBMS exam open book?')
    await user.type(within(dialog).getByLabelText(/Anything else/), 'Exam is next week')
    await user.click(within(dialog).getByRole('button', { name: 'Send to a coordinator' }))
    expect(await screen.findByRole('dialog', { name: 'A coordinator has your question' })).toHaveTextContent('My questions to coordinators')
    expect(await bodies(api.calls, '/escalations')).toEqual([{ message_id: 'msg-9', note: 'Exam is next week' }])
    // Review P-FE4: focus moves into the "sent" dialog (the Submit button that had it is gone).
    const sent = screen.getByRole('dialog', { name: 'A coordinator has your question' })
    await waitFor(() => expect(sent.contains(document.activeElement)).toBe(true))
  })

  it('a thumbs-down on a not-found answer does not add a second coordinator button (9F)', async () => {
    mockApi({
      'GET /me': json(MEMBER),
      'POST /ask': stream(['meta', META], ['done', done({ answer_type: 'not_found', content: 'Not found.' })]),
      'PUT /messages/msg-9/feedback': json({ message_id: 'msg-9', rating: 'down', reason: 'wrong', comment: null, updated_at: '2026-12-17T03:00:00Z', offer_escalation: true }),
    })
    renderAt('/chat')
    const user = await ask('Is the DBMS exam open book?')
    const answer = await screen.findByRole('article', { name: 'Answer' })
    await user.click(within(answer).getByRole('button', { name: 'Not helpful' }))
    const why = screen.getByRole('dialog', { name: 'What was wrong with this answer?' })
    await user.click(within(why).getByText('Wrong'))
    await user.click(within(why).getByRole('button', { name: 'Send' }))
    expect(await within(answer).findByText('Thanks for your feedback.')).toBeInTheDocument()
    expect(within(answer).getAllByRole('button', { name: 'Ask a coordinator' })).toHaveLength(1)
  })

  it('the header button sends a typed question; a server error is shown', async () => {
    const api = mockApi({
      'GET /me': json(MEMBER),
      'POST /escalations': json({ error: { code: 'rate_limited', message: 'Daily limit reached.' } }, 429),
    })
    renderAt('/chat')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Ask a coordinator' }))
    const dialog = screen.getByRole('dialog')
    const send = within(dialog).getByRole('button', { name: 'Send to a coordinator' })
    expect(send).toBeDisabled() // no question yet
    await user.type(within(dialog).getByLabelText('Your question'), 'Can I change my elective?')
    await user.click(send)
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Daily limit reached.')
    expect(await bodies(api.calls, '/escalations')).toEqual([{ question: 'Can I change my elective?', note: null }])
  })

  it('a verified answer names its question and sources; Not my question asks again with search', async () => {
    let calls = 0
    const api = mockApi({
      'GET /me': json(MEMBER),
      'POST /ask': () => {
        calls += 1
        return calls === 1
          ? stream(
              ['meta', META],
              [
                'done',
                done({
                  answer_type: 'verified',
                  content: 'On 12 November.',
                  verified: {
                    id: 'v1',
                    question: 'When is the DBMS exam?',
                    sources: [{ document_id: 'd1', title: 'Exam timetable', doc_date: '2026-07-02' }],
                  },
                }),
              ],
            )()
          : stream(['meta', META], ['done', done({ content: 'The lab exam is on 3 November.' })])()
      },
    })
    renderAt('/chat')
    const user = await ask('when is the DBMS exam')
    expect(await screen.findByText(/Verified answer to:/)).toHaveTextContent('When is the DBMS exam?')
    expect(screen.getByText(/Exam timetable/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Search the documents instead' }))
    expect(await screen.findByText('The lab exam is on 3 November.')).toBeInTheDocument()
    const [, second] = await bodies(api.calls, '/ask')
    expect(second).toMatchObject({ question: 'when is the DBMS exam', skip_verified: true, conversation_id: 'conv-1' })
    expect(screen.getAllByText('when is the DBMS exam')).toHaveLength(1) // no second question bubble
    expect(screen.queryByRole('button', { name: 'Search the documents instead' })).toBeNull()
  })
})

describe('my escalations', () => {
  it('lists the student’s escalations with replies', async () => {
    const mine: Escalation[] = [
      { id: 'e2', question: 'Hostel curfew?', note: null, status: 'open', answer: null, created_at: '2026-12-16T09:00:00Z', answered_at: null },
      {
        id: 'e1',
        question: 'Can I change my elective?',
        note: 'urgent',
        status: 'answered',
        answer: 'Yes, until 20 July.',
        created_at: '2026-12-15T09:00:00Z',
        answered_at: '2026-12-15T11:00:00Z',
      },
    ]
    mockApi({ 'GET /me': json(MEMBER), 'GET /me/escalations': json(mine) })
    renderAt('/my-escalations')
    const answered = await screen.findByRole('article', { name: 'Can I change my elective?' })
    expect(answered).toHaveTextContent('Yes, until 20 July.')
    expect(answered).toHaveTextContent('Answered')
    expect(screen.getByRole('article', { name: 'Hostel curfew?' })).toHaveTextContent('Waiting for a coordinator')
  })

  it('guests are sent back to the chat', async () => {
    mockApi({ 'GET /me': json(makeMe({ is_guest: true, guest_expires_at: '2026-12-16T12:00:00Z' })) })
    renderAt('/my-escalations')
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
  })
})

describe('staff escalation queue', () => {
  it('shows open ones first and filters by status', async () => {
    const api = mockApi({
      'GET /me': json(STAFF),
      'GET /escalations': (req) => {
        const status = new URL(req.url).searchParams.get('status')
        return Response.json(status === 'answered' ? [escalation({ id: 'e3', question: 'Old one', status: 'answered' })] : [escalation()])
      },
    })
    renderAt('/escalations')
    expect(await screen.findByRole('link', { name: /Can I change my elective\?/ })).toHaveAttribute('href', '/escalations/e1')
    await userEvent.setup().click(screen.getByRole('button', { name: 'Answered' }))
    expect(await screen.findByText('Old one')).toBeInTheDocument()
    const statuses = api.calls
      .filter((r) => r.url.includes('/escalations') && !r.url.includes('/me/escalations')) // the menu badge reads /me/escalations (9C C9)
      .map((r) => new URL(r.url).searchParams.get('status'))
    expect(statuses).toEqual(['open', 'answered'])
  })

  it('take, answer, then propose the answer as a verified answer', async () => {
    let current = escalation()
    const api = mockApi({
      'GET /me': json(STAFF),
      'GET /escalations/e1': () => Response.json(current),
      'POST /escalations/e1/take': () => {
        current = escalation({ status: 'in_progress', taken_by_email: 'a@college.edu' })
        return Response.json(current)
      },
      'POST /escalations/e1/answer': async (req) => {
        const { answer } = await req.json()
        current = escalation({
          status: 'answered',
          answer,
          answered_by_email: 'a@college.edu',
          answered_at: '2026-12-16T10:00:00Z',
          response_seconds: 7200,
          email_sent_at: '2026-12-16T10:00:01Z',
        })
        return Response.json(current)
      },
      'GET /documents': json([doc({})]),
      'POST /verified-answers': json(verified({ id: 'v9' }), 201),
    })
    renderAt('/escalations/e1')
    const user = userEvent.setup()
    expect(await screen.findByText(/Academic Calendar/)).toHaveTextContent('Page 3')
    await user.click(screen.getByRole('button', { name: 'Take it (mark in progress)' }))
    expect(await screen.findByText(/taken by a@college.edu/)).toBeInTheDocument()
    await user.type(screen.getByLabelText('Your answer to the student'), 'Yes, until 20 July.')
    await user.click(screen.getByRole('button', { name: 'Send answer' }))
    expect(await screen.findByText(/response time 2 h/)).toBeInTheDocument()
    expect(screen.getByText('The student was emailed.')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Propose as a verified answer' }))
    const dialog = screen.getByRole('dialog', { name: 'Propose a verified answer' })
    expect(within(dialog).getByLabelText('Answer')).toHaveValue('Yes, until 20 July.')
    const propose = within(dialog).getByRole('button', { name: 'Propose' })
    expect(propose).toBeDisabled() // no source chosen yet
    await user.click(await within(dialog).findByRole('checkbox', { name: /Exam rules/ }))
    await user.click(propose)
    expect(await screen.findByText(/Another staff member must approve it/)).toBeInTheDocument()
    expect(await bodies(api.calls, '/verified-answers')).toEqual([
      {
        question: 'Can I change my elective?',
        answer: 'Yes, until 20 July.',
        document_ids: ['d1'],
        knowledge_gap: false,
        escalation_id: 'e1',
      },
    ])
  })

  it('members can’t open the queue', async () => {
    mockApi({ 'GET /me': json(MEMBER) })
    renderAt('/escalations')
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
  })
})

describe('approvals', () => {
  it('shows who proposed; your own proposal has no Approve button', async () => {
    const api = mockApi({
      'GET /me': json(STAFF),
      'GET /verified-answers': (req) => {
        const status = new URL(req.url).searchParams.get('status')
        if (status === 'needs_review') {
          return Response.json([
            verified({
              id: 'v3',
              question: 'Is 10 October a working day?',
              status: 'needs_review',
              review_reason: 'Source "Circular 04" (version 1) was replaced by version 2.',
              sources: [
                { document_id: 'd4', title: 'Circular 04', version: 1, status: 'replaced', doc_date: '2026-09-25', published_version_id: 'd5' },
              ],
            }),
          ])
        }
        return Response.json([
          verified({}),
          verified({ id: 'v2', question: 'My own proposal?', proposed_by_email: 'a@college.edu', can_approve: false }),
        ])
      },
      'POST /verified-answers/v1/approve': json(verified({ status: 'approved' })),
      'POST /verified-answers/v2/reject': json(verified({ id: 'v2', status: 'rejected' })),
    })
    renderAt('/approvals')
    const theirs = await screen.findByRole('article', { name: 'When are hall tickets issued?' })
    expect(theirs).toHaveTextContent('Proposed by b@college.edu')
    const mine = screen.getByRole('article', { name: 'My own proposal?' })
    expect(within(mine).queryByRole('button', { name: 'Approve' })).toBeNull()
    expect(mine).toHaveTextContent('a different staff member must approve it')
    const review = screen.getByRole('article', { name: 'Is 10 October a working day?' })
    expect(review).toHaveTextContent('replaced by version 2')
    expect(review).toHaveTextContent('approving moves it to the published version')
    expect(within(review).getByRole('button', { name: 'Re-approve' })).toBeInTheDocument()

    const user = userEvent.setup()
    await user.click(within(theirs).getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(api.calls.some((r) => r.url.endsWith('/v1/approve'))).toBe(true))
    await user.click(within(mine).getByRole('button', { name: 'Reject' }))
    const dialog = screen.getByRole('dialog', { name: 'Reject this answer?' })
    await user.type(within(dialog).getByLabelText(/Reason/), 'Typo')
    await user.click(within(dialog).getByRole('button', { name: 'Reject' }))
    await waitFor(async () => expect(await bodies(api.calls, '/v2/reject')).toEqual([{ reason: 'Typo' }]))
  })

  it('a self-approval refused by the server shows its message', async () => {
    mockApi({
      'GET /me': json(STAFF),
      'GET /verified-answers': (req) =>
        Response.json(new URL(req.url).searchParams.get('status') === 'proposed' ? [verified({})] : []),
      'POST /verified-answers/v1/approve': json(
        { error: { code: 'self_approval', message: 'You proposed this answer, so a different staff member must approve it.' } },
        403,
      ),
    })
    renderAt('/approvals')
    await userEvent.setup().click(await screen.findByRole('button', { name: 'Approve' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('different staff member must approve it')
  })
})

describe('verified answers and knowledge gaps', () => {
  it('filters by status, edits as a new revision, and admins switch matching', async () => {
    let enabled = true
    const api = mockApi({
      'GET /me': json(ADMIN),
      'GET /verified-answers': (req) =>
        Response.json(new URL(req.url).searchParams.get('status') === 'needs_review' ? [] : [verified({ status: 'approved' })]),
      'GET /documents': json([doc({}), doc({ id: 'd2', title: 'Calendar' })]),
      'POST /verified-answers/v1/revisions': json(verified({ id: 'v1b', revision: 2 }), 201),
      'GET /admin/feature-flags': () =>
        Response.json([{ key: 'verified_matching', enabled, default: true, description: 'Serve verified answers first.' }]),
      'PUT /admin/feature-flags/verified_matching': async (req) => {
        enabled = (await req.json()).enabled
        return Response.json({ key: 'verified_matching', enabled, default: true, description: '' })
      },
    })
    renderAt('/verified-answers')
    const user = userEvent.setup()
    const card = await screen.findByRole('article', { name: 'When are hall tickets issued?' })
    await user.click(within(card).getByRole('button', { name: 'Edit' }))
    const dialog = screen.getByRole('dialog', { name: 'Edit verified answer' })
    await user.clear(within(dialog).getByLabelText('Answer'))
    await user.type(within(dialog).getByLabelText('Answer'), '5 days before.')
    expect(await within(dialog).findByRole('checkbox', { name: /Exam rules/ })).toBeChecked()
    await user.click(within(dialog).getByRole('button', { name: 'Save as new revision' }))
    expect(await screen.findByText(/It needs approval again/)).toBeInTheDocument()
    expect(await bodies(api.calls, '/revisions')).toEqual([
      { question: 'When are hall tickets issued?', answer: '5 days before.', document_ids: ['d1'] },
    ])

    await user.click(screen.getByRole('button', { name: 'Needs review' }))
    expect(await screen.findByText('No verified answers here.')).toBeInTheDocument()

    expect(await screen.findByText(/Verified answers before search: On/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Turn off' }))
    expect(await screen.findByText(/Verified answers before search: Off/)).toBeInTheDocument()
  })

  it('staff don’t see the matching switch', async () => {
    const api = mockApi({ 'GET /me': json(STAFF), 'GET /verified-answers': json([]) })
    renderAt('/verified-answers')
    expect(await screen.findByText('No verified answers here.')).toBeInTheDocument()
    expect(screen.queryByText(/Verified answers before search/)).toBeNull()
    expect(api.calls.some((r) => r.url.includes('feature-flags'))).toBe(false)
  })

  it('knowledge gaps: write an answer or close the gap', async () => {
    const gap = verified({ id: 'g1', question: 'Is there a Sunday curfew?', answer: 'No document says.', is_knowledge_gap: true, sources: [], can_approve: false })
    const api = mockApi({
      'GET /me': json(STAFF),
      'GET /verified-answers': json([gap]),
      'GET /documents': json([doc({})]),
      'POST /verified-answers/g1/revisions': json(verified({ id: 'g2', revision: 2 }), 201),
      'POST /verified-answers/g1/archive': json({ ...gap, status: 'archived' }),
    })
    renderAt('/knowledge-gaps')
    const user = userEvent.setup()
    const card = await screen.findByRole('article', { name: 'Is there a Sunday curfew?' })
    expect(card).toHaveTextContent('Knowledge gap')
    const query = new URL(api.calls.find((r) => r.url.includes('/verified-answers'))!.url).searchParams
    expect([query.get('kind'), query.get('status')]).toEqual(['gap', 'proposed'])

    await user.click(within(card).getByRole('button', { name: 'Write an answer' }))
    const dialog = screen.getByRole('dialog', { name: 'Answer this gap' })
    await user.type(within(dialog).getByLabelText('Answer'), 'Curfew is 10 pm every day.')
    await user.click(await within(dialog).findByRole('checkbox', { name: /Exam rules/ }))
    await user.click(within(dialog).getByRole('button', { name: 'Propose' }))
    expect(await screen.findByText(/The gap closes when/)).toBeInTheDocument()

    await user.click(within(card).getByRole('button', { name: 'Close' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Close gap' }))
    await waitFor(() => expect(api.calls.some((r) => r.url.endsWith('/g1/archive'))).toBe(true))
  })
})

describe('9F: the email confirmation appears without a reload', () => {
  it('looks again only while a fresh answer waits for its email', async () => {
    const { emailPending } = await import('../trust/api')
    const now = Date.parse('2026-12-17T10:00:00Z')
    const answered = { status: 'answered', answered_at: '2026-12-17T09:59:30Z', email_sent_at: null } as StaffEscalation
    expect(emailPending(answered, now)).toBe(true)
    expect(emailPending({ ...answered, email_sent_at: '2026-12-17T09:59:40Z' }, now)).toBe(false)
    expect(emailPending({ ...answered, answered_at: '2026-12-17T09:50:00Z' }, now)).toBe(false) // gave up
    expect(emailPending({ ...answered, status: 'open', answered_at: null }, now)).toBe(false)
    expect(emailPending(undefined, now)).toBe(false)
  })
})
