// 9D: the student-facing additions to chat (ST2 note, ST6 highlight + whole page, ST7 year chip,
// ST8/ST9 answered date + copy, "What's new") and the dialog fixes (WE4).
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import type { Citation } from '../chat/ask'
import { supportingSentence } from '../chat/SourceViewer'
import { Button, Dialog } from '../components/ui'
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
  is_ocr: false,
}
const META = { conversation_id: 'conv-1', user_message_id: 'u1', standalone_question: 'q', prompt_version: 'answer-v4', mode: 'normal' }
const sse = (event: string, data: unknown) => `event: ${event}\ndata: ${JSON.stringify(data)}\n\n`
function answer(content: string, extra: Record<string, unknown> = {}, citations: Citation[] = [CITE]) {
  const done = { message_id: 'm1', conversation_id: 'conv-1', answer_type: 'answer', content, citations, ...extra }
  return () =>
    new Response(sse('meta', META) + sse('done', done), { headers: { 'content-type': 'text/event-stream' } })
}
async function ask(question: string) {
  const user = userEvent.setup()
  await user.type(await screen.findByLabelText('Your question'), question)
  await user.click(screen.getByRole('button', { name: 'Ask' }))
  return user
}

describe('supportingSentence (ST6)', () => {
  const source = 'The college reopens in June. End-semester exams start on 5 January 2026 for all branches. Fees are due.'
  it('picks the source sentence that shares the most words with the cited answer sentence', () => {
    expect(supportingSentence('End-semester exams start on 5 January [S1].', 1, source)).toBe(
      'End-semester exams start on 5 January 2026 for all branches.',
    )
  })
  it('gives nothing when no answer sentence cites this source, or nothing matches well', () => {
    expect(supportingSentence('End-semester exams start on 5 January [S2].', 1, source)).toBeNull()
    expect(supportingSentence('Holidays are long [S1].', 1, source)).toBeNull()
  })
})

