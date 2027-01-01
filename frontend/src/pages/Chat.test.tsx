import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import type { Citation } from '../chat/ask'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const CITE: Citation = {
  n: 1,
  marker: 'S1',
  chunk_id: 'chunk-1',
  document_id: 'doc-1',
  title: 'Exam rules',
  doc_date: '2025-07-16',
  page: 3,
  section: 'Exams',
  is_ocr: true,
}

const enc = new TextEncoder()
const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
const META = { conversation_id: 'conv-1', user_message_id: 'u1', standalone_question: 'q', prompt_version: 'answer-v2', mode: 'normal' }

// A stream the test feeds piece by piece.
function liveStream() {
  let ctl!: ReadableStreamDefaultController<Uint8Array>
  const stream = new ReadableStream<Uint8Array>({ start: (c) => void (ctl = c) })
  return {
    response: () => new Response(stream, { headers: { 'content-type': 'text/event-stream' } }),
    send: (event: string, data: unknown) => ctl.enqueue(enc.encode(sse(event, data))),
    close: () => ctl.close(),
  }
}

function streamResponse(...events: [string, unknown][]) {
  return () => new Response(events.map(([e, d]) => sse(e, d)).join(''), { headers: { 'content-type': 'text/event-stream' } })
}

function done(content: string, extra: Record<string, unknown> = {}) {
  return {
    message_id: 'm1',
    conversation_id: 'conv-1',
    answer_type: 'answer',
    content,
    citations: [CITE],
    ...extra,
  }
}

async function typeAndAsk(question: string) {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Your question'), question)
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  return user
}

