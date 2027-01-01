// Review P-FE3: the source viewer calls every hook before its early return for catalog
// citations, so one viewer can switch from a catalog citation to a chunk citation.
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, mockApi } from '../test/render'
import type { Citation } from './ask'
import { SourceViewer } from './SourceViewer'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const CATALOG: Citation = {
  n: 2,
  marker: 'S2',
  chunk_id: null,
  document_id: null,
  title: 'Document list',
  doc_date: '2026-12-17',
  page: null,
  section: null,
  is_ocr: false,
  kind: 'catalog',
  content: 'Exam rules, 15 Jun 2026',
}

const CHUNK: Citation = {
  n: 1,
  marker: 'S1',
  chunk_id: 'chunk-1',
  document_id: 'doc-1',
  title: 'Exam rules',
  doc_date: '2026-06-15',
  page: 1,
  section: null,
  is_ocr: false,
}

describe('source viewer', () => {
  it('can show a catalog citation and then a chunk citation without a hooks crash', async () => {
    mockApi({
      'GET /sources/chunk-1': json({
        chunk_id: 'chunk-1',
        document_id: 'doc-1',
        title: 'Exam rules',
        doc_date: '2026-06-15',
        status: 'published',
        page: 1,
        section: null,
        content: 'Reach the hall 45 minutes early.',
        is_ocr: false,
      }),
    })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const view = (citation: Citation) => (
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <SourceViewer citation={citation} previewDrafts={false} onClose={() => {}} />
        </MemoryRouter>
      </QueryClientProvider>
    )
    const { rerender } = render(view(CATALOG))
    expect(screen.getByText('Exam rules, 15 Jun 2026')).toBeInTheDocument()
    rerender(view(CHUNK))
    expect(await screen.findByText('Reach the hall 45 minutes early.')).toBeInTheDocument()
  })
})
