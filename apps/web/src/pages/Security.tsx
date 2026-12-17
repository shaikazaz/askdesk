// Account security pages (SPEC A10, A12, A15), phone first:
// - /setup-2fa: scan a QR code (drawn by our own server, never an online QR service), type
//   the first code, write down the 10 backup codes (shown once). Staff and admins are sent
//   here after login until 2FA is on.
// - /devices: every signed-in browser, "Log out" per device, "Log out all other devices".
// - /security: 2FA status, new backup codes, turn 2FA off (members only), change password.
// Codes, secrets and passwords are never logged or kept outside component state.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { api, errorMessage, unwrap, type Me } from '../api/client'
import { ME_KEY, announceSessionChange, isStaff, useMe } from '../auth/session'
import { Alert, Badge, Button, ConfirmDialog, PageHeading, SkeletonRows, Spinner, TextField } from '../components/ui'
import { ProfileEditor } from '../profile/Profile'

const TWO_FA_KEY = ['me', '2fa'] as const
const DEVICES_KEY = ['me', 'sessions'] as const

function when(iso: string): string {
  return new Date(iso).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })
}

// "ABCD EFGH ..." is easier to type into a phone app than 32 letters in a row.
function grouped(secret: string): string {
  return secret.replace(/(.{4})/g, '$1 ').trim()
}

export function BackupCodes({ codes, onDone, doneLabel }: { codes: string[]; onDone: () => void; doneLabel: string }) {
  const [saved, setSaved] = useState(false)
  return (
    <section aria-labelledby="backup-title" className="flex flex-col gap-3">
      <h2 id="backup-title" className="text-xl font-semibold text-ink-900">
        Your backup codes
      </h2>
      <Alert kind="warning">
        Write these 10 codes on paper and keep them safe. Each code works once, if you lose your phone. They
        will not be shown again. Don’t save them in chat or email.
      </Alert>
      <ol className="grid grid-cols-2 gap-2 rounded-lg border border-ink-200 bg-ink-50 p-3 font-mono text-base sm:grid-cols-5" aria-label="Backup codes">
        {codes.map((code) => (
          <li key={code} className="select-all">
            {code}
          </li>
        ))}
      </ol>
      <label className="flex min-h-11 items-center gap-3 text-ink-800">
        <input type="checkbox" className="size-5" checked={saved} onChange={(e) => setSaved(e.target.checked)} />
        I have written down my backup codes
      </label>
      <Button disabled={!saved} onClick={onDone}>
        {doneLabel}
      </Button>
    </section>
  )
}

export function SetupTwoFactorPage() {
  const { data: me } = useMe()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [code, setCode] = useState('')
  const [backupCodes, setBackupCodes] = useState<string[] | null>(null)
  const setup = useMutation({ mutationFn: () => unwrap(api.POST('/me/2fa/setup')) })
  const enable = useMutation({
    mutationFn: () => unwrap(api.POST('/me/2fa/enable', { body: { code: code.trim() } })),
    onSuccess: (data) => {
      setBackupCodes(data.backup_codes)
      // 9C2 WE9: 2FA is on now. Update the cached user at once, so leaving this screen by the
      // menu (without "Continue") doesn't send staff back to the setup page.
      queryClient.setQueryData<Me | null>(ME_KEY, (old) =>
        old ? { ...old, two_factor_enabled: true, two_factor_setup_required: false } : old,
      )
    },
  })
  const finish = async () => {
    await queryClient.invalidateQueries({ queryKey: ME_KEY })
    queryClient.removeQueries({ queryKey: TWO_FA_KEY })
    navigate(isStaff(me) ? '/documents' : '/security', { replace: true })
  }
  const submit = (event: FormEvent) => {
    event.preventDefault()
    enable.mutate()
  }

  if (backupCodes) {
    return (
      <div className="mx-auto w-full max-w-2xl px-4 py-4">
        <PageHeading>Two-factor authentication is on</PageHeading>
        <BackupCodes codes={backupCodes} onDone={finish} doneLabel="Continue" />
      </div>
    )
  }
  if (me?.two_factor_enabled) {
    return (
      <div className="mx-auto w-full max-w-2xl px-4 py-4">
        <PageHeading>Set up two-factor authentication</PageHeading>
        <Alert kind="success">Two-factor authentication is already on for your account.</Alert>
        <Link className="mt-3 inline-flex min-h-11 items-center text-seal-800 underline" to="/security">
          Go to Security
        </Link>
      </div>
    )
  }
  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-4">
      <PageHeading>Set up two-factor authentication</PageHeading>
      {me?.two_factor_setup_required && (
        <Alert kind="info">Staff and admins must use two-factor authentication. Set it up to continue.</Alert>
      )}
      <ol className="my-4 flex list-decimal flex-col gap-2 pl-5 text-ink-700">
        <li>Install a free authenticator app on your phone (Google Authenticator or Microsoft Authenticator).</li>
        <li>Scan the QR code with the app (or type the key by hand).</li>
        <li>Type the 6-digit code the app shows.</li>
      </ol>
      {!setup.data && (
        <Button busy={setup.isPending} onClick={() => setup.mutate()}>
          Show the QR code
        </Button>
      )}
      {setup.isError && <Alert>{errorMessage(setup.error)}</Alert>}
      {setup.data && (
        <form className="flex flex-col gap-4" onSubmit={submit}>
          <img
            src={setup.data.qr_svg}
            alt="QR code to scan with your authenticator app"
            width={220}
            height={220}
            className="self-center rounded-lg border border-ink-200 bg-white sm:self-start"
          />
          <div>
            <p className="text-sm text-ink-600">Can’t scan it? Type this key into the app:</p>
            <p className="mt-1 break-all rounded-lg bg-ink-100 p-3 font-mono text-base" data-testid="totp-secret">
              {grouped(setup.data.secret)}
            </p>
          </div>
          <TextField
            label="6-digit code"
            autoComplete="one-time-code"
            inputMode="numeric"
            pattern="[0-9 ]*"
            maxLength={7}
            required
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
          {enable.isError && <Alert>{errorMessage(enable.error)}</Alert>}
          <Button type="submit" busy={enable.isPending}>
            Turn on two-factor authentication
          </Button>
        </form>
      )}
    </div>
  )
}

