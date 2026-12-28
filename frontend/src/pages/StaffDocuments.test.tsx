import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { DocumentOut } from '../api/client'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const STAFF = makeMe({ role: 'staff' })

function makeDoc(overrides: Partial<DocumentOut> = {}): DocumentOut {
  return {
    id: 'doc-1',
    version_group_id: 'group-1',
    version: 1,
    title: 'Exam rules',
    original_filename: 'exam_rules.pdf',
    mime_type: 'application/pdf',
    size_bytes: 52_000,
    page_count: 4,
    status: 'draft',
    visibility: 'everyone',
    category: 'exams',
    doc_date: '2026-01-05',
    failure_reason: null,
    personal_data: null,
    personal_data_confirmed_at: null,
    created_at: '2026-12-01T10:00:00Z',
    published_at: null,
    chunk_count: 3,
    ...overrides,
  }
}

const CHUNKS = [
  { chunk_index: 0, page: 1, section: 'Rules', token_count: 50, content: 'Students must carry ID cards.', embed_text: '', has_embedding: true, is_ocr: false },
  { chunk_index: 1, page: 2, section: null, token_count: 40, content: 'Scanned holiday list text.', embed_text: '', has_embedding: true, is_ocr: true },
]

function detailApi(doc: DocumentOut, extra: Record<string, (req: Request) => Response | Promise<Response>> = {}, versions: DocumentOut[] = [doc]) {
  return mockApi({
    'GET /me': json(STAFF),
    [`GET /documents/${doc.id}`]: json(doc),
    [`GET /documents/${doc.id}/chunks`]: json(CHUNKS),
    'GET /documents': json(versions),
    ...extra,
  })
}

