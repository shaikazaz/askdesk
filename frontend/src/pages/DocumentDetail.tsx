// One document (SPEC K1, B2-B7): details and date edit, personal-data review and confirm,
// publish, new version, unpublish, delete (each with a confirm dialog), and the draft
// preview (the chunks students would search). Buttons only appear when the action is
// allowed in the current status; the server checks again (409 for a wrong change).
import { useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useEffect, useRef, useState } from 'react'
import { ArrowLeft } from 'lucide-react'
import { Link, useNavigate, useParams } from 'react-router'
import { type DocumentOut, errorMessage } from '../api/client'
import { OCR_NOTE, formatDate } from '../chat/SourceViewer'
import { Alert, Badge, Button, ConfirmDialog, PageHeading, SelectField, SkeletonRows, Spinner, TextField } from '../components/ui'
import {
  CATEGORIES,
  CATEGORY_LABEL,
  type Category,
  STATUS_LABEL,
  STATUS_TONE,
  formatSize,
  useChunks,
  useDeleteDoc,
  forgetDeletedDoc,
  useDocAction,
  useDocument,
  useDocuments,
  useUpdateDoc,
  useVersions,
} from '../documents/api'
import { type AppliesTo, AppliesToPicker, EVERYONE, appliesLabel } from '../documents/AppliesTo'
import { UploadDialog } from '../documents/UploadDialog'
import { formatDay, formatWhen } from '../components/format'

type PersonalData = { counts?: Record<string, number>; samples?: { kind: string; page: number | null; masked: string }[] }
const KIND_LABEL: Record<string, string> = { email: 'Email addresses', phone: 'Phone numbers', roll_number: 'Roll numbers' }

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="rounded-lg border border-ink-200 bg-white p-4">
      <h2 className="mb-3 text-xl font-semibold text-ink-900">{title}</h2>
      {children}
    </section>
  )
}

export function publishBlockers(doc: DocumentOut): string[] {
  const reasons = []
  if (!doc.doc_date) reasons.push('Set the document date first.')
  if (doc.personal_data && !doc.personal_data_confirmed_at) reasons.push('Check and confirm the personal data first.')
  return reasons
}