export function DevicesPage() {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const devices = useQuery({ queryKey: DEVICES_KEY, queryFn: () => unwrap(api.GET('/me/sessions')) })
  const [confirmOthers, setConfirmOthers] = useState(false)
  const [message, setMessage] = useState('')
  const logOutOne = useMutation({
    mutationFn: (id: string) => unwrap(api.DELETE('/me/sessions/{session_id}', { params: { path: { session_id: id } } })),
    onSuccess: (_data, id) => {
      const wasThis = devices.data?.find((d) => d.id === id)?.current
      if (wasThis) {
        queryClient.clear()
        queryClient.setQueryData(ME_KEY, null)
        announceSessionChange()
        navigate('/', { replace: true })
        return
      }
      setMessage('That device was logged out.')
      void queryClient.invalidateQueries({ queryKey: DEVICES_KEY })
    },
  })
  const logOutOthers = useMutation({
    mutationFn: () => unwrap(api.POST('/me/sessions/revoke-others')),
    onSuccess: (data) => {
      setMessage(data.logged_out === 1 ? '1 other device was logged out.' : `${data.logged_out} other devices were logged out.`)
      void queryClient.invalidateQueries({ queryKey: DEVICES_KEY })
    },
    onSettled: () => setConfirmOthers(false),
  })
  const others = devices.data?.filter((d) => !d.current).length ?? 0

  return (
    <div className="mx-auto w-full max-w-2xl px-4 py-4">
      <PageHeading>Devices</PageHeading>
      <p className="mb-4 text-ink-600">
        Where your account is signed in. You can be signed in on at most 3 devices; signing in on a 4th logs out
        the oldest. Don't recognise one? Log it out and change your password.
      </p>
      {devices.isPending && <SkeletonRows label="Loading devices" />}
      {devices.isError && <Alert>{errorMessage(devices.error)}</Alert>}
      {message && <Alert kind="success">{message}</Alert>}
      {(logOutOne.isError || logOutOthers.isError) && <Alert>{errorMessage(logOutOne.error ?? logOutOthers.error)}</Alert>}
      <ul className="mt-3 flex flex-col gap-2" aria-label="Signed-in devices">
        {devices.data?.map((device) => (
          <li key={device.id} className="flex flex-col gap-2 rounded-lg border border-ink-200 bg-white p-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="min-w-0">
              <p className="flex flex-wrap items-center gap-2 font-medium text-ink-900">
                {device.browser} on {device.os}
                {device.current && <Badge tone="green">This device</Badge>}
              </p>
              <p className="text-sm text-ink-500">Signed in {when(device.first_seen)}</p>
              <p className="text-sm text-ink-500">Last active {when(device.last_active)}</p>
            </div>
            <Button
              variant="secondary"
              aria-label={`Log out ${device.browser} on ${device.os}${device.current ? ' (this device)' : ''}`}
              busy={logOutOne.isPending && logOutOne.variables === device.id}
              onClick={() => logOutOne.mutate(device.id)}
            >
              Log out
            </Button>
          </li>
        ))}
      </ul>
      {others > 0 && (
        <Button variant="danger" className="mt-4 w-full sm:w-auto" onClick={() => setConfirmOthers(true)}>
          Log out all other devices
        </Button>
      )}
      {confirmOthers && (
        <ConfirmDialog
          title="Log out all other devices?"
          message={<p>Every device except this one will need to log in again.</p>}
          confirmLabel="Log out others"
          danger
          busy={logOutOthers.isPending}
          onConfirm={() => logOutOthers.mutate()}
          onCancel={() => setConfirmOthers(false)}
        />
      )}
    </div>
  )
}

