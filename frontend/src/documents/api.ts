// Staff document API calls (SPEC B1-B7) as TanStack Query hooks.
import { type QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type DocStatus, type DocumentOut, type Schemas, api, unwrap } from '../api/client'

export const DOCS_KEY = ['documents'] as const
const POLL_MS = 3000
export const MAX_UPLOAD_MB = 20

export const STATUS_LABEL: Record<DocStatus, string> = {
  processing: 'Processing',
  draft: 'Draft',
  failed: 'Failed',
  published: 'Published',
  replaced: 'Replaced',
  unpublished: 'Unpublished',
}

export const STATUS_TONE: Record<DocStatus, 'blue' | 'draft' | 'red' | 'green' | 'slate'> = {
  processing: 'blue',
  draft: 'draft',
  failed: 'red',
  published: 'green',
  replaced: 'slate',
  unpublished: 'slate',
}

// Re-check every 3 s while something is still being processed by the worker.
const pollWhileProcessing = (docs: DocumentOut[] | DocumentOut | undefined) => {
  const list = Array.isArray(docs) ? docs : docs ? [docs] : []
  return list.some((d) => d.status === 'processing') ? POLL_MS : false
}

export type Category = NonNullable<Schemas['DocumentPatch']['category']>
// The same names the API uses (services/documents/categories.py)
export const CATEGORY_LABEL: Record<Category, string> = {
  exams: 'Examinations',
  calendar: 'Academic calendar',
  holidays: 'Holidays',
  attendance: 'Attendance and leave',
  fees: 'Fees and scholarships',
  admissions: 'Admissions and registration',
  events: 'Events',
  hostel: 'Hostel and transport',
  placements: 'Placements and internships',
  policy: 'Rules and policies',
  other: 'Other',
}
export const CATEGORIES = Object.keys(CATEGORY_LABEL) as Category[]

export function useDocuments(status?: DocStatus, search: { q?: string; category?: Category } = {}) {
  const { q, category } = search
  return useQuery({
    queryKey: [...DOCS_KEY, 'list', status ?? 'all', q ?? '', category ?? ''],
    queryFn: () => unwrap(api.GET('/documents', { params: { query: { status, q, category, limit: 200 } } })),
    refetchInterval: (q) => pollWhileProcessing(q.state.data),
  })
}

export function useVersions(versionGroupId: string | undefined) {
  return useQuery({
    queryKey: [...DOCS_KEY, 'versions', versionGroupId],
    queryFn: () =>
      unwrap(api.GET('/documents', { params: { query: { version_group_id: versionGroupId, limit: 200 } } })),
    enabled: !!versionGroupId,
  })
}

export function useDocument(id: string) {
  return useQuery({
    queryKey: [...DOCS_KEY, 'one', id],
    queryFn: () => unwrap(api.GET('/documents/{document_id}', { params: { path: { document_id: id } } })),
    refetchInterval: (q) => pollWhileProcessing(q.state.data),
  })
}

export function useChunks(id: string, enabled: boolean) {
  return useQuery({
    queryKey: [...DOCS_KEY, 'chunks', id],
    queryFn: () =>
      unwrap(api.GET('/documents/{document_id}/chunks', { params: { path: { document_id: id }, query: { limit: 200 } } })),
    enabled,
  })
}

export type UploadInput = {
  file: File
  title?: string
  docDate?: string
  visibility?: 'everyone' | 'staff'
  versionOf?: string // upload as the next version of this document (SPEC B5)
  appliesTo?: { programmes: string[]; years: number[]; levels: string[] } // 9E E1
}

export function uploadProblem(file: File | null | undefined): string | null {
  if (!file) return 'Choose a PDF or Word (.docx) file.'
  if (!/\.(pdf|docx)$/i.test(file.name)) return 'Only PDF and Word (.docx) files can be uploaded.'
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) return `The file is bigger than ${MAX_UPLOAD_MB} MB.`
  return null
}

function uploadForm(input: UploadInput): FormData {
  const form = new FormData()
  form.append('file', input.file, input.file.name)
  if (input.title?.trim()) form.append('title', input.title.trim())
  if (input.docDate) form.append('doc_date', input.docDate)
  if (input.visibility) form.append('visibility', input.visibility)
  if (input.appliesTo) form.append('applies_to', JSON.stringify(input.appliesTo))
  return form
}

export function useUpload() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (input: UploadInput) => {
      const form = uploadForm(input)
      const serialize = { body: {} as never, bodySerializer: () => form }
      return input.versionOf
        ? unwrap(api.POST('/documents/{document_id}/versions', { params: { path: { document_id: input.versionOf } }, ...serialize }))
        : unwrap(api.POST('/documents', serialize))
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: DOCS_KEY }),
  })
}

type Action = 'publish' | 'unpublish' | 'confirm-personal-data' | 'reprocess'

export function useDocAction(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (action: Action) => {
      const params = { params: { path: { document_id: id } } }
      switch (action) {
        case 'publish':
          return unwrap(api.POST('/documents/{document_id}/publish', params))
        case 'unpublish':
          return unwrap(api.POST('/documents/{document_id}/unpublish', params))
        case 'confirm-personal-data':
          return unwrap(api.POST('/documents/{document_id}/confirm-personal-data', params))
        case 'reprocess':
          return unwrap(api.POST('/documents/{document_id}/reprocess', params))
      }
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: DOCS_KEY }),
  })
}

export function useUpdateDoc(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: {
      title?: string
      doc_date?: string | null
      visibility?: 'everyone' | 'staff'
      applies_to?: { programmes: string[]; years: number[]; levels: string[] }
      category?: Category
      department?: string
      amends_id?: string | null
    }) =>
      unwrap(api.PATCH('/documents/{document_id}', { params: { path: { document_id: id } }, body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: DOCS_KEY }),
  })
}

export function useDeleteDoc(id: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.DELETE('/documents/{document_id}', { params: { path: { document_id: id } } })),
    onSuccess: () => {
      // 9C2 WE11: don't wait for the list refetch before leaving the page. The deleted
      // document's own data is forgotten by forgetDeletedDoc AFTER the page has navigated away
      // (9G: removed while the page was still open, it was fetched again at once: a 404 and an
      // error flash).
      void queryClient.invalidateQueries({ queryKey: [...DOCS_KEY, 'list'] })
    },
  })
}

export function forgetDeletedDoc(queryClient: QueryClient, id: string) {
  queryClient.removeQueries({ queryKey: [...DOCS_KEY, 'one', id] })
  queryClient.removeQueries({ queryKey: [...DOCS_KEY, 'chunks', id] })
  void queryClient.invalidateQueries({ queryKey: [...DOCS_KEY, 'versions'] }) // stale only now
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`
}
