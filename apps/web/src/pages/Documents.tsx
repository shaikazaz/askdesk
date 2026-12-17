// Staff documents list (SPEC K1, B2): every document with its status, newest first.
// Phone: one card per row, filters scroll sideways. The list refreshes itself while a
// document is still processing.
import { useState } from 'react'
import { Link } from 'react-router'
import { type DocStatus, errorMessage } from '../api/client'
import { formatDate } from '../chat/SourceViewer'
import { Alert, Badge, Button, PageHeading, SkeletonRows } from '../components/ui'
import { STATUS_LABEL, STATUS_TONE, useDocuments } from '../documents/api'
import { UploadDialog } from '../documents/UploadDialog'

const FILTERS: (DocStatus | 'all')[] = ['all', 'draft', 'processing', 'failed', 'published', 'replaced', 'unpublished']

export function DocumentsPage() {
  const [filter, setFilter] = useState<DocStatus | 'all'>('all')
  const [uploading, setUploading] = useState(false)
  const docs = useDocuments(filter === 'all' ? undefined : filter)

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-4">
      <PageHeading actions={<Button onClick={() => setUploading(true)}>Upload</Button>}>Documents</PageHeading>

      <div role="group" aria-label="Filter by status" className="-mx-4 mb-3 flex gap-2 overflow-x-auto px-4 pb-1">
        {FILTERS.map((f) => (
          <button
            key={f}
            type="button"
            aria-pressed={filter === f}
            onClick={() => setFilter(f)}
            className={`min-h-11 shrink-0 rounded-lg border px-4 text-sm font-medium ${
              filter === f ? 'border-seal-800 bg-seal-800 text-white' : 'border-ink-300 bg-white text-ink-700'
            }`}
          >
            {f === 'all' ? 'All' : STATUS_LABEL[f]}
          </button>
        ))}
      </div>

      {docs.isPending && <SkeletonRows label="Loading documents" />}
      {docs.isError && <Alert>{errorMessage(docs.error)}</Alert>}
      {docs.data && docs.data.length === 0 && (
        <p className="rounded-lg border border-dashed border-ink-300 p-6 text-center text-ink-600">
          No documents here yet. Tap Upload to add a PDF or Word file.
        </p>
      )}

      <ul className="flex flex-col gap-2">
        {docs.data?.map((doc) => (
          <li key={doc.id}>
            <Link
              to={`/documents/${doc.id}`}
              className="flex min-h-11 flex-col gap-1 rounded-lg border border-ink-200 bg-white p-3 hover:border-seal-300 focus-visible:outline-2 focus-visible:outline-seal-700"
            >
              <span className="flex flex-wrap items-center gap-2">
                <span className="break-anywhere font-semibold text-ink-900">{doc.title}</span>
                <Badge tone={STATUS_TONE[doc.status]}>{STATUS_LABEL[doc.status]}</Badge>
                {doc.version > 1 && <Badge>v{doc.version}</Badge>}
                {doc.visibility === 'staff' && <Badge tone="amber">Staff only</Badge>}
                {doc.personal_data && !doc.personal_data_confirmed_at && doc.status === 'draft' && (
                  <Badge tone="red">Check personal data</Badge>
                )}
              </span>
              <span className="break-anywhere text-sm text-ink-500">
                {formatDate(doc.doc_date)}, {doc.original_filename}
              </span>
              {doc.status === 'failed' && doc.failure_reason && (
                <span className="text-sm text-danger-700">{doc.failure_reason}</span>
              )}
            </Link>
          </li>
        ))}
      </ul>

      {uploading && <UploadDialog onClose={() => setUploading(false)} />}
    </div>
  )
}