describe('chat answer extras (9D)', () => {
  it('highlights the supporting sentence and opens the whole page on request (ST6)', async () => {
    const api = mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answer('End-semester exams start on 5 January [S1].'),
      'GET /sources/chunk-1': json({
        chunk_id: 'chunk-1',
        document_id: 'doc-1',
        title: 'Exam rules',
        doc_date: '2025-07-16',
        status: 'published',
        page: 3,
        section: 'Exams',
        is_ocr: false,
        content: 'Read this notice. End-semester exams start on 5 January 2026.',
      }),
      'GET /sources/chunk-1/page': json({
        document_id: 'doc-1',
        title: 'Exam rules',
        doc_date: '2025-07-16',
        page: 3,
        content: 'Page header.\n\nRead this notice. End-semester exams start on 5 January 2026.\n\nSigned, Controller.',
      }),
    })
    renderAt('/chat')
    const user = await ask('When do exams start?')
    await user.click(await screen.findByRole('button', { name: /^Source 1 from Exam rules/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Source 1' })
    const mark = await within(dialog).findByText('End-semester exams start on 5 January 2026.', { selector: 'mark' })
    expect(mark.tagName).toBe('MARK')
    expect(within(dialog).getByText('The highlighted sentence supports the answer.')).toBeInTheDocument()
    expect(api.calls.some((r) => r.url.includes('/page'))).toBe(false) // only on request
    await user.click(within(dialog).getByRole('button', { name: 'Open page 3' }))
    expect(await within(dialog).findByText(/Signed, Controller\./)).toBeInTheDocument()
    expect(within(dialog).getByText('End-semester exams start on 5 January 2026.', { selector: 'mark' })).toBeInTheDocument()
    const pageCall = api.calls.find((r) => r.url.includes('/page'))!
    expect(new URL(pageCall.url).searchParams.get('preview_drafts')).toBe('false')
  })

  it('a hidden page shows the server reason, not a blank (ST6 negative)', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answer('Exams start on 5 January [S1].'),
      'GET /sources/chunk-1': json({ ...CITE, status: 'published', content: 'Exams start on 5 January.' }),
      'GET /sources/chunk-1/page': json({ error: { code: 'not_found', message: 'This source is not available.' } }, 404),
    })
    renderAt('/chat')
    const user = await ask('When do exams start?')
    await user.click(await screen.findByRole('button', { name: /^Source 1 from Exam rules/ }))
    const dialog = await screen.findByRole('dialog', { name: 'Source 1' })
    await user.click(await within(dialog).findByRole('button', { name: 'Open page 3' }))
    expect(await within(dialog).findByText('This source is not available.')).toBeInTheDocument()
  })

  it('marks a source from an earlier academic year, and not one from this year (ST7)', async () => {
    const now = new Date()
    const start = now.getMonth() >= 6 ? now.getFullYear() : now.getFullYear() - 1
    const thisYear = `AY ${start}-${String(start + 1).slice(2)}`
    const oldYear = `AY ${start - 1}-${String(start).slice(2)}`
    const old: Citation = { ...CITE, academic_year: oldYear }
    const current: Citation = { ...CITE, n: 2, marker: 'S2', chunk_id: 'chunk-2', title: 'Fee notice', academic_year: thisYear }
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answer('Exams start in January [S1]. Fees are due [S2].', {}, [old, current]),
    })
    renderAt('/chat')
    await ask('When do exams start?')
    const article = await screen.findByRole('article', { name: 'Answer' })
    expect(await within(article).findByText(`From ${oldYear}`)).toBeInTheDocument()
    expect(within(article).queryByText(`From ${thisYear}`)).toBeNull()
  })

  it('says how many sentences the source check removed (ST2), and nothing when none were', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answer('Exams start on 5 January [S1].', { checks: { dropped_uncited: 1, dropped_ungrounded: 1 } }),
    })
    renderAt('/chat')
    await ask('When do exams start?')
    expect(await screen.findByText(/2 sentences removed: its source didn.t support it\./)).toBeInTheDocument()
  })

  it('no removed-sentence note on a clean answer (ST2 negative)', async () => {
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': answer('Exams start on 5 January [S1].', { checks: {} }) })
    renderAt('/chat')
    await ask('When do exams start?')
    await screen.findByRole('article', { name: 'Answer' })
    expect(screen.queryByText(/removed: its source/)).toBeNull()
  })

  it('shows the answer date and copies the answer with its sources (ST8, ST9)', async () => {
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': answer('Exams start on 5 January [S1].') })
    renderAt('/chat')
    const user = await ask('When do exams start?') // userEvent puts a fake clipboard on navigator
    const article = await screen.findByRole('article', { name: 'Answer' })
    expect(within(article).getByText(/^Answered \d{1,2} \w{3} \d{4}$/)).toBeInTheDocument()
    await user.click(within(article).getByRole('button', { name: 'Copy answer' }))
    await within(article).findByRole('button', { name: 'Copied' })
    const copied = await navigator.clipboard.readText()
    expect(copied).toContain('Exams start on 5 January [Source 1].')
    expect(copied).toContain('Source 1: Exam rules, 16 Jul 2025, page 3')
    expect(copied).toMatch(/Answered \d{1,2} \w{3} \d{4} by AskDesk/)
  })

  it("lists what's new before the first question, and hides the list when there is nothing", async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'GET /whats-new': json([
        { title: 'Circular 16: Exam timetable', doc_date: '2026-12-10', kind: 'Circular', document_id: 'd1' },
        { title: 'Notification 64: Holidays', doc_date: '2026-12-01', kind: 'Notification', document_id: 'd2' },
      ]),
    })
    renderAt('/chat')
    const section = await screen.findByRole('region', { name: "What's new" })
    expect(within(section).getByText('Circular 16: Exam timetable')).toBeInTheDocument()
    expect(within(section).getByText('10 Dec 2026')).toBeInTheDocument()
  })

  it("no What's new heading when the list is empty", async () => {
    mockApi({ 'GET /me': json(makeMe()), 'GET /whats-new': json([]) })
    renderAt('/chat')
    await screen.findByLabelText('Your question')
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByRole('heading', { name: "What's new" })).toBeNull()
  })
})

describe('personal records (9E E2)', () => {
  const OWN = "AskDesk answers from published rules and circulars; it can't see personal records like your attendance, marks or fees. Check the ERP portal or ask a coordinator."
  it('an own-record question gets the fixed reply and the coordinator offer', async () => {
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': answer(OWN, { answer_type: 'personal' }, []) })
    renderAt('/chat')
    await ask('meri attendance kitni hai')
    const article = await screen.findByRole('article', { name: 'Answer' })
    expect(within(article).getByText(/can't see personal records/)).toBeInTheDocument()
    expect(within(article).getByRole('button', { name: 'Ask a coordinator' })).toBeInTheDocument()
  })

  it('a close-call refusal offers the coordinator (9G)', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'POST /ask': answer("AskDesk can't share marks, attendance or contact details of other people.", { answer_type: 'refused', offer_coordinator: true }, []),
    })
    renderAt('/chat')
    await ask('ravi ke marks kitne hai')
    const article = await screen.findByRole('article', { name: 'Answer' })
    expect(within(article).getByRole('button', { name: 'Ask a coordinator' })).toBeInTheDocument()
  })

  it('a partial answer offers the coordinator once (D88)', async () => {
    const text = 'Locker registration: 28.10.2031 [S1].\n\nI found nothing I could check about: canteen menu.'
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': answer(text, { answer_type: 'answer', partial: true, offer_coordinator: true }) })
    renderAt('/chat')
    await ask('locker registration and canteen menu')
    const article = await screen.findByRole('article', { name: 'Answer' })
    expect(within(article).getByText('Partial answer')).toBeInTheDocument()
    expect(within(article).getAllByRole('button', { name: 'Ask a coordinator' })).toHaveLength(1)
  })

  it("someone else's records: refused, and no coordinator offer", async () => {
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': answer("AskDesk can't share marks, attendance or contact details of other people.", { answer_type: 'refused' }, []) })
    renderAt('/chat')
    await ask("Ravi's marks")
    const article = await screen.findByRole('article', { name: 'Answer' })
    expect(within(article).getByText(/other people/)).toBeInTheDocument()
    expect(within(article).queryByRole('button', { name: 'Ask a coordinator' })).toBeNull()
  })
})

