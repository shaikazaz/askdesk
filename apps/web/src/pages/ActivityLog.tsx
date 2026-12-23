// Admin: who did what (SPEC A9, D84). Rows are only ever added; nobody can edit them.
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { type Schemas, api, errorMessage, unwrap } from '../api/client'
import { Alert, Button, PageHeading, SelectField, SkeletonRows } from '../components/ui'
import { formatWhen } from '../trust/api'

export const ACTION_LABEL: Record<string, string> = {
  publish: 'Published a document',
  replace: 'Replaced a document with a new version',
  unpublish: 'Unpublished a document',
  delete: 'Deleted a document',
  reprocess_published: 'Read a published document again',
  reprocess_published_result: 'Finished reading a document again',
  amends_changed: 'Set which document it changes',
  approve: 'Approved a verified answer',
  propose: 'Proposed a verified answer',
  reject: 'Rejected a verified answer',
  edit: 'Edited a verified answer',
  archive: 'Archived a verified answer',
  knowledge_gap: 'Marked a knowledge gap',
  glossary_add: 'Added a glossary term',
  glossary_edit: 'Edited a glossary term',
  glossary_delete: 'Deleted a glossary term',
  role_change: 'Changed a role',
  feature_flag: 'Changed a feature setting',
  workspace_settings_changed: 'Changed the college settings',
  data_deletion: 'Deleted a person’s data',
  retention_run: 'Deleted old chats (automatic)',
  password_change: 'Changed their password',
  session_revoked: 'Logged out a device',
  sessions_revoked_others: 'Logged out all other devices',
  '2fa_enabled': 'Turned on 2FA',
  '2fa_disabled': 'Turned off 2FA',
  '2fa_reset': 'Reset 2FA',
  backup_codes_regenerated: 'Made new backup codes',
  backup_code_used: 'Logged in with a backup code',
  reauth: 'Confirmed their password',
}
const PAGE = 50

type Entry = Schemas['AuditOut']

// Only plain facts of the entry: a title, or "from -> to" of a role.
export function detailText(entry: Entry): string {
  const d = entry.details as Record<string, unknown>
  const text = (key: string) => (typeof d[key] === 'string' ? (d[key] as string) : '')
  if (text('from') && text('to')) return `${text('from')} to ${text('to')}`
  const version = typeof d.version === 'number' && d.version > 1 ? `, version ${d.version}` : ''
  return (text('title') || text('question') || text('term') || text('key')) + version
}

export function ActivityLogPage() {
  const [action, setAction] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const log = useQuery({
    queryKey: ['admin', 'audit', action, limit],
    queryFn: () => unwrap(api.GET('/admin/audit-logs', { params: { query: { action: action || undefined, limit } } })),
    placeholderData: keepPreviousData,
  })
  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-4">
      <PageHeading>Activity log</PageHeading>
      <p className="mb-4 text-ink-600">Important changes by staff, admins and the system. Nobody can edit this list.</p>
      <div className="mb-4 max-w-sm">
        <SelectField label="Show" value={action} onChange={(e) => { setAction(e.target.value); setLimit(PAGE) }}>
          <option value="">Everything</option>
          {Object.entries(ACTION_LABEL).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </SelectField>
      </div>
      {log.isPending && <SkeletonRows label="Loading the activity log" />}
      {log.isError && <Alert>{errorMessage(log.error)}</Alert>}
      {log.data?.length === 0 && (
        <p className="rounded-lg border border-dashed border-ink-300 p-6 text-center text-ink-600">Nothing recorded yet.</p>
      )}
      <ol className="divide-y divide-ink-200 rounded-lg border border-ink-200 bg-white empty:hidden">
        {log.data?.map((entry) => (
          <li key={entry.id} className="break-anywhere px-4 py-2">
            <p className="text-ink-900">
              {ACTION_LABEL[entry.action] ?? entry.action}
              {detailText(entry) && `: ${detailText(entry)}`}
            </p>
            <p className="text-sm text-ink-600">
              {formatWhen(entry.created_at)}, {entry.actor_email ?? (entry.actor_user_id ? 'a deleted account' : 'the system')}
            </p>
          </li>
        ))}
      </ol>
      {log.data?.length === limit && limit < 200 && (
        <Button variant="secondary" className="mt-3" busy={log.isFetching} onClick={() => setLimit((n) => Math.min(200, n + PAGE))}>
          Show more
        </Button>
      )}
    </div>
  )
}
