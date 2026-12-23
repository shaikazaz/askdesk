// Logged-in layout. Phone: a top bar with a Menu button that opens the menu below it.
// Desktop (md and up): the menu is a fixed sidebar. An item marked `soon` is shown disabled.
import { formatDate } from '../chat/SourceViewer'
import { useState } from 'react'
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import type { Me } from '../api/client'
import { hasAccount, isAdmin, isStaff, rememberAfterLogin, useLogout, useMe } from '../auth/session'
import { useUnreadAnswers } from '../trust/api'
import { Button, Spinner } from './ui'

type Item = { label: string; to?: string; show: (me: Me) => boolean; soon?: boolean }

export const MENU: Item[] = [
  { label: 'Ask', to: '/chat', show: () => true },
  { label: 'Past chats', to: '/past-chats', show: () => true }, // D84
  { label: 'Library', to: '/library', show: () => true }, // D84
  { label: 'My questions to coordinators', to: '/my-escalations', show: hasAccount }, // 9D ST11
  { label: 'Overview', to: '/overview', show: isStaff }, // D84
  { label: 'Documents', to: '/documents', show: isStaff },
  { label: 'Escalations', to: '/escalations', show: isStaff },
  { label: 'Approvals', to: '/approvals', show: isStaff },
  { label: 'Glossary', to: '/glossary', show: isStaff },
  { label: 'Insights', to: '/insights', show: isStaff },
  { label: 'Users', to: '/admin/users', show: isAdmin },
  { label: 'College settings', to: '/admin/college', show: isAdmin }, // 9E E1
  { label: 'Activity log', to: '/admin/activity', show: isAdmin }, // D84
  { label: 'Devices', to: '/devices', show: hasAccount },
  { label: 'Security', to: '/security', show: hasAccount },
  { label: 'Privacy', to: '/privacy', show: () => true },
]

// Pages a staff member or admin may open before 2FA is set up (SPEC A10).
const SETUP_ALLOWED = new Set(['/setup-2fa', '/devices', '/security'])

const LINK =
  'flex min-h-11 items-center rounded-lg px-3 text-base font-medium transition-colors focus-visible:outline-2 focus-visible:outline-seal-700'

function Menu({ me, onNavigate }: { me: Me; onNavigate: () => void }) {
  const unread = useUnreadAnswers(me.id, hasAccount(me)) // 9C C9
  return (
    <ul className="flex flex-col gap-1">
      {MENU.filter((item) => item.show(me)).map((item) =>
        item.soon ? (
          <li key={item.label}>
            <span
              className={`${LINK} cursor-not-allowed justify-between text-ink-500`}
              title="Coming soon"
            >
              {item.label}
              <span className="text-sm font-normal">Soon</span>
            </span>
          </li>
        ) : (
          <li key={item.label}>
            <NavLink
              to={item.to!}
              onClick={onNavigate}
              className={({ isActive }) =>
                `${LINK} ${isActive ? 'bg-seal-100 text-seal-900' : 'text-ink-700 hover:bg-ink-100 active:bg-ink-200'}`
              }
            >
              {item.label}
              {item.to === '/my-escalations' && unread > 0 && (
                <span className="ml-auto rounded border border-seal-800 px-2 text-sm font-medium text-seal-800">
                  {unread}
                  <span className="sr-only"> new {unread === 1 ? 'answer' : 'answers'}</span>
                </span>
              )}
            </NavLink>
          </li>
        ),
      )}
    </ul>
  )
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

export function AppShell({ me }: { me: Me }) {
  const [open, setOpen] = useState(false)
  const logout = useLogout()
  const navigate = useNavigate()
  const signOut = () => logout.mutate(undefined, { onSettled: () => navigate('/') })

  return (
    <div className="min-h-dvh md:flex">
      <header className="sticky top-0 z-30 border-b border-ink-200 bg-white pt-[env(safe-area-inset-top)] md:hidden">
        <div className="flex items-center justify-between gap-2 px-3 py-1">
          <div className="min-w-0">
            <p className="truncate font-serif text-xl font-semibold text-ink-900">AskDesk</p>
            <p className="truncate text-sm text-ink-600">{me.workspace.name}</p>
          </div>
          <Button
            variant="secondary"
            aria-expanded={open}
            aria-controls="phone-menu"
            onClick={() => setOpen((v) => !v)}
          >
            Menu
          </Button>
        </div>
        {open && (
          <nav id="phone-menu" aria-label="Main" className="border-t border-ink-200 px-3 py-2">
            <Menu me={me} onNavigate={() => setOpen(false)} />
            <div className="mt-2 border-t border-ink-200 pt-2">
              <p className="truncate px-3 py-1 text-sm text-ink-500">{me.is_guest ? 'Demo guest' : me.email}</p>
              <Button variant="ghost" className="w-full justify-start" busy={logout.isPending} onClick={signOut}>
                {me.is_guest ? 'Leave the demo' : 'Log out'}
              </Button>
            </div>
          </nav>
        )}
      </header>

      <aside className="hidden w-64 shrink-0 flex-col border-r border-ink-200 bg-white p-4 md:sticky md:top-0 md:flex md:h-dvh">
        <p className="font-serif text-xl font-semibold text-ink-900">AskDesk</p>
        <p className="mb-4 truncate text-sm text-ink-500">{me.workspace.name}</p>
        <nav aria-label="Main" className="min-h-0 flex-1 overflow-y-auto">
          <Menu me={me} onNavigate={() => undefined} />
        </nav>
        <div className="border-t border-ink-200 pt-3">
          <p className="truncate px-3 pb-1 text-sm text-ink-500">{me.is_guest ? 'Demo guest' : me.email}</p>
          <Button variant="ghost" className="w-full justify-start" busy={logout.isPending} onClick={signOut}>
            {me.is_guest ? 'Leave the demo' : 'Log out'}
          </Button>
        </div>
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

// Route guard: not logged in -> the start page; staff or admin without 2FA -> the setup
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
