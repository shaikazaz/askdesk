// Admin: accounts and roles (SPEC A7, K1). Each change is confirmed first; the server keeps
// the last admin (409) and writes an audit log line.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { type Role, type UserOut, api, errorMessage, unwrap } from '../api/client'
import { useMe } from '../auth/session'
import { Alert, Badge, ConfirmDialog, PageHeading, Spinner } from '../components/ui'

const USERS_KEY = ['admin', 'users'] as const
export const ROLE_LABEL: Record<Role, string> = { member: 'Member', staff: 'Staff', admin: 'Admin' }
const ROLE_HELP: Record<Role, string> = {
  member: 'can ask questions.',
  staff: 'can also upload, publish and manage documents.',
  admin: 'can also change roles.',
}

type Change = { user: UserOut; role: Role }

export function AdminUsersPage() {
  const { data: me } = useMe()
  const queryClient = useQueryClient()
  const users = useQuery({
    queryKey: USERS_KEY,
    queryFn: () => unwrap(api.GET('/admin/users', { params: { query: { limit: 500 } } })),
  })
  const [change, setChange] = useState<Change | null>(null)
  const setRole = useMutation({
    mutationFn: ({ user, role }: Change) =>
      unwrap(api.PATCH('/admin/users/{user_id}', { params: { path: { user_id: user.id } }, body: { role } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: USERS_KEY }),
    onSettled: () => setChange(null),
  })

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-4">
      <PageHeading>Users</PageHeading>
      <p className="mb-4 text-slate-600">
        People sign up with their college email. Give staff the Staff role so they can manage documents.
      </p>
      {users.isPending && <Spinner label="Loading users" />}
      {users.isError && <Alert>{errorMessage(users.error)}</Alert>}
      {setRole.isError && <Alert>{errorMessage(setRole.error)}</Alert>}

      <ul className="flex flex-col gap-2">
        {users.data?.map((user) => (
          <li key={user.id} className="flex flex-col gap-2 rounded-xl border border-slate-200 bg-white p-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <p className="truncate font-medium text-slate-900">
                {user.email} {user.id === me?.id && <span className="text-sm text-slate-500">(you)</span>}
              </p>
              <p className="flex flex-wrap items-center gap-2 text-sm text-slate-500">
                {!user.is_active && <Badge tone="amber">Email not confirmed</Badge>}
                {user.last_login_at ? `Last login ${new Date(user.last_login_at).toLocaleDateString()}` : 'Never logged in'}
              </p>
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <span className="sr-only">Role of {user.email}</span>
              <select
                value={user.role}
                onChange={(e) => setChange({ user, role: e.target.value as Role })}
                className="min-h-11 rounded-lg border border-slate-300 bg-white px-3 text-base"
              >
                {(Object.keys(ROLE_LABEL) as Role[]).map((role) => (
                  <option key={role} value={role}>
                    {ROLE_LABEL[role]}
                  </option>
                ))}
              </select>
            </label>
          </li>
        ))}
      </ul>

      {change && (
        <ConfirmDialog
          title={`Make ${change.user.email} ${ROLE_LABEL[change.role].toLowerCase()}?`}
          message={
            <p>
              {ROLE_LABEL[change.role]}s {ROLE_HELP[change.role]}
              {change.user.id === me?.id && change.role !== 'admin' && ' You will lose admin access yourself.'}
            </p>
          }
          confirmLabel="Change role"
          danger={change.user.id === me?.id}
          busy={setRole.isPending}
          onConfirm={() => setRole.mutate(change)}
          onCancel={() => setChange(null)}
        />
      )}
    </div>
  )
}
