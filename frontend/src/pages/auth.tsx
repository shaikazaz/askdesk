// Log in, sign up and password pages (SPEC A2, A3, A5, A8, K1). "/" is the login page.
// The email links are /verify-email#token=... and /reset-password#token=...: the token is
// in the fragment, which browsers never send to a server or put in a Referer header. The
// page reads it once, removes it from the address bar, and never logs it.
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { type ReactNode, useRef, useState, useEffect } from 'react'
import { Link, Navigate, useLocation, useNavigate, useParams } from 'react-router'
import { ApiError, type Me, api, errorMessage, unwrap } from '../api/client'
import {
  ME_KEY,
  announceSessionChange,
  homeWorkspace,
  rememberWorkspace,
  takeAfterLogin,
  takeFragmentToken,
  useMe,
  useStartDemo,
} from '../auth/session'
import { Alert, Button, Spinner, TextField } from '../components/ui'

const PASSWORD_MIN = 10
// SPEC A15: the server checks the rest and says exactly why a password is refused.
const PASSWORD_HINT = `At least ${PASSWORD_MIN} characters. Not a common password, and not your email name.`

function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center gap-6 px-5 py-10">
      <Link to="/" className="inline-flex min-h-11 items-center self-start font-serif text-xl font-semibold text-ink-900">
        AskDesk
      </Link>
      <div className="rounded-lg border border-ink-300 bg-white p-5 sm:p-6">
        <h1 className="break-anywhere mb-4 text-xl text-ink-900">{title}</h1>
        {children}
      </div>
      <Link to="/privacy" className="inline-flex min-h-11 items-center self-center text-sm text-ink-600 underline">
        Privacy
      </Link>
    </main>
  )
}

// The public demo: made-up documents, no account. It is not promoted on the login page; share
// the link /demo with someone who has no college email. On the public demo server, which has no
// accounts at all, it is the home page (HomePage below).
export function DemoPage() {
  const demo = useStartDemo()
  const navigate = useNavigate()
  return (
    <AuthCard title="Try AskDesk without an account">
      <div className="flex flex-col gap-3">
        <p className="text-ink-700">The demo uses a made-up college and its sample documents. It ends by itself after a while.</p>
        {demo.isError && <Alert>{errorMessage(demo.error)}</Alert>}
        <Button
          className="w-full"
          busy={demo.isPending}
          onClick={() => demo.mutate(undefined, { onSuccess: () => navigate('/chat') })}
        >
          Start the demo
        </Button>
      </div>
    </AuthCard>
  )
}

// VITE_PUBLIC_DEMO=true (only the public demo server): "/" offers the demo, not a login that
// nobody there can use.
export function HomePage() {
  const { data: me, isPending } = useMe()
  if (import.meta.env.VITE_PUBLIC_DEMO !== 'true') return <LoginPage />
  if (isPending) {
    return (
      <div className="flex min-h-dvh items-center justify-center">
        <Spinner label="Loading" />
      </div>
    )
  }
  return me ? <Navigate to="/chat" replace /> : <DemoPage />
}