function DetailsForm({ doc }: { doc: DocumentOut }) {
  const editable = doc.status === 'draft' || doc.status === 'failed'
  const [title, setTitle] = useState(doc.title)
  const [docDate, setDocDate] = useState(doc.doc_date ?? '')
  const [visibility, setVisibility] = useState(doc.visibility)
  const initialApplies = (doc.applies_to as AppliesTo | undefined) ?? EVERYONE
  const [appliesTo, setAppliesTo] = useState<AppliesTo>(initialApplies)
  const [category, setCategory] = useState(doc.category as Category)
  const [department, setDepartment] = useState(doc.department ?? '')
  const [amends, setAmends] = useState(doc.amends_id ?? '')
  const published = useDocuments('published')
  const others = (published.data ?? []).filter((d) => d.version_group_id !== doc.version_group_id)
  const update = useUpdateDoc(doc.id)
  const changes: {
    title?: string
    doc_date?: string | null
    visibility?: 'everyone' | 'staff'
    applies_to?: AppliesTo
    category?: Category
    department?: string
    amends_id?: string | null
  } = {}
  if (editable && title.trim() && title.trim() !== doc.title) changes.title = title.trim()
  if (editable && (docDate || null) !== (doc.doc_date ?? null)) changes.doc_date = docDate || null
  if (visibility !== doc.visibility) changes.visibility = visibility
  if (JSON.stringify(appliesTo) !== JSON.stringify(initialApplies)) changes.applies_to = appliesTo // 9E E1
  if (category !== doc.category) changes.category = category // D84
  if (department.trim() !== (doc.department ?? '')) changes.department = department.trim()
  if ((amends || null) !== (doc.amends_id ?? null)) changes.amends_id = amends || null
  const dirty = Object.keys(changes).length > 0
  const reprocesses = doc.status === 'draft' && ('title' in changes || 'doc_date' in changes)

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        update.mutate(changes)
      }}
    >
      <TextField label="Title" value={title} maxLength={300} disabled={!editable} onChange={(e) => setTitle(e.target.value)} />
      <TextField
        label="Document date"
        type="date"
        value={docDate}
        disabled={!editable}
        hint={editable ? 'The date printed on the document. Needed to publish.' : 'Upload a new version to change the title or date.'}
        onChange={(e) => setDocDate(e.target.value)}
      />
      <SelectField label="Who can see it" value={visibility} onChange={(e) => setVisibility(e.target.value as typeof visibility)}>
        <option value="everyone">Everyone (students and staff)</option>
        <option value="staff">Staff only</option>
      </SelectField>
      <AppliesToPicker value={appliesTo} onChange={setAppliesTo} />
      <SelectField label="Category" value={category} onChange={(e) => setCategory(e.target.value as Category)}>
        {CATEGORIES.map((c) => (
          <option key={c} value={c}>
            {CATEGORY_LABEL[c]}
          </option>
        ))}
      </SelectField>
      <TextField
        label="Department or office"
        value={department}
        maxLength={80}
        hint="Who issued it. Helps people find it."
        onChange={(e) => setDepartment(e.target.value)}
      />
      <SelectField label="Changes a part of" value={amends} onChange={(e) => setAmends(e.target.value)}>
        <option value="">Nothing: it stands on its own</option>
        {amends && !others.some((d) => d.id === amends) && (
          <option value={amends}>{doc.amends_title ?? 'Another document'}</option>
        )}
        {others.map((d) => (
          <option key={d.id} value={d.id}>
            {d.title}
          </option>
        ))}
      </SelectField>
      <p className="-mt-2 text-sm text-ink-500">
        Answers that use the older document will say it was changed. For a full replacement, upload a new version instead.
      </p>
      {reprocesses && <Alert kind="info">Saving a new title or date processes the draft again (about a minute).</Alert>}
      {update.isError && <Alert>{errorMessage(update.error)}</Alert>}
      {update.isSuccess && !dirty && <Alert kind="success">Saved.</Alert>}
      <Button type="submit" variant="secondary" className="self-start" disabled={!dirty} busy={update.isPending}>
        Save changes
      </Button>
    </form>
  )
}

function PersonalDataReview({ doc }: { doc: DocumentOut }) {
  const confirm = useDocAction(doc.id)
  const data = doc.personal_data as PersonalData | null
  if (!data) return null
  const counts = Object.entries(data.counts ?? {}).filter(([, n]) => n > 0)
  return (
    <Section title="Personal data check">
      <p className="mb-2 text-ink-700">
        This file seems to contain personal data. Check that it is fine to show it to {doc.visibility === 'staff' ? 'staff' : 'everyone'}.
      </p>
      <ul className="mb-2 list-disc pl-6 text-ink-700">
        {counts.map(([kind, n]) => (
          <li key={kind}>
            {KIND_LABEL[kind] ?? kind}: {n}
          </li>
        ))}
      </ul>
      {!!data.samples?.length && (
        <ul className="mb-3 flex flex-col gap-1 text-sm text-ink-600">
          {data.samples.map((s, i) => (
            <li key={i}>
              <span className="font-mono">{s.masked}</span> {s.page ? `(page ${s.page})` : ''}
            </li>
          ))}
        </ul>
      )}
      {doc.personal_data_confirmed_at ? (
        <Alert kind="success">Confirmed on {formatWhen(doc.personal_data_confirmed_at)}.</Alert>
      ) : doc.status === 'draft' ? (
        <>
          {confirm.isError && <Alert>{errorMessage(confirm.error)}</Alert>}
          <Button variant="secondary" busy={confirm.isPending} onClick={() => confirm.mutate('confirm-personal-data')}>
            I checked it: OK to publish
          </Button>
        </>
      ) : null}
    </Section>
  )
}

