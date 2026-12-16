// The text behind one citation (SPEC K1): title, date, page or section, and the chunk text,
// loaded through GET /sources/{chunk_id} (the server's permission filter decides).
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
  const source = useQuery({
    queryKey: ['source', citation.chunk_id, previewDrafts],
    queryFn: () =>
      unwrap(
        api.GET('/sources/{chunk_id}', {
          params: { path: { chunk_id: citation.chunk_id }, query: { preview_drafts: previewDrafts } },
        }),
      ),
    retry: false,
  })
  const data = source.data
  const place = placeLabel(data ?? citation)
  return (
    <Dialog title={`Source S${citation.n}`} onClose={onClose}>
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