export function LoginPage() {
  const { slug: linked } = useParams() // from /w/<code>/login; "/" has none
  const slug = linked ?? homeWorkspace()
  const { data: me, isPending } = useMe()
  const leaving = useRef(false) // logged in just now: finish() chooses the next page
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [step, setStep] = useState<'password' | 'code'>('password')
  const workspace = usePublicWorkspace(slug) // 9D ST11: the college's name, not its code
  // A message passed by the page that sent us here (e.g. "Your data was deleted", SPEC I4).
  const location = useLocation()
  const [notice, setNotice] = useState(() => (location.state as { notice?: string } | null)?.notice ?? '')
  const finish = (me: Me) => {
    leaving.current = true
    rememberWorkspace(slug)
    queryClient.clear()
    queryClient.setQueryData(ME_KEY, me)
    announceSessionChange() // 9C2 WE6
    // Staff and admins without 2FA must set it up first (SPEC A10). Otherwise back to the page
    // a link opened before login (9C2 WE7), else the chat.
    const back = takeAfterLogin()
    navigate(me.two_factor_setup_required ? '/setup-2fa' : (back ?? '/chat'), { replace: true })
  }
  const login = useMutation({
    mutationFn: () => unwrap(api.POST('/w/{slug}/auth/login', { params: { path: { slug } }, body: { email, password } })),
    onSuccess: (data) => {
      if ('two_factor_required' in data) {
        setNotice('')
        setStep('code') // the password was right; the 2FA code comes next (5 minutes)
        return
      }
      finish(data)
    },
  })
  const verify = useMutation({
    mutationFn: () => unwrap(api.POST('/auth/2fa/verify', { body: { code: code.trim() } })),
    onSuccess: finish,
    onError: (error) => {
      if (error instanceof ApiError && error.code === 'two_factor_expired') {
        setStep('password')
        setCode('')
        setNotice(error.message)
      }
    },
  })

  if (!linked && isPending) {
    return (
      <div className="flex min-h-dvh items-center justify-center">
        <Spinner label="Loading" />
      </div>
    )
  }
  if (!linked && me && !leaving.current) return <Navigate to="/chat" replace />

  if (step === 'code') {
    return (
      <AuthCard title="Enter your code">
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            verify.mutate()
          }}
        >
          <p className="text-ink-700">Open your authenticator app and type the 6-digit code for AskDesk.</p>
          <TextField
            label="Authentication code"
            autoComplete="one-time-code"
            inputMode="text"
            autoFocus
            required
            maxLength={20}
            hint="No phone? Type one of your backup codes instead."
            value={code}
            onChange={(e) => setCode(e.target.value)}
          />
          {verify.isError && <Alert>{errorMessage(verify.error)}</Alert>}
          <Button type="submit" className="w-full" busy={verify.isPending}>
            Verify
          </Button>
          <Button
            variant="ghost"
            className="w-full"
            onClick={() => {
              setStep('password')
              setCode('')
            }}
          >
            Back
          </Button>
        </form>
      </AuthCard>
    )
  }
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-md flex-col justify-center gap-6 px-5 py-10">
      <div className="flex flex-col gap-2">
        <h1 className="text-5xl text-ink-900">AskDesk</h1>
        <p className="text-xl leading-relaxed text-ink-700">Answers from your college’s official documents, with sources.</p>
      </div>
      <div className="rounded-lg border border-ink-300 bg-white p-5 sm:p-6">
        {linked && <p className="break-anywhere mb-3 text-sm text-ink-600">{workspace.data?.name ?? slug}</p>}
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            login.mutate()
          }}
        >
          {notice && <Alert kind="info">{notice}</Alert>}
          <TextField label="College email" type="email" autoComplete="username" required value={email} onChange={(e) => setEmail(e.target.value)} />
          <TextField
            label="Password"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          {login.isError && <Alert>{errorMessage(login.error)}</Alert>}
          {login.error instanceof ApiError && login.error.code === 'email_not_verified' && (
            <ResendLink slug={slug} email={email} />
          )}
          <Button type="submit" className="w-full" busy={login.isPending}>
            Log in
          </Button>
        </form>
        <div className="mt-3 flex flex-wrap items-center justify-between gap-x-4">
          <Link className="inline-flex min-h-11 items-center text-seal-800 underline" to={`/w/${slug}/forgot-password`}>
            Forgot password?
          </Link>
          <Link className="inline-flex min-h-11 items-center text-seal-800 underline" to={`/w/${slug}/signup`}>
            Create account
          </Link>
        </div>
      </div>
      <Link to="/privacy" className="inline-flex min-h-11 items-center self-center text-sm text-ink-600 underline">
        Privacy
      </Link>
    </main>
  )
}

