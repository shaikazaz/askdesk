// Logged-in layout. Phone: a top bar with a Menu button that opens the menu below it.
// Desktop (md and up): the menu is a fixed sidebar. An item marked `soon` is shown disabled.
import { useState } from 'react'
import { NavLink, Navigate, Outlet, useLocation, useNavigate } from 'react-router'
import type { Me } from '../api/client'
import { hasAccount, isAdmin, isStaff, rememberAfterLogin, useLogout, useMe } from '../auth/session'
import { useUnreadAnswers } from '../trust/api'
import { Button, Spinner } from './ui'

type Item = { label: string; to?: string; show: (me: Me) => boolean; soon?: boolean }

export const MENU: Item[] = [
  { label: 'Ask', to: '/chat', show: () => true },
  { label: 'My questions to coordinators', to: '/my-escalations', show: hasAccount }, // 9D ST11
  { label: 'Documents', to: '/documents', show: isStaff },
  { label: 'Escalations', to: '/escalations', show: isStaff },
  { label: 'Approvals', to: '/approvals', show: isStaff },
  { label: 'Glossary', to: '/glossary', show: isStaff },
  { label: 'Insights', to: '/insights', show: isStaff },
  { label: 'Users', to: '/admin/users', show: isAdmin },
  { label: 'Devices', to: '/devices', show: hasAccount },
  { label: 'Security', to: '/security', show: hasAccount },
  { label: 'Privacy', to: '/privacy', show: () => true },
]

// Pages a staff member or admin may open before 2FA is set up (SPEC A10).
const SETUP_ALLOWED = new Set(['/setup-2fa', '/devices', '/security'])

const LINK =
  'flex min-h-11 items-center rounded-lg px-3 text-base font-medium focus-visible:outline-2 focus-visible:outline-blue-700'

function Menu({ me, onNavigate }: { me: Me; onNavigate: () => void }) {
  const unread = useUnreadAnswers(me.id, hasAccount(me)) // 9C C9
  return (
    <ul className="flex flex-col gap-1">
      {MENU.filter((item) => item.show(me)).map((item) =>
        item.soon ? (
          <li key={item.label}>
            <span
              aria-disabled="true"
              className={`${LINK} cursor-not-allowed justify-between text-slate-500`}
              title="Coming soon"
            >
              {item.label}
              <span className="text-xs font-normal">Soon</span>
            </span>
          </li>
        ) : (
          <li key={item.label}>
            <NavLink
              to={item.to!}
              onClick={onNavigate}
              className={({ isActive }) =>
                `${LINK} ${isActive ? 'bg-blue-100 text-blue-900' : 'text-slate-700 hover:bg-slate-100'}`
              }
            >
              {item.label}
              {item.to === '/my-escalations' && unread > 0 && (
                <span className="ml-auto rounded border border-blue-800 px-1.5 text-sm font-medium text-blue-800">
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
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white pt-[env(safe-area-inset-top)] md:hidden">
        <div className="flex items-center justify-between gap-2 px-3 py-1">
          <div className="min-w-0">
            <p className="truncate font-serif text-lg font-semibold text-slate-900">AskDesk</p>
            <p className="truncate text-sm text-slate-600">{me.workspace.name}</p>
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
          <nav id="phone-menu" aria-label="Main" className="border-t border-slate-200 px-3 py-2">
            <Menu me={me} onNavigate={() => setOpen(false)} />
            <div className="mt-2 border-t border-slate-200 pt-2">
              <p className="truncate px-3 py-1 text-sm text-slate-500">{me.is_guest ? 'Demo guest' : me.email}</p>
              <Button variant="ghost" className="w-full justify-start" busy={logout.isPending} onClick={signOut}>
                {me.is_guest ? 'Leave the demo' : 'Log out'}
              </Button>
            </div>
          </nav>
        )}
      </header>

      <aside className="hidden w-64 shrink-0 flex-col border-r border-slate-200 bg-white p-4 md:sticky md:top-0 md:flex md:h-dvh">
        <p className="font-serif text-2xl font-semibold text-slate-900">AskDesk</p>
        <p className="mb-4 truncate text-sm text-slate-500">{me.workspace.name}</p>
        <nav aria-label="Main" className="flex-1">
          <Menu me={me} onNavigate={() => undefined} />
        </nav>
        <div className="border-t border-slate-200 pt-3">
          <p className="truncate px-3 pb-1 text-sm text-slate-500">{me.is_guest ? 'Demo guest' : me.email}</p>
          <Button variant="ghost" className="w-full justify-start" busy={logout.isPending} onClick={signOut}>
            {me.is_guest ? 'Leave the demo' : 'Log out'}
          </Button>
        </div>
      </aside>

      <div className="flex min-w-0 flex-1 flex-col">
        {me.is_guest && me.guest_expires_at && (
          <p className="bg-amber-50 px-4 py-2 text-sm text-amber-900">
            Demo session: public sample documents only. It ends at {formatTime(me.guest_expires_at)}.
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
      <div className="flex min-h-dvh items-center justify-center text-slate-500">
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
        <p className="text-slate-800">AskDesk can&apos;t be reached right now. Check your connection and try again.</p>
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
  return <AppShell me={me} />
}