type Extraction = { counts?: Record<string, number>; pages?: { page: number; status: string; notes: string[] }[] }
const READ_STATUS: Record<string, string> = {
  ok: 'Read successfully',
  warnings: 'Read, with warnings',
  ocr_required: 'Needs OCR',
  incomplete: 'Partly read',
  unreadable: 'Could not be read',
}

export function ReadingCheck({ doc }: { doc: DocumentOut }) {
  const data = doc.extraction as Extraction | null | undefined
  if (!data?.counts) return null
  const pages = data.pages ?? []
  const missing = pages.some((p) => !['ok', 'warnings'].includes(p.status))
  return (
    <Section title="Reading check">
      <ul className="mb-3 list-disc pl-6 text-ink-700">
        {Object.entries(READ_STATUS)
          .filter(([status]) => data.counts?.[status])
          .map(([status, label]) => (
            <li key={status}>
              {label}: {data.counts?.[status]} {data.counts?.[status] === 1 ? 'page' : 'pages'}
            </li>
          ))}
      </ul>
      {missing && (
        <Alert>
          Some pages are missing from the searchable text, so answers cannot use them. Upload a clearer scan or the original
          file as a new version.
        </Alert>
      )}
      {pages.length > 0 && (
        <ul className="mt-3 flex flex-col gap-1 text-sm text-ink-600">
          {pages.map((p) => (
            <li key={p.page}>
              Page {p.page}: {p.notes.join(' ')}
            </li>
          ))}
        </ul>
      )}
    </Section>
  )
}

const CHUNK_PREVIEW_LIMIT = 200

function DraftPreview({ doc }: { doc: DocumentOut }) {
  const show = doc.status === 'draft' || doc.status === 'published'
  const chunks = useChunks(doc.id, show)
  if (!show) return null
  return (
    <Section title={doc.status === 'draft' ? 'Draft preview' : 'Text students can search'}>
      <p className="mb-3 text-sm text-ink-600">
        These are the pieces of text that answers are built from. Check that the important parts were read correctly.
      </p>
      {chunks.isPending && <SkeletonRows label="Loading text" />}
      {chunks.isError && <Alert>{errorMessage(chunks.error)}</Alert>}
      {chunks.data?.length === CHUNK_PREVIEW_LIMIT && (
        // 9D DO12: the preview stops at 200 pieces; the document itself has every piece
        <Alert kind="info">Showing the first {CHUNK_PREVIEW_LIMIT} pieces of text. The rest are searched too.</Alert>
      )}
      <ol className="flex flex-col gap-2">
        {chunks.data?.map((c) => (
          <li key={c.chunk_index}>
            <details className="rounded-lg border border-ink-200">
              <summary className="flex min-h-11 cursor-pointer list-none flex-wrap items-center gap-2 px-3 py-2 text-sm">
                <span className="font-medium text-ink-800">
                  {c.page ? `Page ${c.page}` : `Part ${c.chunk_index + 1}`}
                  {c.section ? `, ${c.section}` : ''}
                </span>
                {c.is_ocr && <Badge tone="amber">{OCR_NOTE}</Badge>}
                <span className="break-anywhere w-full truncate text-ink-600">{c.content.slice(0, 120)}</span>
              </summary>
              <p className="whitespace-pre-wrap border-t border-ink-200 p-3 text-sm text-ink-800">{c.content}</p>
            </details>
          </li>
        ))}
      </ol>
    </Section>
  )
}