describe('chat page', () => {
  it('streams tokens, then shows the checked final text from "done"', async () => {
    const live = liveStream()
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': () => live.response() })
    renderAt('/chat')
    await typeAndAsk('When do exams start?')
    live.send('meta', META)
    live.send('token', { text: 'Exams start on 5 January [S1]. ' })
    live.send('citation', CITE)
    live.send('token', { text: 'Bring a pen.' })
    expect(await screen.findByText(/Bring a pen\./)).toBeInTheDocument()
    // The grounding check dropped the uncited sentence after streaming it.
    live.send('done', done('Exams start on 5 January [S1].'))
    live.close()
    await waitFor(() => expect(screen.queryByText(/Bring a pen\./)).toBeNull())
    const answer = screen.getByRole('article', { name: 'Answer' })
    expect(within(answer).getByText(/Exams start on 5 January/)).toBeInTheDocument()
    expect(within(answer).getByText('Scanned text, may contain small errors')).toBeInTheDocument()
    expect(within(answer).getByText('Sources')).toBeInTheDocument()
  })

  it('a citation chip opens the source viewer with the chunk text', async () => {
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', META], ['done', done('Exams start on 5 January [S1].')]),
      'GET /sources/chunk-1': json({
        chunk_id: 'chunk-1',
        document_id: 'doc-1',
        title: 'Exam rules',
        doc_date: '2025-07-16',
        status: 'published',
        page: 3,
        section: 'Exams',
        is_ocr: true,
        content: 'End-semester exams start on 5 January 2026.',
      }),
    })
    renderAt('/chat')
    const user = await typeAndAsk('When do exams start?')
    await user.click(await screen.findByRole('button', { name: 'Source 1 from Exam rules, 16 Jul 2025, page 3' }))
    const dialog = await screen.findByRole('dialog', { name: 'Source 1' }) // 9D ST11: no "S1" jargon
    expect(await within(dialog).findByText('End-semester exams start on 5 January 2026.')).toBeInTheDocument()
    expect(within(dialog).getByText(/16 Jul 2025, Page 3, Exams/)).toBeInTheDocument()
    expect(within(dialog).getByText('Scanned text, may contain small errors')).toBeInTheDocument()
    const sourceCall = api.calls.find((r) => r.url.includes('/sources/'))!
    expect(new URL(sourceCall.url).searchParams.get('preview_drafts')).toBe('false')
    await user.keyboard('{Escape}')
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('the document catalog opens with its own text, without loading a chunk (SPEC D13)', async () => {
    const catalog: Citation = {
      n: 2,
      marker: 'S2',
      chunk_id: null,
      document_id: null,
      title: 'Document catalog',
      doc_date: '2026-12-16',
      page: null,
      section: null,
      is_ocr: false,
      kind: 'catalog',
      content: 'Documents dated 2026-11-01 to 2026-11-30 that you can see (1):\n- Circular 10 · 2026-11-18 · Circular',
    }
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', META], ['done', done('One circular: Circular 10 [S2].', { citations: [catalog] })]),
    })
    renderAt('/chat')
    const user = await typeAndAsk('which circulars came in November 2026?')
    await user.click(await screen.findByRole('button', { name: /Source 2 from Document catalog/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Source 2' })
    expect(within(dialog).getByText(/Circular 10 · 2026-11-18 · Circular/)).toBeInTheDocument()
    expect(within(dialog).getByText(/The documents you can see/)).toBeInTheDocument()
    expect(api.calls.some((r) => r.url.includes('/sources/'))).toBe(false)
  })

  it('a vague question gets a clarifying answer with the closest documents (SPEC D12)', async () => {
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(
        ['meta', META],
        [
          'done',
          done("Your question is quite short, so I'm not sure what you need.", {
            answer_type: 'clarify',
            citations: [],
            suggestions: [
              { document_id: 'doc-1', chunk_id: 'chunk-9', title: 'Exam rules', doc_date: '2026-06-15', page: 2 },
              { document_id: 'doc-2', chunk_id: 'chunk-7', title: 'Library rules', doc_date: null, page: 1 },
            ],
          }),
        ],
      ),
      'GET /sources/chunk-9': json({
        chunk_id: 'chunk-9',
        document_id: 'doc-1',
        title: 'Exam rules',
        doc_date: '2026-06-15',
        status: 'published',
        page: 2,
        section: null,
        is_ocr: false,
        content: 'Reach the hall 45 minutes early.',
      }),
    })
    renderAt('/chat')
    const user = await typeAndAsk('exam?')
    expect(await screen.findByText('Please say a bit more')).toBeInTheDocument()
    const closest = screen.getByRole('region', { name: 'Closest documents' })
    expect(within(closest).getAllByRole('button').map((b) => b.textContent)).toEqual([
      'Exam rules15 Jun 2026',
      'Library rules',
    ])
    const answer = screen.getByRole('article', { name: 'Answer' })
    // 9D ST14: a one-word question is not sent to a coordinator; the document buttons are the way on
    expect(within(answer).queryByRole('button', { name: 'Ask a coordinator' })).toBeNull()
    await user.click(within(closest).getByRole('button', { name: /Exam rules/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Closest document 1' })
    expect(await within(dialog).findByText('Reach the hall 45 minutes early.')).toBeInTheDocument()
    expect(api.calls.some((r) => r.url.includes('/sources/chunk-9'))).toBe(true)
  })

  it('a plain not-found answer has no closest documents when there are none', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['done', done("I couldn't find this.", { answer_type: 'not_found', citations: [] })]),
    })
    renderAt('/chat')
    await typeAndAsk('who won the cricket world cup')
    expect(await screen.findByText('Not found')).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Closest documents' })).toBeNull()
  })

  it('the source viewer shows the server error for a hidden source', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['done', done('X [S1].')]),
      'GET /sources/chunk-1': json({ error: { code: 'not_found', message: 'Source not found.' } }, 404),
    })
    renderAt('/chat')
    const user = await typeAndAsk('q?')
    await user.click((await screen.findAllByRole('button', { name: /Source 1/ }))[0])
    expect(await within(await screen.findByRole('dialog')).findByRole('alert')).toHaveTextContent('Source not found.')
  })

  it('shows how a follow-up was understood (9C C5)', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', { ...META, standalone_question: 'Is tomorrow a holiday for the CSE department?' }], [
        'done',
        done('Yes [S1].'),
      ]),
    })
    renderAt('/chat')
    await typeAndAsk('and for CSE?')
    expect(await screen.findByText(/Answering: .Is tomorrow a holiday for the CSE department\?./)).toBeInTheDocument()
  })

  it('shows how many questions are left today (9C2 ST10)', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', { ...META, remaining_today: 12, daily_limit: 15 }], ['done', done('Yes [S1].')]),
    })
    renderAt('/chat')
    await typeAndAsk('Is there an exam?')
    expect(await screen.findByText(/12 of 15 questions left today/)).toBeInTheDocument()
  })

  it('shows no question count when there is no daily limit (D82)', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', { ...META, remaining_today: null, daily_limit: null }], ['done', done('Yes [S1].')]),
    })
    renderAt('/chat')
    await typeAndAsk('Is there an exam?')
    expect(await screen.findByText(/Yes/)).toBeInTheDocument()
    expect(screen.queryByText(/questions left today/)).not.toBeInTheDocument()
  })

  it('says when the backup AI answered (9C C7)', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', META], ['done', done('Yes [S1].', { backup_provider: true })]),
    })
    renderAt('/chat')
    await typeAndAsk('Is there an exam?')
    expect(await screen.findByText('Backup AI answered: please check the source')).toBeInTheDocument()
  })

  it('shows the "Not found" badge', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', META], [
        'done',
        done("I couldn't find this in the published documents.", { answer_type: 'not_found', citations: [] }),
      ]),
    })
    renderAt('/chat')
    await typeAndAsk('Who won the cricket match?')
    expect(await screen.findByText('Not found')).toBeInTheDocument()
    expect(screen.queryByText('Sources')).toBeNull()
  })

  it('shows the "Verified answer" badge and the matched question', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', { ...META, mode: 'verified_only' }], [
        'done',
        done('The DBMS exam is on Monday.', {
          answer_type: 'verified',
          citations: [],
          verified: { id: 'v1', question: 'When is the DBMS exam?', verified_on: '2026-12-17' },
        }),
      ]),
    })
    renderAt('/chat')
    await typeAndAsk('dbms exam date')
    expect(await screen.findByText('Verified answer')).toBeInTheDocument()
    expect(screen.getByText(/Verified answer to: .When is the DBMS exam\?./)).toBeInTheDocument()
    expect(screen.getByText(/Verified on 17 Dec 2026/)).toBeInTheDocument() // 9C C2
    expect(screen.getByText('Today: verified answers only')).toBeInTheDocument()
  })

  it('an error event and a rate limit show friendly messages', async () => {
    let call = 0
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': () => {
        call += 1
        if (call === 1) {
          return streamResponse(['meta', META], [
            'error',
            { code: 'llm_unavailable', message: 'The AI helper is not available right now.' },
          ])()
        }
        return Response.json(
          { error: { code: 'rate_limited', message: 'Too many questions. Please wait a minute.' } },
          { status: 429 },
        )
      },
    })
    renderAt('/chat')
    const user = await typeAndAsk('first?')
    expect(await screen.findByText('The AI helper is not available right now.')).toBeInTheDocument()
    await user.type(screen.getByLabelText('Your question'), 'second?')
    await user.click(screen.getByRole('button', { name: 'Ask' }))
    expect(await screen.findByText('Too many questions. Please wait a minute.')).toBeInTheDocument()
  })

  it('a stream that ends without "done" says the answer stopped', async () => {
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': streamResponse(['meta', META], ['token', { text: 'Half' }]) })
    renderAt('/chat')
    await typeAndAsk('q?')
    expect(await screen.findByText('The answer stopped halfway. Please ask again.')).toBeInTheDocument()
  })

  it('example questions come from the workspace and send at a tap; follow-ups keep the conversation', async () => {
    const api = mockApi({
      'GET /me': json(makeMe({ workspace: { slug: 'demo', name: 'Demo', is_demo: true, example_questions: ['What are the library hours?'] } })),
      'POST /ask': streamResponse(['meta', META], ['done', done('9 to 5 [S1].')]),
    })
    renderAt('/chat')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'What are the library hours?' }))
    await screen.findByText(/9 to 5/)
    await user.type(screen.getByLabelText('Your question'), 'And on Sunday?')
    await user.click(screen.getByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(api.calls.filter((r) => r.url.endsWith('/ask'))).toHaveLength(2))
    const [first, second] = await Promise.all(api.calls.filter((r) => r.url.endsWith('/ask')).map((r) => r.json()))
    expect(first).toEqual({
      question: 'What are the library hours?',
      question_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
      conversation_id: null,
      preview_drafts: false,
      skip_verified: false,
    })
    expect(second.conversation_id).toBe('conv-1')
  })

  it('members get default examples and no draft toggle; staff can preview drafts', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member' })) })
    const first = renderAt('/chat')
    expect(await screen.findByRole('button', { name: 'What is the minimum attendance required?' })).toBeInTheDocument()
    expect(screen.queryByLabelText(/Include drafts/)).toBeNull()
    first.unmount()

    vi.unstubAllGlobals()
    const api = mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'POST /ask': streamResponse(['done', done('x [S1].')]) })
    renderAt('/chat')
    const user = userEvent.setup()
    await user.click(await screen.findByLabelText('Include drafts'))
    await typeAndAsk('draft question?')
    await screen.findByText(/^x/)
    const body = await api.calls.find((r) => r.url.endsWith('/ask'))!.json()
    expect(body.preview_drafts).toBe(true)
  })

  it('refuses questions over 500 characters before sending', async () => {
    const api = mockApi({ 'GET /me': json(makeMe()) })
    renderAt('/chat')
    const box = await screen.findByLabelText('Your question')
    const user = userEvent.setup()
    await user.click(box)
    await user.paste('a'.repeat(501))
    expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled()
    expect(screen.getByText('501/500')).toBeInTheDocument()
    expect(api.calls.filter((r) => r.url.endsWith('/ask'))).toHaveLength(0)
  })
})

