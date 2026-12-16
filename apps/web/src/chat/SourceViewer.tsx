// The text behind one citation (SPEC K1): title, date, page or section, and the chunk text,
// loaded through GET /sources/{chunk_id} (the server's permission filter decides).
// The document catalog (SPEC D13) has no chunk: its citation carries its own text.
import { useQuery } from '@tanstack/react-query'
import { api, errorMessage, unwrap } from '../api/client'
import { Alert, Badge, Button, Dialog, Spinner } from '../components/ui'
import type { Citation } from './ask'

export const OCR_NOTE = 'Scanned text, may contain small errors'

export function placeLabel(c: { page: number | null; section: string | null }): string {
  const parts = []
  if (c.page) parts.push(`Page ${c.page}`)
  if (c.section) parts.push(c.section)
  return parts.join(' · ')
}

// 7.7: a short warning for a citation that a later document changed (or a newer version).
export function freshnessNote(citation: Citation): string | null {
  if (citation.changed_by) {
    return `Changed later by ${citation.changed_by.title}${citation.changed_by.doc_date ? ` (${formatDate(citation.changed_by.doc_date)})` : ''}`
  }
  if (citation.newer_version) {
    return `A newer version exists: ${citation.newer_version.title}${citation.newer_version.doc_date ? ` (${formatDate(citation.newer_version.doc_date)})` : ''}`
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

export function SourceViewer({
  citation,
  previewDrafts,
  onClose,
}: {
  citation: Citation
  previewDrafts: boolean
  onClose: () => void
}) {
  // a closest document (SPEC D12) is not a numbered source of the answer
  const heading = citation.marker.startsWith('D') ? `Closest document ${citation.n}` : `Source S${citation.n}`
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
    enabled: !catalog,
  })
  if (catalog) {
    return (
      <Dialog title={heading} onClose={onClose}>
        <div className="flex flex-col gap-3">
          <div>
            <p className="text-base font-semibold text-slate-900">{citation.title}</p>
            <p className="text-sm text-slate-600">The documents you can see, made on {formatDate(citation.doc_date)}</p>
          </div>
          <blockquote className="max-h-[50dvh] overflow-y-auto whitespace-pre-wrap rounded-lg border-l-4 border-blue-300 bg-slate-50 p-3 text-sm leading-relaxed text-slate-800">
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
  const place = placeLabel(data ?? citation)
  return (
    <Dialog title={heading} onClose={onClose}>
      <div className="flex flex-col gap-3">
        <div>
          <p className="text-base font-semibold text-slate-900">{data?.title ?? citation.title}</p>
          <p className="text-sm text-slate-600">
            {formatDate(data?.doc_date ?? citation.doc_date)}
            {place && ` · ${place}`}
          </p>
          <div className="mt-1 flex flex-wrap gap-1">
            {(data?.is_ocr ?? citation.is_ocr) && <Badge tone="amber">{OCR_NOTE}</Badge>}
            {data?.status === 'draft' && <Badge tone="purple">Draft preview</Badge>}
          </div>
        </div>
        {source.isPending && (
          <p className="flex items-center gap-2 text-slate-500">
            <Spinner /> Loading the source text…
          </p>
        )}
        {source.isError && <Alert>{errorMessage(source.error)}</Alert>}
        {data && (
          <blockquote className="max-h-[50dvh] overflow-y-auto whitespace-pre-wrap rounded-lg border-l-4 border-blue-300 bg-slate-50 p-3 text-sm leading-relaxed text-slate-800">
            {data.content}
          </blockquote>
        )}
        <Button variant="secondary" onClick={onClose} className="self-end">
          Close
        </Button>
      </div>
    </Dialog>
  )
}
