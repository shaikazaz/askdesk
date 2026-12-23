// The text behind one citation (SPEC K1): title, date, page or section, and the chunk text,
// loaded through GET /sources/{chunk_id} (the server's permission filter decides).
// The document catalog (SPEC D13) has no chunk: its citation carries its own text.
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router'
import { api, errorMessage, unwrap } from '../api/client'
import { Alert, Badge, Button, Dialog, Spinner } from '../components/ui'
import { type Citation, displayTitle, shownNumber } from './ask'

export const OCR_NOTE = 'Scanned text, may contain small errors'

export function placeLabel(c: { page: number | null; section: string | null }): string {
  const parts = []
  if (c.page) parts.push(`Page ${c.page}`)
  if (c.section) parts.push(c.section)
  return parts.join(', ')
}

// 7.7: a short warning for a citation that a later document changed (or a newer version).
export function freshnessNote(citation: Citation): string | null {
  if (citation.changed_by) {
    return `Changed later by ${displayTitle(citation.changed_by.title)}${citation.changed_by.doc_date ? ` (${formatDate(citation.changed_by.doc_date)})` : ''}`
  }
  if (citation.newer_version) {
    return `A newer version exists: ${displayTitle(citation.newer_version.title)}${citation.newer_version.doc_date ? ` (${formatDate(citation.newer_version.doc_date)})` : ''}`
  }
  return null
}