describe('personal information warning (SPEC I4)', () => {
  it('warns before sending a phone number; Send anyway sends it', async () => {
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', META], ['done', done('Hall 3 [S1].')]),
    })
    renderAt('/chat')
    expect(await screen.findByText(/Don.t type personal details/)).toBeInTheDocument()
    const user = await typeAndAsk('my number is 9876543210, which hall?')
    expect(await screen.findByRole('alert')).toHaveTextContent('phone number')
    expect(api.calls.filter((r) => r.url.endsWith('/ask'))).toHaveLength(0) // not sent yet
    await user.click(screen.getByRole('button', { name: 'Send anyway' }))
    expect(await screen.findByText(/Hall 3/)).toBeInTheDocument()
    expect(api.calls.filter((r) => r.url.endsWith('/ask'))).toHaveLength(1)
  })

  it("warns about the workspace's roll-number pattern; editing clears the warning", async () => {
    const me = makeMe({ workspace: { ...makeMe().workspace, roll_number_pattern: 'AP\\d{11}' } })
    const api = mockApi({ 'GET /me': json(me) })
    renderAt('/chat')
    const user = await typeAndAsk('result of AP22110010123')
    expect(await screen.findByRole('alert')).toHaveTextContent('roll number')
    await user.click(screen.getByRole('button', { name: 'Edit question' }))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(api.calls.filter((r) => r.url.endsWith('/ask'))).toHaveLength(0)
  })

  it('a normal question is sent at once (no warning)', async () => {
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', META], ['done', done('On Monday [S1].')]),
    })
    renderAt('/chat')
    await typeAndAsk('When is the DBMS exam?')
    expect(await screen.findByText(/On Monday/)).toBeInTheDocument()
    expect(screen.queryByText(/seems to contain/)).toBeNull()
    expect(api.calls.filter((r) => r.url.endsWith('/ask'))).toHaveLength(1)
  })
})


