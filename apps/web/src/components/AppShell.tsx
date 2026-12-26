// Logged-in layout. Phone: a top bar with a Menu button that opens the menu below it.
// Desktop (md and up): the menu is a fixed sidebar. Everyone has the same four pages.
import { FileText, LogOut, Menu as MenuIcon, MessageSquare, History, UserRound, X } from 'lucide-react'
import { useState } from 'react'
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import type { Me } from '../api/client'
import { rememberAfterLogin, useLogout, useMe } from '../auth/session'
import { formatDate } from '../chat/SourceViewer'
import { Button, Spinner } from './ui'

export const MENU = [
  { label: 'Ask', to: '/chat', icon: MessageSquare },
  { label: 'Past chats', to: '/past-chats', icon: History },
  { label: 'Documents', to: '/documents', icon: FileText },
  { label: 'Account', to: '/account', icon: UserRound },
] as const

// Pages a staff member or admin may open before 2FA is set up (SPEC A10).
const SETUP_ALLOWED = new Set(['/setup-2fa', '/account'])

const LINK =
  'flex min-h-11 items-center gap-3 rounded-lg px-3 text-base font-medium transition-colors focus-visible:outline-2 focus-visible:outline-seal-700'

function Menu({ me, onNavigate }: { me: Me; onNavigate?: () => void }) {
  const logout = useLogout()
  const navigate = useNavigate()
  return (
    <>
      <ul className="flex flex-col gap-1">
        {MENU.map(({ label, to, icon: Icon }) => (
          <li key={to}>
            <NavLink
              to={to}
              onClick={onNavigate}
              className={({ isActive }) =>
                `${LINK} ${isActive ? 'bg-seal-100 text-seal-900' : 'text-ink-700 hover:bg-ink-100 active:bg-ink-200'}`
              }
            >
              <Icon aria-hidden="true" size={16} strokeWidth={1.75} />
              {label}
            </NavLink>
          </li>
        ))}
      </ul>
      <div className="mt-2 border-t border-ink-200 pt-2 md:mt-auto">
        <p className="truncate px-3 py-1 text-sm text-ink-600">{me.is_guest ? 'Demo guest' : me.email}</p>
        <button
          type="button"
          disabled={logout.isPending}
          onClick={() => logout.mutate(undefined, { onSettled: () => navigate('/') })}
          className={`${LINK} w-full text-ink-700 hover:bg-ink-100 active:bg-ink-200`}
        >
          <LogOut aria-hidden="true" size={16} strokeWidth={1.75} />
          {me.is_guest ? 'Leave the demo' : 'Log out'}
        </button>
      </div>
    </>
  )
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

export function AppShell({ me }: { me: Me }) {
  const [open, setOpen] = useState(false)

  return (
    <div className="min-h-dvh md:flex">
      <header className="sticky top-0 z-30 border-b border-ink-200 bg-white pt-[env(safe-area-inset-top)] md:hidden">
        <div className="flex items-center justify-between gap-2 px-4 py-1">
          <p className="min-w-0 truncate font-serif text-xl font-semibold text-ink-900">AskDesk</p>
          <Button variant="ghost" className="px-3" aria-expanded={open} aria-controls="phone-menu" onClick={() => setOpen((v) => !v)}>
            {open ? <X aria-hidden="true" size={16} strokeWidth={1.75} /> : <MenuIcon aria-hidden="true" size={16} strokeWidth={1.75} />}
            Menu
          </Button>
        </div>
        {open && (
          <nav id="phone-menu" aria-label="Main" className="border-t border-ink-200 px-3 py-2">
            <Menu me={me} onNavigate={() => setOpen(false)} />
          </nav>
        )}
      </header>

      <aside className="hidden w-64 shrink-0 flex-col border-r border-ink-200 bg-white p-4 md:sticky md:top-0 md:flex md:h-dvh">
        <p className="px-3 font-serif text-xl font-semibold text-ink-900">AskDesk</p>
        <p className="mb-4 truncate px-3 text-sm text-ink-600">{me.workspace.name}</p>
        <nav aria-label="Main" className="flex min-h-0 flex-1 flex-col overflow-y-auto">
          <Menu me={me} />
        </nav>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {me.is_guest && me.guest_expires_at && (
          <p className="bg-warn-50 px-4 py-2 text-sm text-warn-900">
            Demo session: public sample documents only. Fictional college. Don&apos;t type real personal
            information.{me.workspace.demo_today && <> Demo date: {formatDate(me.workspace.demo_today)}.</>} It ends at{' '}
            {formatTime(me.guest_expires_at)}.
          </p>
        )}
        <main className="flex min-w-0 flex-1 flex-col">
          <Outlet />
        </main>
      </div>
    </div>
  )
}

// Route guard: not logged in -> the login page; staff or admin without 2FA -> the setup
// page (the API refuses everything else for them anyway); wrong role -> the chat page.
export function RequireAuth({ allow }: { allow?: (me: Me) => boolean }) {
  const { data: me, isPending, refetch, isFetching } = useMe()
  const location = useLocation()
  if (isPending) {
    return (
      <div className="flex min-h-dvh items-center justify-center text-ink-500">
        <Spinner label="Loading" />
      </div>
    )
  }
  // 9C2 WE1: only a confirmed "not logged in" (null) goes to the start page. A failed
  // background refetch (offline, a 502 during a deploy) keeps the cached user; with no user
  // at all it shows an error with Retry. Before, the error sent /chat -> / and the start page
  // sent the cached user back to /chat: an endless loop.
  if (me === null) {
    rememberAfterLogin(location.pathname + location.search)
    return <Navigate to="/" replace state={{ from: location.pathname }} />
  }
  if (me === undefined) {
    return (
      <div role="alert" className="flex min-h-dvh flex-col items-center justify-center gap-3 p-6 text-center">
        <p className="text-ink-800">AskDesk can&apos;t be reached right now. Check your connection and try again.</p>
        <Button busy={isFetching} onClick={() => void refetch()}>
          Retry
        </Button>
      </div>
    )
  }
  if (me.two_factor_setup_required && !SETUP_ALLOWED.has(location.pathname)) {
    return <Navigate to="/setup-2fa" replace />
  }
  if (allow && !allow(me)) return <Navigate to="/chat" replace />
  // Keyed by the user: when another tab logs in as someone else, every page starts fresh
  // instead of keeping the previous user's chat in its state (review P-FE2).
  return <AppShell key={me.id} me={me} />
}