describe('motion (9D 9C.4a)', () => {
  it('the streamed draft shows the newest chunk on its own (it fades in), with readable markers', async () => {
    const enc = new TextEncoder()
    let ctl!: ReadableStreamDefaultController<Uint8Array>
    const stream = new ReadableStream<Uint8Array>({ start: (c) => void (ctl = c) })
    const send = (event: string, data: unknown) => ctl.enqueue(enc.encode(sse(event, data)))
    mockApi({ 'GET /me': json(makeMe()), 'POST /ask': () => new Response(stream, { headers: { 'content-type': 'text/event-stream' } }) })
    renderAt('/chat')
    await ask('When do exams start?')
    send('meta', META)
    send('token', { text: 'Exams start on 5 January [S1]. ' })
    send('token', { text: 'Bring a pen.' })
    const fresh = await screen.findByText('Bring a pen.')
    expect(fresh.tagName).toBe('SPAN')
    expect(fresh).toHaveClass('animate-fade-in')
    expect(fresh.parentElement).toHaveTextContent('Exams start on 5 January [Source 1]. Bring a pen.')
    expect(screen.getByText(/Checking sources/)).toBeInTheDocument()
    ctl.close()
  })

  it('loading lists show skeleton rows, not a spinner', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'GET /documents': () => new Promise<Response>(() => undefined) })
    renderAt('/documents')
    const loading = await screen.findByRole('status', { name: 'Loading documents' })
    expect(loading.querySelectorAll('[aria-hidden="true"]')).toHaveLength(3)
  })
})

describe('Dialog (WE4)', () => {
  function Two() {
    const [outer, setOuter] = useState(true)
    const [inner, setInner] = useState(false)
    return (
      <>
        {outer && (
          <Dialog title="Delete this document?" onClose={() => setOuter(false)}>
            <Button onClick={() => setInner(true)}>Delete</Button>
            <Button>Cancel</Button>
          </Dialog>
        )}
        {inner && (
          <Dialog title="Confirm your password" onClose={() => setInner(false)} onTop>
            <input aria-label="Password" />
            <Button>Confirm</Button>
          </Dialog>
        )}
      </>
    )
  }

  it('keeps Tab inside the dialog and Escape closes only the dialog on top', async () => {
    const user = userEvent.setup()
    render(<Two />)
    const outer = screen.getByRole('dialog', { name: 'Delete this document?' })
    expect(within(outer).getByRole('button', { name: 'Delete' })).toHaveFocus()
    await user.tab()
    expect(within(outer).getByRole('button', { name: 'Cancel' })).toHaveFocus()
    await user.tab() // wraps to the first control, never to the page behind
    expect(within(outer).getByRole('button', { name: 'Delete' })).toHaveFocus()
    await user.tab({ shift: true })
    expect(within(outer).getByRole('button', { name: 'Cancel' })).toHaveFocus()

    await user.click(within(outer).getByRole('button', { name: 'Delete' }))
    const inner = screen.getByRole('dialog', { name: 'Confirm your password' })
    expect(within(inner).getByLabelText('Password')).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'Confirm your password' })).toBeNull()
    expect(screen.getByRole('dialog', { name: 'Delete this document?' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('makes the app behind the dialog inert while it is open', async () => {
    const root = document.createElement('div')
    root.id = 'root'
    document.body.appendChild(root)
    try {
      const user = userEvent.setup()
      render(<Two />, { container: root })
      // The dialog is portalled to <body>, so it stays usable while #root is inert.
      expect(root.hasAttribute('inert')).toBe(true)
      expect(root.contains(screen.getByRole('dialog'))).toBe(false)
      await user.keyboard('{Escape}')
      expect(root.hasAttribute('inert')).toBe(false)
    } finally {
      root.remove()
    }
  })
})