describe('stop, limits and unfinished answers (D101)', () => {
  it('Stop ends the request, hides the unchecked text, and asking again keeps one question', async () => {
    const live = liveStream()
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': () => (api.calls.filter((r) => r.url.endsWith('/ask')).length === 1 ? live.response() : streamResponse(['done', done('On Monday [S1].')])()),
    })
    renderAt('/chat')
    const user = await typeAndAsk('When is the exam?')
    live.send('meta', META)
    live.send('token', { text: 'Half an answer' })
    await screen.findByText(/Half an answer/)
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    expect(screen.getByText('You stopped this answer.')).toBeInTheDocument()
    expect(screen.queryByText(/Half an answer/)).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull() // no error message for the student's own choice
    const sent = api.fetchMock.mock.calls.map(([r]) => r as Request).find((r) => r.url.endsWith('/ask'))!
    expect(sent.signal.aborted).toBe(true) // the server sees the closed request
    await user.click(screen.getByRole('button', { name: 'Ask again' }))
    expect(await screen.findByText(/On Monday/)).toBeInTheDocument()
    expect(screen.getAllByText('When is the exam?')).toHaveLength(1)
  })

  it('a daily limit names the time only when the server knows it', async () => {
    const limit = { code: 'llm_daily_limit', message: "Today's free AI limit is used up. Your question is saved." }
    let known = true
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': () => streamResponse(['meta', META], ['error', known ? { ...limit, retry_after: 734 } : limit])(),
    })
    renderAt('/chat')
    const user = await typeAndAsk('When is the exam?')
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent(/limit is used up.*has room again from about \d{1,2} \w{3} \d{4}, \d{1,2}:\d{2}/)
    known = false
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(screen.getByRole('alert')).not.toHaveTextContent(/has room again/))
    expect(screen.queryByText(/few minutes/)).toBeNull()
  })

  it('leaving in the middle of an answer keeps the question', async () => {
    const live = liveStream()
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': () => live.response() })
    const page = renderAt('/chat')
    await typeAndAsk('When is the exam?')
    live.send('meta', META)
    await waitFor(() => expect(sessionStorage.getItem('askdesk.chat.user-1')).toContain('conv-1'))
    page.unmount()
    renderAt('/chat')
    expect(await screen.findByText('When is the exam?')).toBeInTheDocument()
    expect(screen.getByText(/This answer was not finished/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Try again' })).toBeEnabled()
  })

  it('the page moves for a new question, not while its answer is written', async () => {
    const live = liveStream()
    const scroll = vi.fn()
    Element.prototype.scrollIntoView = scroll
    try {
      mockApi({ 'GET /me': json(makeMe()), 'POST /ask': () => live.response() })
      renderAt('/chat')
      await screen.findByLabelText('Your question')
      expect(scroll).not.toHaveBeenCalled() // an empty chat opens at its top
      await typeAndAsk('When is the exam?')
      const moved = scroll.mock.calls.length
      expect(moved).toBeGreaterThan(0)
      live.send('meta', META)
      live.send('token', { text: 'Exams start ' })
      live.send('token', { text: 'on Monday [S1].' })
      await screen.findByText(/on Monday/)
      live.send('done', done('Exams start on Monday [S1].'))
      live.close()
      await screen.findByRole('button', { name: 'Copy answer' })
      expect(scroll.mock.calls).toHaveLength(moved)
    } finally {
      delete (Element.prototype as Partial<Element>).scrollIntoView
    }
  })

  it('a verified answer names its sources; the documents can be searched instead', async () => {
    let n = 0
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': () =>
        n++
          ? streamResponse(['done', done('From the documents [S1].', { message_id: 'm2' })])()
          : streamResponse([
              'done',
              done('On Monday.', {
                answer_type: 'verified',
                citations: [],
                verified: { id: 'v1', question: 'When is it?', sources: [{ document_id: 'd1', title: 'Exam rules', doc_date: '2026-07-16' }] },
              }),
            ])(),
    })
    renderAt('/chat')
    const user = await typeAndAsk('exam date')
    expect(await screen.findByText('Exam rules, 16 Jul 2026')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Search the documents instead' }))
    expect(await screen.findByText(/From the documents/)).toBeInTheDocument()
    expect(screen.getByText('On Monday.')).toBeInTheDocument() // the first answer stays
    const [first, second] = await Promise.all(api.calls.filter((r) => r.url.endsWith('/ask')).map((r) => r.json()))
    expect(second).toMatchObject({ skip_verified: true, question_id: first.question_id })
  })
})