function ChangePassword() {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [again, setAgain] = useState('')
  const [problem, setProblem] = useState('')
  const change = useMutation({
    mutationFn: () => unwrap(api.POST('/me/password', { body: { current_password: current, new_password: next } })),
    onSuccess: () => {
      setCurrent('')
      setNext('')
      setAgain('')
    },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (next !== again) {
      setProblem('The two new passwords are different.')
      return
    }
    setProblem('')
    change.mutate()
  }
  return (
    <section aria-labelledby="password-title" className="rounded-lg border border-ink-200 bg-white p-4">
      <h2 id="password-title" className="mb-3 text-xl font-semibold text-ink-900">
        Change password
      </h2>
      <form className="flex flex-col gap-3" onSubmit={submit}>
        <TextField label="Current password" type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} />
        <TextField
          label="New password"
          type="password"
          autoComplete="new-password"
          required
          minLength={10}
          hint="At least 10 characters. Not a common password, and not your email name."
          value={next}
          onChange={(e) => setNext(e.target.value)}
        />
        <TextField label="New password again" type="password" autoComplete="new-password" required value={again} onChange={(e) => setAgain(e.target.value)} />
        {problem && <Alert>{problem}</Alert>}
        {change.isError && <Alert>{errorMessage(change.error)}</Alert>}
        {change.isSuccess && <Alert kind="success">Password changed. Your other devices were logged out.</Alert>}
        <Button type="submit" busy={change.isPending}>
          Change password
        </Button>
      </form>
    </section>
  )
}

function TwoFactorSection() {
  const queryClient = useQueryClient()
  const status = useQuery({ queryKey: TWO_FA_KEY, queryFn: () => unwrap(api.GET('/me/2fa')) })
  const [codes, setCodes] = useState<string[] | null>(null)
  const [confirmOff, setConfirmOff] = useState(false)
  const regenerate = useMutation({
    mutationFn: () => unwrap(api.POST('/me/2fa/backup-codes')),
    onSuccess: (data) => setCodes(data.backup_codes),
  })
  const turnOff = useMutation({
    mutationFn: () => unwrap(api.POST('/me/2fa/disable')),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: TWO_FA_KEY })
      void queryClient.invalidateQueries({ queryKey: ME_KEY })
    },
    onSettled: () => setConfirmOff(false),
  })
  const done = () => {
    setCodes(null)
    void queryClient.invalidateQueries({ queryKey: TWO_FA_KEY })
  }

  return (
    <section aria-labelledby="twofa-title" className="rounded-lg border border-ink-200 bg-white p-4">
      <h2 id="twofa-title" className="mb-3 text-xl font-semibold text-ink-900">
        Two-factor authentication
      </h2>
      {status.isPending && <Spinner label="Loading" />}
      {status.isError && <Alert>{errorMessage(status.error)}</Alert>}
      {(regenerate.isError || turnOff.isError) && <Alert>{errorMessage(regenerate.error ?? turnOff.error)}</Alert>}
      {codes ? (
        <BackupCodes codes={codes} onDone={done} doneLabel="Done" />
      ) : (
        status.data && (
          <div className="flex flex-col gap-3">
            <p className="flex flex-wrap items-center gap-2 text-ink-700">
              Status: {status.data.enabled ? <Badge tone="green">On</Badge> : <Badge tone="amber">Off</Badge>}
              {status.data.required && <span className="text-sm text-ink-500">(required for staff and admins)</span>}
            </p>
            {status.data.enabled ? (
              <>
                <p className="text-ink-700">Backup codes left: {status.data.backup_codes_left} of 10.</p>
                <div className="flex flex-col gap-2 sm:flex-row">
                  <Button variant="secondary" busy={regenerate.isPending} onClick={() => regenerate.mutate()}>
                    Get new backup codes
                  </Button>
                  {!status.data.required && (
                    <Button variant="danger" onClick={() => setConfirmOff(true)}>
                      Turn off
                    </Button>
                  )}
                </div>
              </>
            ) : (
              <>
                <p className="text-ink-700">
                  Add a code from your phone to every login, so a stolen password is not enough.
                </p>
                <Link className="inline-flex min-h-11 items-center self-start rounded-lg bg-seal-800 px-4 font-medium text-white" to="/setup-2fa">
                  Set up two-factor authentication
                </Link>
              </>
            )}
          </div>
        )
      )}
      {confirmOff && (
        <ConfirmDialog
          title="Turn off two-factor authentication?"
          message={<p>Your password alone will be enough to log in. Your backup codes stop working.</p>}
          confirmLabel="Turn off"
          danger
          busy={turnOff.isPending}
          onConfirm={() => turnOff.mutate()}
          onCancel={() => setConfirmOff(false)}
        />
      )}
    </section>
  )
}