// 9C Q6 / ST12: sign-up takes only the email; the password is chosen on the verify page
// (whoever can read the inbox). The email domain is shown up front; "Resend" sends a new link.
function usePublicWorkspace(slug: string) {
  return useQuery({
    queryKey: ['public-workspace', slug],
    queryFn: () => unwrap(api.GET('/w/{slug}/public', { params: { path: { slug } } })),
    staleTime: 5 * 60_000,
    retry: false,
    meta: { public: true },
  })
}

function ResendLink({ slug, email }: { slug: string; email: string }) {
  const resend = useMutation({
    mutationFn: () => unwrap(api.POST('/w/{slug}/auth/signup', { params: { path: { slug } }, body: { email } })),
  })
  if (resend.isSuccess) return <Alert kind="success">A new link is on its way (one email every 10 minutes at most).</Alert>
  return (
    <div className="flex flex-col gap-2">
      {resend.isError && <Alert>{errorMessage(resend.error)}</Alert>}
      <Button type="button" variant="secondary" className="w-full" busy={resend.isPending} disabled={!email} onClick={() => resend.mutate()}>
        Resend the link
      </Button>
    </div>
  )
}

export function SignupPage() {
  const { slug = '' } = useParams()
  const [email, setEmail] = useState('')
  const workspace = usePublicWorkspace(slug)
  const domain = workspace.data?.email_domain
  const signup = useMutation({
    mutationFn: () => unwrap(api.POST('/w/{slug}/auth/signup', { params: { path: { slug } }, body: { email } })),
    onSuccess: () => rememberWorkspace(slug),
  })
  if (signup.isSuccess) {
    return (
      <AuthCard title="Check your email">
        <Alert kind="success">{signup.data.message}</Alert>
        <p className="mt-3 text-sm text-ink-600">
          Open the link in the email to choose your password. Not there? Check Spam; the link is valid for 24 hours.
        </p>
        <div className="mt-3">
          <ResendLink slug={slug} email={email} />
        </div>
      </AuthCard>
    )
  }
  return (
    <AuthCard title={`Create an account in ${workspace.data?.name ?? slug}`}>
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          signup.mutate()
        }}
      >
        <TextField
          label="College email"
          type="email"
          autoComplete="email"
          required
          value={email}
          hint={domain ? `Use your @${domain} email. You choose your password from the link we send.` : 'You choose your password from the link we send.'}
          onChange={(e) => setEmail(e.target.value)}
        />
        {signup.isError && <Alert>{errorMessage(signup.error)}</Alert>}
        <Button type="submit" className="w-full" busy={signup.isPending}>
          Send the link
        </Button>
      </form>
      <Link className="mt-4 inline-flex min-h-11 items-center text-sm text-seal-800 underline" to={`/w/${slug}/login`}>
        Already have an account? Log in
      </Link>
    </AuthCard>
  )
}

export function ForgotPasswordPage() {
  const { slug = '' } = useParams()
  const [email, setEmail] = useState('')
  const reset = useMutation({
    mutationFn: () => unwrap(api.POST('/w/{slug}/auth/password-reset', { params: { path: { slug } }, body: { email } })),
  })
  return (
    <AuthCard title="Reset your password">
      {reset.isSuccess ? (
        <Alert kind="success">{reset.data.message}</Alert>
      ) : (
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            reset.mutate()
          }}
        >
          <TextField label="College email" type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
          {reset.isError && <Alert>{errorMessage(reset.error)}</Alert>}
          <Button type="submit" className="w-full" busy={reset.isPending}>
            Send reset link
          </Button>
        </form>
      )}
      <Link className="mt-4 inline-flex min-h-11 items-center text-sm text-seal-800 underline" to={`/w/${slug}/login`}>
        Back to log in
      </Link>
    </AuthCard>
  )
}

const loginLink = (): string => `/w/${homeWorkspace()}/login`