describe('the chat survives a reload (9C2 ST5)', () => {
  it('every answer stays under its own question, and a second one waits its turn (D91)', async () => {
    const first = liveStream()
    const second = liveStream()
    const asked: string[] = []
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': async (req) => {
        asked.push((await req.json()).question)
        return asked.length === 1 ? first.response() : second.response()
      },
    })
    renderAt('/chat')
    const user = await typeAndAsk('Which events are planned?')
    first.send('meta', META)
    first.send('token', { text: 'Founders Fair [S1].' })
    expect(await screen.findByText(/Founders Fair/)).toBeInTheDocument()

    // the next question is typed while the first answer still comes in
    await user.type(screen.getByLabelText('Your question'), 'Which weekday is wrong?{Enter}')
    expect(asked).toEqual(['Which events are planned?'])

    first.send('done', done('Founders Fair [S1].'))
    first.close()
    await user.click(await screen.findByRole('button', { name: 'Ask' }))
    await waitFor(() => expect(asked).toHaveLength(2))
    second.send('meta', { ...META, user_message_id: 'u2' })
    second.send('done', done('The Rowing Regatta [S1].', { message_id: 'm2' }))
    second.close()

    await waitFor(() => expect(screen.getAllByRole('article', { name: 'Answer' })).toHaveLength(2))
    const [one, two] = screen.getAllByRole('article', { name: 'Answer' })
    await within(two).findByText(/Rowing Regatta/)
    expect(within(one).getByText(/Founders Fair/)).toBeInTheDocument()
    expect(within(two).queryByText(/Founders Fair/)).toBeNull()
    const order = (a: Element, b: Element) => a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING
    expect(order(one, screen.getByText('Which weekday is wrong?'))).toBeTruthy()
    expect(order(screen.getByText('Which weekday is wrong?'), two)).toBeTruthy()
  }, 20_000)

  it('an answer that arrives after the page was left is not shown in the next chat (D91)', async () => {
    const live = liveStream()
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': () => live.response() })
    const page = renderAt('/chat')
    await typeAndAsk('Which events are planned?')
    live.send('meta', META)
    page.unmount()
    sessionStorage.clear()
    renderAt('/chat')
    await screen.findByLabelText('Your question')
    try {
      live.send('done', done('Founders Fair [S1].'))
      live.close()
    } catch {
      // the page cancelled the stream when it was left
    }
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByText(/Founders Fair/)).toBeNull()
  })

  it('restores the messages in the same tab, and logout forgets them', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': streamResponse(['meta', META], ['done', done('The exam is on Monday [S1].')]),
    })
    const first = renderAt('/chat')
    await typeAndAsk('When is the exam?')
    expect(await screen.findByText(/The exam is on Monday/)).toBeInTheDocument()
    await waitFor(() => expect(sessionStorage.getItem('askdesk.chat.user-1')).toContain('conv-1'))
    first.unmount()

    renderAt('/chat') // a reload
    expect(await screen.findByText(/The exam is on Monday/)).toBeInTheDocument()
    expect(screen.getByText('When is the exam?')).toBeInTheDocument()

    const { clearSavedChats } = await import('../auth/session')
    clearSavedChats()
    expect(sessionStorage.getItem('askdesk.chat.user-1')).toBeNull()
  })

  it("another tab logs in as someone else: this tab drops the old user's chat (review P-FE2)", async () => {
    let who = 'user-1'
    mockApi({
      'GET /me': () => json(makeMe({ id: who }))(),
      'POST /ask': streamResponse(['meta', META], ['done', done('The exam is on Monday [S1].')]),
    })
    renderAt('/chat')
    await typeAndAsk('When is the exam?')
    expect(await screen.findByText(/The exam is on Monday/)).toBeInTheDocument()

    // A shared lab PC: another student logs in from a second tab.
    who = 'user-2'
    const other = new BroadcastChannel('askdesk-session')
    other.postMessage('changed')
    await waitFor(() => expect(screen.queryByText('When is the exam?')).toBeNull())
    expect(screen.queryByText(/The exam is on Monday/)).toBeNull()
    expect(sessionStorage.getItem('askdesk.chat.user-2') ?? '').not.toContain('When is the exam?')
    other.close()
  }, 20_000)
})
