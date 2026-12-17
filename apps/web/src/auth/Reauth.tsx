// Re-auth dialog (SPEC A14). Dangerous actions (role change, delete a document, 2FA reset,
// new backup codes, turning 2FA off) need the password entered in the last 5 minutes. When
// the API answers 403 "reauth_required", http.ts asks this provider; it shows the dialog,
// sends POST /me/reauth, and the original request is retried. The password and code live
// only in this component's state and are never logged.
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useEffect, useState } from 'react'
import { api, errorMessage, unwrap } from '../api/client'
import { setReauthHandler } from '../api/http'
import { Alert, Button, Dialog, TextField } from '../components/ui'
import { ME_KEY, fetchMe, useMe } from './session'

export function ReauthProvider() {
  const { data: me } = useMe()
  const queryClient = useQueryClient()
  const [resolve, setResolve] = useState<((ok: boolean) => void) | null>(null)

  useEffect(() => {
    setReauthHandler(async () => {
      // 9C2 AC8: whether a code is needed comes from a FRESH /me (2FA may have been turned
      // on or off in another tab less than the 60 s cache ago).
      await queryClient.fetchQuery({ queryKey: ME_KEY, queryFn: fetchMe, staleTime: 0 }).catch(() => null)
      return new Promise<boolean>((done) => setResolve(() => done))
    })
    return () => setReauthHandler(null)
  }, [queryClient])

  if (!resolve) return null
  const finish = (ok: boolean) => {
    resolve(ok)
    setResolve(null)
  }
  return <ReauthDialog needsCode={!!me?.two_factor_enabled} onDone={finish} />
}

function ReauthDialog({ needsCode, onDone }: { needsCode: boolean; onDone: (ok: boolean) => void }) {
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const confirm = useMutation({
    mutationFn: () =>
      unwrap(api.POST('/me/reauth', { body: needsCode ? { password, code: code.trim() } : { password } })),
    onSuccess: () => onDone(true),
  })
  const submit = (event: FormEvent) => {
    event.preventDefault()
    confirm.mutate()
  }
  return (
    <Dialog title="Confirm it's you" onClose={() => onDone(false)} onTop>
      <form className="flex flex-col gap-3" onSubmit={submit}>
        <p className="text-slate-700">This is a sensitive action. Enter your password again to continue.</p>
        <TextField
          label="Your password"
          type="password"
          autoComplete="current-password"
          required
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        {needsCode && (
          <TextField
            label="Authentication code"
            autoComplete="one-time-code"
            inputMode="text"
            required
            maxLength={20}
            hint="The 6-digit code from your authenticator app, or a backup code."
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
        )}
        {confirm.isError && <Alert>{errorMessage(confirm.error)}</Alert>}
        <div className="mt-2 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
          <Button variant="secondary" onClick={() => onDone(false)}>
            Cancel
          </Button>
          <Button type="submit" busy={confirm.isPending}>
            Confirm
          </Button>
        </div>
      </form>
    </Dialog>
  )
}
