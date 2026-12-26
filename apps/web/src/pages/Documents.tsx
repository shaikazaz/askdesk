// Documents: find and read the college's documents without asking a question. The server's
// permission filter decides what is listed; staff-only documents show for staff only.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { ArrowLeft, ChevronLeft, ChevronRight } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useParams, useSearchParams } from 'react-router'
import { type Schemas, api, errorMessage, unwrap } from '../api/client'
import { displayTitle } from '../chat/ask'
import { Highlighted, OCR_NOTE, formatDate } from '../chat/SourceViewer'
import { isStaff, useMe } from '../auth/session'
import { Alert, Badge, Button, PageHeading, SearchField, SelectField, SkeletonRows } from '../components/ui'
import { type AppliesTo, appliesLabel } from '../documents/AppliesTo'

const LIBRARY_KEY = ['library'] as const
const PAGE = 30

function useLibrary(query: { q?: string; category?: string; department?: string; limit?: number }) {
  return useQuery({
    queryKey: [...LIBRARY_KEY, 'list', query],
    queryFn: () => unwrap(api.GET('/library', { params: { query } })),
    placeholderData: keepPreviousData,
    staleTime: 60_000,
    retry: false,
  })
}

export function StudentDocuments() {
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('')
  const [department, setDepartment] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const library = useLibrary({ q: q || undefined, category: category || undefined, department: department || undefined, limit })
  const narrowed = !!(q || category || department)

  return (
    <div className="mx-auto w-full max-w-4xl px-4 py-4">
      <PageHeading>Documents</PageHeading>
      <p className="mb-4 text-ink-600">The official documents AskDesk answers from, newest first.</p>
      <div className="mb-4 grid gap-3 sm:grid-cols-3">
        <SearchField label="Search by title" onSearch={(text) => { setQ(text); setLimit(PAGE) }} />
        <SelectField label="Category" value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">All categories</option>
          {library.data?.categories.map((c) => (
            <option key={c.value} value={c.value}>
              {c.label} ({c.count})
            </option>
          ))}
        </SelectField>
        {!!library.data?.departments.length && (
          <SelectField label="Department or office" value={department} onChange={(e) => setDepartment(e.target.value)}>
            <option value="">All departments</option>
            {library.data.departments.map((d) => (
              <option key={d} value={d}>
                {d}
              </option>
            ))}
          </SelectField>
        )}
      </div>

      {library.isPending && <SkeletonRows label="Loading documents" />}
      {library.isError && <Alert>{errorMessage(library.error)}</Alert>}
      {library.data && (
        <>
          <p role="status" className="mb-2 text-sm text-ink-600">
            {library.data.total} {library.data.total === 1 ? 'document' : 'documents'}
          </p>
          {library.data.items.length === 0 && (
            <p className="rounded-lg border border-dashed border-ink-300 p-6 text-center text-ink-600">
              {narrowed ? 'No documents match. Try fewer words or another category.' : 'No documents are published yet.'}
            </p>
          )}
          <ul className="flex flex-col gap-2">
            {library.data.items.map((doc) => (
              <li key={doc.id}>
                <Link
                  to={`/documents/${doc.id}`}
                  className="flex min-h-11 flex-col gap-1 rounded-lg border border-ink-200 bg-white p-3 hover:border-seal-300 focus-visible:outline-2 focus-visible:outline-seal-700"
                >
                  <span className="break-anywhere font-serif text-xl text-ink-900">{displayTitle(doc.title)}</span>
                  <span className="text-sm text-ink-600">
                    {formatDate(doc.doc_date)}, {doc.category_label}
                    {doc.department && `, ${doc.department}`}
                  </span>
                  <DocumentBadges doc={doc} />
                </Link>
              </li>
            ))}
          </ul>
          {library.data.total > library.data.items.length && limit < 100 && (
            <Button
              variant="secondary"
              className="mt-3"
              busy={library.isFetching}
              onClick={() => setLimit((n) => Math.min(100, n + PAGE))}
            >
              Show more
            </Button>
          )}
          {library.data.total > 100 && limit >= 100 && (
            <p className="mt-3 text-sm text-ink-600">The first 100 are shown. Search or choose a category to find the rest.</p>
          )}
        </>
      )}
    </div>
  )
}

function DocumentBadges({ doc }: { doc: Schemas['LibraryItem'] }) {
  const forWhom = appliesLabel(doc.applies_to as AppliesTo)
  if (doc.version < 2 && !doc.staff_only && forWhom === 'Everyone') return null
  return (
    <span className="flex flex-wrap gap-1">
      {doc.version > 1 && <Badge>Version {doc.version}</Badge>}
      {doc.staff_only && <Badge tone="amber">Staff only</Badge>}
      {forWhom !== 'Everyone' && <Badge tone="blue">For {forWhom}</Badge>}
    </span>
  )
}