// The token is read in the first render (before the effect removes it from the URL).
function useFragmentToken(): string | null {
  const [token] = useState(() => new URLSearchParams(window.location.hash.replace(/^#/, '')).get('token'))
  const cleaned = useRef(false)
  useEffect(() => {
    if (!cleaned.current) {
      cleaned.current = true
      takeFragmentToken()
    }
  }, [])
  return token && token.length <= 200 ? token : null
}

export function VerifyEmailPage() {
  // 9C Q6: the password is chosen here, and the account is activated in the same step.
  const token = useFragmentToken()
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [problem, setProblem] = useState('')
  const verify = useMutation({
    mutationFn: () => unwrap(api.POST('/auth/verify-email', { body: { token: token ?? '', password } })),
  })

  if (!token) {
    return (
      <AuthCard title="Confirm your email">
        <Alert>This link is not complete. Open the link from the email again.</Alert>
      </AuthCard>
    )
  }
  if (verify.isSuccess) {
    return (
      <AuthCard title="Confirm your email">
        <div className="flex flex-col gap-3">
          <Alert kind="success">Your email is confirmed and your password is set. You can log in now.</Alert>
          <Link className="inline-flex min-h-11 items-center justify-center rounded-lg bg-seal-800 px-4 font-medium text-white" to={loginLink()}>
            Log in
          </Link>
        </div>
      </AuthCard>
    )
  }
  return (
    <AuthCard title="Choose your password">
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (password !== again) {
            setProblem('The two passwords are different.')
            return
          }
          setProblem('')
          verify.mutate()
        }}
      >
        <p className="text-ink-700">Last step: choose a password to finish creating your account.</p>
        <TextField
          label="Password"
          type="password"
          autoComplete="new-password"
          required
          minLength={PASSWORD_MIN}
          hint={PASSWORD_HINT}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <TextField
          label="Password again"
          type="password"
          autoComplete="new-password"
          required
          value={again}
          onChange={(e) => setAgain(e.target.value)}
        />
        {problem && <Alert>{problem}</Alert>}
        {verify.isError && <Alert>{errorMessage(verify.error)}</Alert>}
        <Button type="submit" className="w-full" busy={verify.isPending}>
          Create account
        </Button>
      </form>
    </AuthCard>
  )
}

export function ResetPasswordPage() {
  const token = useFragmentToken()
  const [password, setPassword] = useState('')
  const [again, setAgain] = useState('')
  const [problem, setProblem] = useState('')
  const confirm = useMutation({
    mutationFn: () => unwrap(api.POST('/auth/password-reset/confirm', { body: { token: token ?? '', password } })),
  })

  if (!token) {
    return (
      <AuthCard title="Choose a new password">
        <Alert>This link is not complete. Open the link from the email again.</Alert>
      </AuthCard>
    )
  }
  if (confirm.isSuccess) {
    return (
      <AuthCard title="Password changed">
        <Alert kind="success">Your password is changed. You were logged out everywhere; log in with the new password.</Alert>
        <Link className="mt-3 inline-flex min-h-11 items-center text-seal-800 underline" to={loginLink()}>
          Log in
        </Link>
      </AuthCard>
    )
  }
  return (
    <AuthCard title="Choose a new password">
      <form
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (password !== again) {
            setProblem('The two passwords are different.')
            return
          }
          setProblem('')
          confirm.mutate()
        }}
      >
        <TextField
          label="New password"
          type="password"
          autoComplete="new-password"
          required
          minLength={PASSWORD_MIN}
          hint={PASSWORD_HINT}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        <TextField
          label="New password again"
          type="password"
          autoComplete="new-password"
          required
          value={again}
          onChange={(e) => setAgain(e.target.value)}
        />
        {problem && <Alert>{problem}</Alert>}
        {confirm.isError && <Alert>{errorMessage(confirm.error)}</Alert>}
        <Button type="submit" className="w-full" busy={confirm.isPending}>
          Save new password
        </Button>
      </form>
    </AuthCard>
  )
}

export function NotFoundPage() {
  return (
    <AuthCard title="Page not found">
      <p className="text-ink-600">This page does not exist.</p>
      <Link className="mt-3 inline-flex min-h-11 items-center text-seal-800 underline" to="/">
        Go to AskDesk
      </Link>
    </AuthCard>
  )
}
