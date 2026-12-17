// Admin: accounts and roles (SPEC A7, K1). Each change is confirmed first; the server keeps
// the last admin (409) and writes an audit log line.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { type Role, type UserOut, api, errorMessage, unwrap } from '../api/client'
import { ME_KEY, useMe } from '../auth/session'
import { Alert, Badge, Button, ConfirmDialog, PageHeading, SkeletonRows } from '../components/ui'
import { formatDay } from '../trust/api'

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
  const [resetFor, setResetFor] = useState<UserOut | null>(null)
  const [deleteFor, setDeleteFor] = useState<UserOut | null>(null)
  // SPEC I4: delete a user's data (re-auth dialog opens by itself; the last admin is refused).
  const deleteData = useMutation({
    mutationFn: (user: UserOut) =>
      unwrap(api.DELETE('/admin/users/{user_id}/data', { params: { path: { user_id: user.id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: USERS_KEY }),
    onSettled: () => setDeleteFor(null),
  })
  // SPEC A10: a lost phone. Needs re-auth (the dialog opens by itself); ends their sessions.
  const resetTwoFactor = useMutation({
    mutationFn: (user: UserOut) =>
      unwrap(api.DELETE('/admin/users/{user_id}/2fa', { params: { path: { user_id: user.id } } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: USERS_KEY }),
    onSettled: () => setResetFor(null),
  })
  const setRole = useMutation({
    mutationFn: ({ user, role }: Change) =>
      unwrap(api.PATCH('/admin/users/{user_id}', { params: { path: { user_id: user.id } }, body: { role } })),
    onSuccess: (_data, { user }) => {
      void queryClient.invalidateQueries({ queryKey: USERS_KEY })
      // 9C2 WE8: changing your own role takes effect in the menu at once (not after 60 s)
      if (user.id === me?.id) void queryClient.invalidateQueries({ queryKey: ME_KEY, exact: true })
    },
    onSettled: () => setChange(null),
  })

  return (
    <div className="mx-auto w-full max-w-3xl px-4 py-4">
      <PageHeading>Users</PageHeading>
      <p className="mb-4 text-ink-600">
        People sign up with their college email. Give staff the Staff role so they can manage documents.
      </p>
      {users.isPending && <SkeletonRows label="Loading users" />}
      {users.isError && <Alert>{errorMessage(users.error)}</Alert>}
      {setRole.isError && <Alert>{errorMessage(setRole.error)}</Alert>}
      {resetTwoFactor.isError && <Alert>{errorMessage(resetTwoFactor.error)}</Alert>}
      {resetTwoFactor.isSuccess && <Alert kind="success">2FA was reset. They set it up again at their next login.</Alert>}
      {deleteData.isError && <Alert>{errorMessage(deleteData.error)}</Alert>}
      {deleteData.isSuccess && <Alert kind="success">Their data was deleted and they got a confirmation email.</Alert>}

      <ul className="flex flex-col gap-2">
        {users.data?.map((user) => (
          <li key={user.id} className="flex flex-col gap-2 rounded-lg border border-ink-200 bg-white p-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <p className="break-anywhere font-medium text-ink-900">
                {user.email} {user.id === me?.id && <span className="text-sm text-ink-500">(you)</span>}
              </p>
              <p className="flex flex-wrap items-center gap-2 text-sm text-ink-500">
                {!user.is_active && <Badge tone="amber">Email not confirmed</Badge>}
                {user.two_factor_enabled ? <Badge tone="green">2FA on</Badge> : user.role !== 'member' && <Badge tone="red">No 2FA</Badge>}
                {user.last_login_at ? `Last login ${formatDay(user.last_login_at)}` : 'Never logged in'}
              </p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
            {user.two_factor_enabled && user.id !== me?.id && (
              <Button variant="secondary" onClick={() => setResetFor(user)} aria-label={`Reset 2FA of ${user.email}`}>
                Reset 2FA
              </Button>
            )}
            {user.id !== me?.id && (
              <Button variant="secondary" onClick={() => setDeleteFor(user)} aria-label={`Delete user data of ${user.email}`}>
                Delete user data
              </Button>
            )}
            <label className="flex items-center gap-2 text-sm text-ink-700">
              <span className="sr-only">Role of {user.email}</span>
              <select
                value={user.role}
                onChange={(e) => setChange({ user, role: e.target.value as Role })}
                className="min-h-11 rounded-lg border border-ink-500 bg-white px-3 text-base focus:outline-2 focus:outline-seal-700"
              >
                {(Object.keys(ROLE_LABEL) as Role[]).map((role) => (
                  <option key={role} value={role}>
                    {ROLE_LABEL[role]}
                  </option>
                ))}
              </select>
            </label>
            </div>
          </li>
        ))}
      </ul>

      {resetFor && (
        <ConfirmDialog
          title={`Reset 2FA of ${resetFor.email}?`}
          message={
            <p>
              Do this only if they lost their phone and their backup codes. Their 2FA and backup codes are deleted and
              they are logged out everywhere. Staff and admins must set up 2FA again at their next login.
            </p>
          }
          confirmLabel="Reset 2FA"
          danger
          busy={resetTwoFactor.isPending}
          onConfirm={() => resetTwoFactor.mutate(resetFor)}
          onCancel={() => setResetFor(null)}
        />
      )}
      {deleteFor && (
        <ConfirmDialog
          title={`Delete the data of ${deleteFor.email}?`}
          message={
            <p>
              Their account, questions and answers, feedback, questions to coordinators, devices and 2FA are deleted at
              once, and they are logged out everywhere. Documents and answers they wrote as staff stay, shown as
              &ldquo;Deleted user&rdquo;. This can&apos;t be undone.
            </p>
          }
          confirmLabel="Delete user data"
          danger
          busy={deleteData.isPending}
          onConfirm={() => deleteData.mutate(deleteFor)}
          onCancel={() => setDeleteFor(null)}
        />
      )}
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