describe('documents list', () => {
  it('lists documents with status badges and filters by status', async () => {
    const api = mockApi({
      'GET /me': json(STAFF),
      'GET /documents': json([
        makeDoc(),
        makeDoc({ id: 'doc-2', title: 'Holidays', status: 'failed', failure_reason: 'Too little text was found.' }),
        makeDoc({ id: 'doc-3', title: 'Fees', status: 'published', visibility: 'staff', version: 2 }),
      ]),
    })
    renderAt('/documents')
    expect(await screen.findByText('Too little text was found.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Holidays/ })).toBeInTheDocument()
    expect(screen.getByText('Staff only')).toBeInTheDocument()
    expect(screen.getByText('v2')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Draft' }))
    await waitFor(() =>
      expect(api.calls.some((r) => new URL(r.url).searchParams.get('status') === 'draft')).toBe(true),
    )
  })

  it('searches, filters by category, and opens on the status in the address (D84)', async () => {
    const api = mockApi({ 'GET /me': json(STAFF), 'GET /documents': json([]) })
    renderAt('/documents?status=draft')
    expect(await screen.findByText('No documents match.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Draft' })).toHaveAttribute('aria-pressed', 'true')
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Search by title, file or department'), 'fee')
    await user.selectOptions(screen.getByLabelText('Category'), 'fees')
    await waitFor(() => {
      const last = new URL(api.calls.at(-1)!.url).searchParams
      expect([last.get('status'), last.get('q'), last.get('category')]).toEqual(['draft', 'fee', 'fees'])
    })
  })

  it('saves the category, the department and which document it changes (D84)', async () => {
    let sent: unknown = null
    const doc = makeDoc({ status: 'published', uploaded_by: 'asha@college.edu' })
    detailApi(doc, {
      'GET /documents': json([doc, makeDoc({ id: 'doc-9', version_group_id: 'g9', title: 'Calendar', status: 'published' })]),
      'PATCH /documents/doc-1': async (req) => {
        sent = await req.json()
        return Response.json(doc)
      },
    })
    renderAt('/documents/doc-1/manage')
    const user = userEvent.setup()
    expect(await screen.findByText(/by asha@college\.edu/)).toBeInTheDocument()
    await user.selectOptions(screen.getByLabelText('Category'), 'calendar')
    await user.type(screen.getByLabelText('Department or office'), 'Exam Cell')
    await user.selectOptions(await screen.findByLabelText('Changes a part of'), 'doc-9')
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(sent).toEqual({ category: 'calendar', department: 'Exam Cell', amends_id: 'doc-9' }))
  })

  it('uploads a PDF with title, date and visibility, then opens it', async () => {
    let sent: FormData | null = null
    mockApi({
      'GET /me': json(STAFF),
      'GET /documents': json([]),
      'POST /documents': async (req) => {
        sent = await req.formData()
        return Response.json(makeDoc({ id: 'new-1', status: 'processing' }), { status: 201 })
      },
      'GET /documents/new-1': json(makeDoc({ id: 'new-1', status: 'processing' })),
    })
    renderAt('/documents')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Upload' }))
    const dialog = screen.getByRole('dialog', { name: 'Upload a document' })
    const file = new File(['%PDF-1.4 test'], 'rules.pdf', { type: 'application/pdf' })
    await user.upload(within(dialog).getByLabelText(/File \(PDF/), file)
    await user.type(within(dialog).getByLabelText('Title'), 'Exam rules 2026')
    await user.type(within(dialog).getByLabelText('Document date'), '2026-01-05')
    await user.selectOptions(within(dialog).getByLabelText('Who can see it'), 'staff')
    await user.click(within(dialog).getByRole('button', { name: 'Upload' }))
    await waitFor(() => expect(window.location.pathname).toBe('/documents/new-1/manage'))
    expect(sent!.get('title')).toBe('Exam rules 2026')
    expect(sent!.get('doc_date')).toBe('2026-01-05')
    expect(sent!.get('visibility')).toBe('staff')
    expect((sent!.get('file') as File).name).toBe('rules.pdf')
    expect(await screen.findByText(/Reading the file/)).toBeInTheDocument()
  })

  it('refuses other file types and files over 20 MB before uploading', async () => {
    const api = mockApi({ 'GET /me': json(STAFF), 'GET /documents': json([]) })
    renderAt('/documents')
    const user = userEvent.setup({ applyAccept: false })
    await user.click(await screen.findByRole('button', { name: 'Upload' }))
    const dialog = screen.getByRole('dialog')
    await user.upload(within(dialog).getByLabelText(/File \(PDF/), new File(['x'], 'notes.txt', { type: 'text/plain' }))
    await user.click(within(dialog).getByRole('button', { name: 'Upload' }))
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Only PDF and Word (.docx) files')
    const big = new File(['x'], 'big.pdf', { type: 'application/pdf' })
    Object.defineProperty(big, 'size', { value: 21 * 1024 * 1024 })
    await user.upload(within(dialog).getByLabelText(/File \(PDF/), big)
    await user.click(within(dialog).getByRole('button', { name: 'Upload' }))
    expect(within(dialog).getByRole('alert')).toHaveTextContent('bigger than 20 MB')
    expect(api.calls.filter((r) => r.method === 'POST')).toHaveLength(0)
  })
})

describe('document detail', () => {
  it('a draft without a date cannot be published until the date is saved', async () => {
    const doc = makeDoc({ doc_date: null })
    let patched: unknown = null
    detailApi(doc, {
      'PATCH /documents/doc-1': async (req) => {
        patched = await req.json()
        return Response.json(makeDoc({ status: 'processing' }))
      },
    })
    renderAt('/documents/doc-1/manage')
    expect(await screen.findByRole('button', { name: 'Publish' })).toBeDisabled()
    expect(screen.getByText('Set the document date first.')).toBeInTheDocument()
    const user = userEvent.setup()
    await user.type(screen.getByLabelText('Document date'), '2026-01-05')
    expect(screen.getByText(/processes the draft again/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(patched).toEqual({ doc_date: '2026-01-05' }))
  })

  it('names the pages that could not be read, and says nothing for older documents', async () => {
    const extraction = {
      counts: { ok: 3, unreadable: 1 },
      ocr_pages: 1,
      pages: [{ page: 4, status: 'unreadable', method: 'ocr', notes: ['No text was found.'] }],
    }
    detailApi(makeDoc({ extraction }))
    const { unmount } = renderAt('/documents/doc-1/manage')
    expect(await screen.findByText('Page 4: No text was found.')).toBeInTheDocument()
    expect(screen.getByText('Could not be read: 1 page')).toBeInTheDocument()
    expect(screen.getByText(/answers cannot use them/)).toBeInTheDocument()
    unmount()
    detailApi(makeDoc())
    renderAt('/documents/doc-1/manage')
    await screen.findByText('Draft preview')
    expect(screen.queryByText('Reading check')).not.toBeInTheDocument()
  })

  it('personal data must be confirmed before publishing', async () => {
    const doc = makeDoc({
      personal_data: { counts: { email: 0, phone: 2 }, samples: [{ kind: 'phone', page: 2, masked: '98******10' }] },
    })
    const api = detailApi(doc, {
      'POST /documents/doc-1/confirm-personal-data': json(makeDoc({ ...doc, personal_data_confirmed_at: '2026-12-16T10:00:00Z' })),
    })
    renderAt('/documents/doc-1/manage')
    expect(await screen.findByText('Phone numbers: 2')).toBeInTheDocument()
    expect(screen.getByText('98******10')).toBeInTheDocument()
    expect(screen.queryByText(/Email addresses/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Publish' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'I checked it: OK to publish' }))
    await waitFor(() => expect(api.calls.some((r) => r.url.endsWith('/confirm-personal-data'))).toBe(true))
  })

  it('publishing asks first and says which version gets replaced', async () => {
    const doc = makeDoc({ id: 'doc-2', version: 2 })
    const old = makeDoc({ id: 'doc-1', version: 1, status: 'published' })
    const api = detailApi(doc, { 'POST /documents/doc-2/publish': json({ ...doc, status: 'published' }) }, [doc, old])
    renderAt('/documents/doc-2/manage')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Publish' }))
    const dialog = screen.getByRole('dialog', { name: 'Publish this document?' })
    await waitFor(() => expect(dialog).toHaveTextContent('Version 1 will be marked replaced'))
    await user.click(within(dialog).getByRole('button', { name: 'Publish' }))
    await waitFor(() => expect(api.calls.some((r) => r.url.endsWith('/doc-2/publish') && r.method === 'POST')).toBe(true))
  })

  it('a 409 from the server is shown', async () => {
    const doc = makeDoc()
    detailApi(doc, {
      'POST /documents/doc-1/publish': json(
        { error: { code: 'newer_version_published', message: 'A newer version of this document is already published.' } },
        409,
      ),
    })
    renderAt('/documents/doc-1/manage')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Publish' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Publish' }))
    expect(await screen.findByText('A newer version of this document is already published.')).toBeInTheDocument()
  })

  it('delete asks first; cancel sends nothing, confirm deletes and goes back', async () => {
    const doc = makeDoc({ status: 'published' })
    const api = detailApi(doc, { 'DELETE /documents/doc-1': () => new Response(null, { status: 204 }) })
    renderAt('/documents/doc-1/manage')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    expect(api.calls.filter((r) => r.method === 'DELETE')).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this document?' })).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(window.location.pathname).toBe('/documents'))
    expect(api.calls.filter((r) => r.method === 'DELETE')).toHaveLength(1)
  })

  it('after a delete the deleted document is not fetched again (9C2 WE11)', async () => {
    const doc = makeDoc({ status: 'published' })
    const api = detailApi(doc, { 'DELETE /documents/doc-1': () => new Response(null, { status: 204 }) })
    renderAt('/documents/doc-1/manage')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    const before = api.calls.length
    await user.click(within(screen.getByRole('dialog', { name: 'Delete this document?' })).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(window.location.pathname).toBe('/documents'))
    await new Promise((r) => setTimeout(r, 100))
    const after = api.calls.slice(before).map((r) => `${r.method} ${new URL(r.url).pathname}`)
    expect(after.filter((c) => c.startsWith('GET') && c.includes('/documents/doc-1'))).toEqual([])
    expect(screen.queryByRole('alert')).toBeNull() // no error flash
  })

  it('unpublish asks first', async () => {
    const doc = makeDoc({ status: 'published' })
    const api = detailApi(doc, { 'POST /documents/doc-1/unpublish': json({ ...doc, status: 'unpublished' }) })
    renderAt('/documents/doc-1/manage')
    const user = userEvent.setup()
    expect(await screen.findByRole('button', { name: 'Unpublish' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Publish' })).toBeNull()
    await user.click(screen.getByRole('button', { name: 'Unpublish' }))
    await user.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Unpublish' }))
    await waitFor(() => expect(api.calls.some((r) => r.url.endsWith('/unpublish'))).toBe(true))
  })

  it('a failed document shows the reason and can be reprocessed', async () => {
    const doc = makeDoc({ status: 'failed', failure_reason: 'The embedding service (Ollama) could not be reached.' })
    const api = detailApi(doc, { 'POST /documents/doc-1/reprocess': json({ ...doc, status: 'processing' }, 202) })
    renderAt('/documents/doc-1/manage')
    expect(await screen.findByText(/could not be reached/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Reprocess' }))
    await waitFor(() => expect(api.calls.some((r) => r.url.endsWith('/reprocess'))).toBe(true))
  })

  it('the draft preview lists the text pieces with an OCR note', async () => {
    detailApi(makeDoc())
    renderAt('/documents/doc-1/manage')
    expect(await screen.findByText('Draft preview')).toBeInTheDocument()
    expect(await screen.findByText('Page 1, Rules')).toBeInTheDocument()
    expect(screen.getAllByText('Scanned text, may contain small errors')).toHaveLength(1)
  })

  it('warns about a synthetic test document, and only then (9E E5)', async () => {
    detailApi(makeDoc({ synthetic_test: true }))
    renderAt('/documents/doc-1/manage')
    expect(await screen.findByText(/synthetic test document/)).toBeInTheDocument()
  })

  it('no synthetic warning on a normal document', async () => {
    detailApi(makeDoc({ synthetic_test: false }))
    renderAt('/documents/doc-1/manage')
    await screen.findByText('Draft preview')
    expect(screen.queryByText(/synthetic test document/)).toBeNull()
  })

  it('uploads a new version of the document', async () => {
    const doc = makeDoc({ status: 'published' })
    let sent: FormData | null = null
    detailApi(doc, {
      'POST /documents/doc-1/versions': async (req) => {
        sent = await req.formData()
        return Response.json(makeDoc({ id: 'doc-9', version: 2, status: 'processing' }), { status: 201 })
      },
      'GET /documents/doc-9': json(makeDoc({ id: 'doc-9', version: 2, status: 'processing' })),
    })
    renderAt('/documents/doc-1/manage')
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Upload new version' }))
    const dialog = screen.getByRole('dialog')
    expect(dialog).toHaveTextContent('The published version stays live') // 9C2 DO4
    await user.upload(within(dialog).getByLabelText(/File \(PDF/), new File(['%PDF-1.4'], 'v2.pdf', { type: 'application/pdf' }))
    await user.click(within(dialog).getByRole('button', { name: 'Upload' }))
    await waitFor(() => expect(window.location.pathname).toBe('/documents/doc-9/manage'))
    expect(sent!.get('visibility')).toBeNull() // "Same as before"
    expect(sent!.get('title')).toBeNull()
  })
})