function Versions({ doc }: { doc: DocumentOut }) {
  const versions = useVersions(doc.version_group_id)
  const others = (versions.data ?? []).filter((v) => v.id !== doc.id)
  if (!others.length) return null
  return (
    <Section title="Other versions">
      <ul className="flex flex-col gap-1">
        {[...others].sort((a, b) => b.version - a.version).map((v) => (
          <li key={v.id}>
            <Link to={`/documents/${v.id}/manage`} className="flex min-h-11 items-center gap-2 rounded-lg px-2 hover:bg-ink-100">
              <span className="font-medium">Version {v.version}</span>
              <Badge tone={STATUS_TONE[v.status]}>{STATUS_LABEL[v.status]}</Badge>
              <span className="text-sm text-ink-500">{formatDate(v.doc_date)}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Section>
  )
}

type Pending = 'publish' | 'unpublish' | 'delete' | null

export function DocumentDetailPage() {
  const { documentId = '' } = useParams()
  const navigate = useNavigate()
  const query = useDocument(documentId)
  const versions = useVersions(query.data?.version_group_id)
  const action = useDocAction(documentId)
  const remove = useDeleteDoc(documentId)
  const queryClient = useQueryClient()
  // 9G WE11: forget a deleted document's data only when this page has closed; removed while
  // it was still shown (the router keeps it during the navigation), it was fetched again at
  // once: a 404 and an error flash.
  const deleted = useRef(false)
  useEffect(
    () => () => {
      if (deleted.current) forgetDeletedDoc(queryClient, documentId)
    },
    [queryClient, documentId],
  )
  const [pending, setPending] = useState<Pending>(null)
  const [newVersion, setNewVersion] = useState(false)

  if (query.isPending) {
    return (
      <p className="flex items-center gap-2 p-4 text-ink-500">
        <Spinner /> Loading…
      </p>
    )
  }
  if (query.isError) {
    return (
      <div className="p-4">
        <Alert>{errorMessage(query.error)}</Alert>
        <Link to="/documents" className="mt-3 inline-flex min-h-11 items-center text-seal-800 underline">
          All documents
        </Link>
      </div>
    )
  }
  const doc = query.data
  const blockers = publishBlockers(doc)
  const live = (versions.data ?? []).find((v) => v.status === 'published' && v.id !== doc.id)
  const runAction = (name: 'publish' | 'unpublish') =>
    action.mutate(name, { onSettled: () => setPending(null) })

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-4 px-4 py-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Link to="/documents" className="inline-flex min-h-11 items-center text-seal-800 underline">
          <ArrowLeft aria-hidden="true" size={16} strokeWidth={1.75} className="mr-1" />
          All documents
        </Link>
        {doc.status === 'published' && (
          <Link to={`/documents/${doc.id}`} className="inline-flex min-h-11 items-center text-seal-800 underline">
            Read it as students see it
          </Link>
        )}
      </div>
      <div>
        <PageHeading>{doc.title}</PageHeading>
        <div className="-mt-2 flex flex-wrap items-center gap-2">
          <Badge tone={STATUS_TONE[doc.status]}>{STATUS_LABEL[doc.status]}</Badge>
          <Badge>Version {doc.version}</Badge>
          {doc.visibility === 'staff' && <Badge tone="amber">Staff only</Badge>}
          {appliesLabel(doc.applies_to as AppliesTo) !== 'Everyone' && (
            <Badge tone="blue">For {appliesLabel(doc.applies_to as AppliesTo)}</Badge>
          )}
        </div>
        <p className="break-anywhere mt-2 text-sm text-ink-600">
          {doc.original_filename}, {formatSize(doc.size_bytes)}
          {doc.page_count ? `, ${doc.page_count} pages` : ''}
          {doc.chunk_count != null ? `, ${doc.chunk_count} text pieces` : ''}, uploaded {formatDay(doc.created_at)}
          {doc.uploaded_by && ` by ${doc.uploaded_by}`}
          {doc.published_at && `, published ${formatDay(doc.published_at)}`}
          {doc.published_at && doc.published_by && ` by ${doc.published_by}`}
        </p>
      </div>

      {doc.synthetic_test && (
        // 9E E5: the owner's generated test circulars must never reach the public server
        <Alert kind="warning">
          This is a synthetic test document. It can be published here for testing, but the public
          server refuses it.
        </Alert>
      )}

      {doc.status === 'processing' && (
        <Alert kind="info">
          <span className="flex items-center gap-2">
            <Spinner /> Reading the file… This page updates by itself.
          </span>
        </Alert>
      )}
      {doc.status === 'failed' && (
        <Alert>
          <p>{doc.failure_reason ?? 'Processing failed.'}</p>
          <Button variant="secondary" className="mt-2" busy={action.isPending} onClick={() => action.mutate('reprocess')}>
            Reprocess
          </Button>
        </Alert>
      )}
      {doc.status === 'published' && doc.failure_reason && (
        // 9C2 DO11: a reprocess of the live version that changed nothing
        <Alert kind="info">{doc.failure_reason}</Alert>
      )}
      {action.isError && <Alert>{errorMessage(action.error)}</Alert>}

      <Section title="Actions">
        <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap">
          {doc.status === 'draft' && (
            <Button disabled={blockers.length > 0} onClick={() => setPending('publish')}>
              Publish
            </Button>
          )}
          {doc.status !== 'processing' && (
            <Button variant="secondary" onClick={() => setNewVersion(true)}>
              Upload new version
            </Button>
          )}
          {doc.status === 'published' && (
            <Button variant="secondary" onClick={() => setPending('unpublish')}>
              Unpublish
            </Button>
          )}
          <Button variant="danger" onClick={() => setPending('delete')}>
            Delete
          </Button>
        </div>
        {doc.status === 'draft' && blockers.length > 0 && (
          <ul className="mt-2 text-sm text-warn-900">
            {blockers.map((b) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        )}
      </Section>

      <ReadingCheck doc={doc} />
      <PersonalDataReview doc={doc} />

      <Section title="Details">
        <DetailsForm key={`${doc.id}-${doc.status}-${doc.doc_date}-${doc.title}`} doc={doc} />
      </Section>

      <DraftPreview doc={doc} />
      <Versions doc={doc} />

      {pending === 'publish' && (
        <ConfirmDialog
          title="Publish this document?"
          message={
            live ? (
              <p>
                Students will see version {doc.version}. Version {live.version} will be marked <strong>replaced</strong> and
                hidden from answers.
              </p>
            ) : (
              <p>{doc.visibility === 'staff' ? 'Staff' : 'Students and staff'} will get answers from it.</p>
            )
          }
          confirmLabel="Publish"
          busy={action.isPending}
          onConfirm={() => runAction('publish')}
          onCancel={() => setPending(null)}
        />
      )}
      {pending === 'unpublish' && (
        <ConfirmDialog
          title="Unpublish this document?"
          message={<p>It disappears from answers at once. This can't be undone: to bring it back, upload the file again.</p>}
          confirmLabel="Unpublish"
          danger
          busy={action.isPending}
          onConfirm={() => runAction('unpublish')}
          onCancel={() => setPending(null)}
        />
      )}
      {pending === 'delete' && (
        <ConfirmDialog
          title="Delete this document?"
          message={<p>The file and its text are deleted for good. Verified answers that use it will need a review.</p>}
          confirmLabel="Delete"
          danger
          busy={remove.isPending}
          onConfirm={() =>
            remove.mutate(undefined, {
              onSuccess: () => {
                deleted.current = true // 9G WE11: forgotten once this page has closed
                navigate('/documents', { replace: true })
              },
              onSettled: () => setPending(null),
            })
          }
          onCancel={() => setPending(null)}
        />
      )}
      {remove.isError && <Alert>{errorMessage(remove.error)}</Alert>}
      {newVersion && (
        <UploadDialog versionOf={{ id: doc.id, title: doc.title, version: Math.max(doc.version, ...(versions.data ?? []).map((v) => v.version)) }} onClose={() => setNewVersion(false)} />
      )}
    </div>
  )
}