export function formatDate(iso: string | null | undefined): string {
  if (!iso) return 'No date'
  const [y, m, d] = iso.split('-').map(Number)
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

// 9D ST6: the sentence of the source that supports the answer. The answer's sentences that
// cite this source are compared word by word with the source's sentences; the best match
// (at least 3 shared words of 4+ letters) is highlighted.
const WORD = /[\p{L}\p{N}]{4,}/gu
function words(text: string): Set<string> {
  return new Set((text.toLowerCase().match(WORD) ?? []).filter((w) => !/^s\d+$/.test(w)))
}
export function supportingSentence(answer: string, n: number, content: string): string | null {
  const cited = answer.split(/(?<=[.!?])\s+|\n+/).filter((x) => x.includes(`[S${n}]`))
  if (!cited.length) return null
  const want = words(cited.join(' '))
  let best: string | null = null
  let score = 2
  for (const sentence of content.split(/(?<=[.!?])\s+|\n+/)) {
    const shared = [...words(sentence)].filter((w) => want.has(w)).length
    if (shared > score) {
      score = shared
      best = sentence.trim()
    }
  }
  return best
}

export function Highlighted({ text, mark }: { text: string; mark: string | null }) {
  const at = mark ? text.indexOf(mark) : -1
  if (!mark || at < 0) return <>{text}</>
  return (
    <>
      {text.slice(0, at)}
      <mark className="animate-mark-in rounded bg-warn-100 px-1 text-ink-900">{mark}</mark>
      {text.slice(at + mark.length)}
    </>
  )
}

export function SourceViewer({
  citation,
  previewDrafts,
  onClose,
  answer = '',
}: {
  citation: Citation
  previewDrafts: boolean
  onClose: () => void
  answer?: string
}) {
  // a closest document (SPEC D12) is not a numbered source of the answer
  const heading = citation.marker.startsWith('D') ? `Closest document ${citation.n}` : `Source ${shownNumber(citation)}`
  const [wholePage, setWholePage] = useState(false)
  const chunkId = citation.chunk_id
  const catalog = citation.kind === 'catalog' || !chunkId
  const source = useQuery({
    queryKey: ['source', chunkId, previewDrafts],
    queryFn: () =>
      unwrap(
        api.GET('/sources/{chunk_id}', {
          params: { path: { chunk_id: chunkId ?? '' }, query: { preview_drafts: previewDrafts } },
        }),
      ),
    retry: false,
    enabled: !catalog && !citation.moved,
  })
  // Review P-FE3: every hook runs before the early return below (Rules of Hooks), so the same
  // viewer can show a catalog citation and then a chunk citation without a crash.
  const page = useQuery({
    queryKey: ['source-page', chunkId, previewDrafts],
    queryFn: () =>
      unwrap(
        api.GET('/sources/{chunk_id}/page', {
          params: { path: { chunk_id: chunkId ?? '' }, query: { preview_drafts: previewDrafts } },
        }),
      ),
    retry: false,
    enabled: wholePage && !catalog,
  })
  if (catalog) {
    return (
      <Dialog title={heading} onClose={onClose}>
        <div className="flex flex-col gap-3">
          <div>
            <p className="text-base font-semibold text-ink-900">{displayTitle(citation.title)}</p>
            <p className="text-sm text-ink-600">The documents you can see, made on {formatDate(citation.doc_date)}</p>
          </div>
          <blockquote className="max-h-[50dvh] overflow-y-auto whitespace-pre-wrap rounded-lg border-l-4 border-seal-700 bg-ink-50 p-3 text-base leading-relaxed text-ink-800">
            {citation.content}
          </blockquote>
          <Button variant="secondary" onClick={onClose} className="self-end">
            Close
          </Button>
        </div>
      </Dialog>
    )
  }
  const data = source.data
  // D84: the whole document, opened at this page (a staff draft is not in the library)
  const libraryLink = citation.document_id && !previewDrafts && data?.status !== 'draft'
  const place = placeLabel(data ?? citation)
  const text = wholePage && page.data ? page.data.content : data?.content ?? ''
  const mark = data ? supportingSentence(answer, citation.n, data.content) : null
  return (
    <Dialog title={heading} onClose={onClose}>
      <div className="flex flex-col gap-3">
        <div>
          <p className="break-anywhere font-serif text-xl text-ink-900">{displayTitle(data?.title ?? citation.title)}</p>
          <p className="text-sm text-ink-600">
            {formatDate(data?.doc_date ?? citation.doc_date)}
            {place && `, ${place}`}
          </p>
          <div className="mt-1 flex flex-wrap gap-1">
            {(data?.is_ocr ?? citation.is_ocr) && <Badge tone="amber">{OCR_NOTE}</Badge>}
            {data?.status === 'draft' && <Badge tone="draft">Draft preview</Badge>}
          </div>
        </div>
        {citation.moved && (
          <p className="text-ink-700">This document was read again after your question. Open it to see the page.</p>
        )}
        {source.isPending && !citation.moved && (
          <p className="flex items-center gap-2 text-ink-500">
            <Spinner /> Loading the source text…
          </p>
        )}
        {source.isError && <Alert>{errorMessage(source.error)}</Alert>}
        {data && (
          <blockquote className="max-h-[50dvh] overflow-y-auto whitespace-pre-wrap rounded-lg border-l-4 border-seal-700 bg-ink-50 p-3 text-base leading-relaxed text-ink-800">
            <Highlighted text={text} mark={mark} />
          </blockquote>
        )}
        {mark && <p className="text-sm text-ink-600">The highlighted sentence supports the answer.</p>}
        {page.isError && <Alert>{errorMessage(page.error)}</Alert>}
        {data?.page != null && !wholePage && (
          <Button variant="ghost" className="self-start px-2" busy={page.isFetching} onClick={() => setWholePage(true)}>
            Open page {data.page}
          </Button>
        )}
        <div className="flex flex-wrap items-center justify-between gap-2">
          {libraryLink ? (
            <Link
              to={`/library/${citation.document_id}${(data?.page ?? citation.page) ? `?part=${data?.page ?? citation.page}` : ''}`}
              state={{ mark }}
              className="inline-flex min-h-11 items-center text-seal-800 underline"
            >
              Read the whole document
            </Link>
          ) : (
            <span />
          )}
          <Button variant="secondary" onClick={onClose}>
            Close
          </Button>
        </div>
      </div>
    </Dialog>
  )
}