export function DocumentPage() {
  const { documentId = '' } = useParams()
  const { data: me } = useMe()
  const [params, setParams] = useSearchParams()
  const state = useLocation().state as { mark?: string | null } | null
  const document = useQuery({
    queryKey: [...LIBRARY_KEY, 'one', documentId],
    queryFn: () => unwrap(api.GET('/library/{document_id}', { params: { path: { document_id: documentId } } })),
    retry: false,
  })
  const parts = document.data?.parts ?? []
  const asked = Number(params.get('part'))
  // a page without text (a picture only) has no part: the nearest one before it opens
  const part = parts.includes(asked) ? asked : ([...parts].reverse().find((p) => p < asked) ?? parts[0])
  const at = parts.indexOf(part)
  const text = useQuery({
    queryKey: [...LIBRARY_KEY, 'part', documentId, part],
    queryFn: () =>
      unwrap(api.GET('/library/{document_id}/parts/{part}', { params: { path: { document_id: documentId, part } } })),
    enabled: part !== undefined,
    retry: false,
  })
  const top = useRef<HTMLDivElement>(null)
  const shown = useRef(part)
  useEffect(() => {
    if (shown.current !== undefined && shown.current !== part) top.current?.scrollIntoView?.({ block: 'start' })
    shown.current = part
  }, [part])
  const open = (p: number) => setParams({ part: String(p) }, { replace: true, state })
  const word = document.data?.has_pages ? 'Page' : 'Part'

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to="/documents" className="inline-flex min-h-11 items-center text-seal-800 underline">
          <ArrowLeft aria-hidden="true" size={16} strokeWidth={1.75} className="mr-1" />
          All documents
        </Link>
        {isStaff(me) && (
          <Link to={`/documents/${documentId}/manage`} className="inline-flex min-h-11 items-center text-seal-800 underline">
            Manage this document
          </Link>
        )}
      </div>
      {document.isPending && <SkeletonRows label="Loading the document" />}
      {document.isError && <Alert>{errorMessage(document.error)}</Alert>}
      {document.data && (
        <>
          <div className="flex flex-col gap-2">
            <h1 className="break-anywhere text-3xl text-ink-900">{displayTitle(document.data.title)}</h1>
            <p className="text-sm text-ink-600">
              {formatDate(document.data.doc_date)}, {document.data.category_label}
              {document.data.department && `, ${document.data.department}`}
            </p>
            <DocumentBadges doc={document.data} />
          </div>
          {document.data.changed_by && (
            <Alert kind="warning">
              A part of this was changed later by{' '}
              <Link to={`/documents/${document.data.changed_by.document_id}`} className="underline">
                {displayTitle(document.data.changed_by.title)}
              </Link>{' '}
              ({formatDate(document.data.changed_by.doc_date)}).
            </Alert>
          )}
          {document.data.changes && (
            <Alert kind="info">
              This changes a part of{' '}
              <Link to={`/documents/${document.data.changes.document_id}`} className="underline">
                {displayTitle(document.data.changes.title)}
              </Link>
              .
            </Alert>
          )}
          {parts.length === 0 ? (
            <Alert kind="info">No text was read from this document.</Alert>
          ) : (
            <div ref={top} className="flex scroll-mt-20 flex-col gap-3">
              <nav aria-label="Pages" className="flex items-end justify-between gap-2">
                <Button variant="secondary" disabled={at <= 0} onClick={() => open(parts[at - 1])}>
                  <ChevronLeft aria-hidden="true" size={16} strokeWidth={1.75} />
                  Previous
                </Button>
                <label className="flex flex-col text-sm text-ink-600">
                  <span className="sr-only">Go to {word.toLowerCase()}</span>
                  <select
                    value={part}
                    onChange={(e) => open(Number(e.target.value))}
                    className="min-h-11 rounded-lg border border-ink-500 bg-white px-3 text-base text-ink-900 focus-visible:outline-2 focus-visible:outline-seal-700"
                  >
                    {parts.map((p) => (
                      <option key={p} value={p}>
                        {word} {p} of {document.data.page_count ?? parts.length}
                      </option>
                    ))}
                  </select>
                </label>
                <Button variant="secondary" disabled={at >= parts.length - 1} onClick={() => open(parts[at + 1])}>
                  Next
                  <ChevronRight aria-hidden="true" size={16} strokeWidth={1.75} />
                </Button>
              </nav>
              {text.isPending && <SkeletonRows label="Loading the page" />}
              {text.isError && <Alert>{errorMessage(text.error)}</Alert>}
              {text.data && (
                <article
                  aria-label={`${word} ${part}`}
                  className="break-anywhere whitespace-pre-wrap rounded-lg border border-ink-200 bg-white p-4 text-base leading-relaxed text-ink-800"
                >
                  {text.data.is_ocr && (
                    <p className="mb-2">
                      <Badge tone="amber">{OCR_NOTE}</Badge>
                    </p>
                  )}
                  <Highlighted text={text.data.content} mark={state?.mark ?? null} />
                </article>
              )}
              <p className="text-sm text-ink-600">
                This is the text AskDesk read from the file. Tables are shown row by row.
              </p>
            </div>
          )}
        </>
      )}
    </div>
  )
}