export const DELETE_WORD = 'DELETE'
export const DATA_DELETED = 'Your data was deleted. You were logged out everywhere.'

// SPEC I4: delete my data. Typed confirmation, then the server asks "Confirm it's you"
// (re-auth dialog, SPEC A14) if the password wasn't entered in the last 5 minutes.
function DeleteMyData() {
  const { data: me } = useMe()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [typed, setTyped] = useState('')
  const remove = useMutation({
    mutationFn: () => unwrap(api.DELETE('/me')),
    onSuccess: () => {
      const slug = me?.workspace.slug ?? ''
      navigate(slug ? `/w/${slug}/login` : '/', { replace: true, state: { notice: DATA_DELETED } })
      queryClient.clear()
      queryClient.setQueryData(ME_KEY, null)
      announceSessionChange()
    },
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (typed.trim() === DELETE_WORD) remove.mutate()
  }
  return (
    <section aria-labelledby="delete-title" className="rounded-lg border border-danger-200 bg-white p-4">
      <h2 id="delete-title" className="mb-2 text-xl font-semibold text-danger-800">
        Delete my data
      </h2>
      <p className="text-ink-700">
        This deletes your account and everything you asked: questions and answers, feedback, questions to
        coordinators, signed-in devices and two-factor settings. It can&apos;t be undone. Documents and answers you wrote
        as staff stay, shown as written by &ldquo;Deleted user&rdquo;. You get one last email to confirm.
      </p>
      <form className="mt-3 flex flex-col gap-3" onSubmit={submit}>
        <TextField
          label={`Type ${DELETE_WORD} to confirm`}
          autoComplete="off"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
        />
        {remove.isError && <Alert>{errorMessage(remove.error)}</Alert>}
        <Button type="submit" variant="danger" busy={remove.isPending} disabled={typed.trim() !== DELETE_WORD}>
          Delete my data
        </Button>
      </form>
      <Link className="mt-2 inline-flex min-h-11 items-center text-sm text-seal-800 underline" to="/privacy">
        How AskDesk uses your data
      </Link>
    </section>
  )
}

// 9E E1: the branch, year and level, editable here as well as in the chat
function BranchSection() {
  const { data: me } = useMe()
  if (!me || !me.workspace.profile_options?.programmes.length) return null
  return (
    <section aria-labelledby="branch-title" className="rounded-lg border border-ink-200 bg-white p-4">
      <h2 id="branch-title" className="mb-1 text-xl font-semibold text-ink-900">
        Your branch
      </h2>
      <p className="mb-3 text-sm text-ink-600">Some circulars are only for one branch or year; AskDesk puts yours first.</p>
      <ProfileEditor key={me.id} me={me} />
    </section>
  )
}

export function SecurityPage() {
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-col gap-4 px-4 py-4">
      <PageHeading>Security</PageHeading>
      <BranchSection />
      <TwoFactorSection />
      <ChangePassword />
      <Link className="inline-flex min-h-11 items-center self-start text-seal-800 underline" to="/devices">
        See where you are signed in (Devices)
      </Link>
      <DeleteMyData />
    </div>
  )
}
