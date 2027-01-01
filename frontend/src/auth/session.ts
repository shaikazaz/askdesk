// Who is logged in. GET /me is the source of truth; TanStack Query caches it in memory only
// (never on disk). A 401 that a refresh could not fix means "not logged in" (null).
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { ApiError, type Me, api, unwrap } from '../api/client'
import { onSessionEnded } from '../api/http'

export const ME_KEY = ['me'] as const
const WORKSPACE_KEY = 'askdesk.workspace'
const SLUG = /^[a-z0-9][a-z0-9-]{1,39}$/

export async function fetchMe(): Promise<Me | null> {
  try {
    return await unwrap(api.GET('/me'))
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) return null
    throw error
  }
}

export function useMe() {
  return useQuery({ queryKey: ME_KEY, queryFn: fetchMe, staleTime: 60_000, retry: false })
}

// Everything cached for one user, but not ['me'] itself (exact key, 9C2 WE6) and not public
// queries (no login needed, e.g. a workspace's sign-up domain: removing one while it loads
// would leave its page waiting forever).
const privateQuery = (q: { queryKey: readonly unknown[]; meta?: Record<string, unknown> }) =>
  !(q.queryKey.length === 1 && q.queryKey[0] === ME_KEY[0]) && q.meta?.public !== true

// 9C2 WE6: a login, logout or account change in one tab clears the other tabs too (a shared
// lab PC must not keep the previous student's answers on screen).
const CHANNEL = 'askdesk-session'
let channel: BroadcastChannel | null = null
function sessionChannel(): BroadcastChannel | null {
  if (!channel && typeof BroadcastChannel !== 'undefined') channel = new BroadcastChannel(CHANNEL)
  return channel
}

export function announceSessionChange(): void {
  clearSavedChats()
  sessionChannel()?.postMessage('changed')
}

// When a refresh is refused anywhere in the app, forget the user and every cached answer.
export function useSessionEndedHandler(): void {
  const queryClient = useQueryClient()
  useEffect(
    () =>
      onSessionEnded(() => {
        clearSavedChats()
        queryClient.removeQueries({ predicate: privateQuery })
        queryClient.setQueryData(ME_KEY, null)
      }),
    [queryClient],
  )
  useEffect(() => {
    const ch = sessionChannel()
    if (!ch) return
    const onMessage = () => {
      clearSavedChats()
      queryClient.removeQueries({ predicate: privateQuery })
      void queryClient.invalidateQueries({ queryKey: ME_KEY, exact: true })
    }
    ch.addEventListener('message', onMessage)
    return () => ch.removeEventListener('message', onMessage)
  }, [queryClient])
}

export function useLogout() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.POST('/auth/logout')),
    onSettled: () => {
      queryClient.clear()
      queryClient.setQueryData(ME_KEY, null)
      announceSessionChange()
    },
  })
}

export function useStartDemo() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.POST('/auth/guest')),
    onSuccess: (me) => {
      queryClient.clear()
      queryClient.setQueryData(ME_KEY, me)
      announceSessionChange()
    },
  })
}

// The last workspace used on this device (only its slug: no personal data).
export function rememberWorkspace(slug: string): void {
  if (SLUG.test(slug)) localStorage.setItem(WORKSPACE_KEY, slug)
}

export function lastWorkspace(): string | null {
  const slug = localStorage.getItem(WORKSPACE_KEY)
  return slug && SLUG.test(slug) ? slug : null
}

// "/" logs in to one college: the one used last on this device, else the default. Another
// college on the same server has its own link, /w/<code>/login.
const DEFAULT_WORKSPACE: string = import.meta.env.VITE_DEFAULT_WORKSPACE || 'cse'
export const homeWorkspace = (): string => lastWorkspace() ?? DEFAULT_WORKSPACE

export const isStaff = (me: Me | null | undefined) =>
  !!me && !me.is_guest && (me.role === 'staff' || me.role === 'admin')
// A real account, not a demo guest.
export const hasAccount = (me: Me | null | undefined) => !!me && !me.is_guest

// Read `#token=...` from the URL once, then remove it from the address bar and history,
// so the single-use token is not left in history, screenshots or a Referer header.
export function takeFragmentToken(): string | null {
  const params = new URLSearchParams(window.location.hash.replace(/^#/, ''))
  const token = params.get('token')
  if (window.location.hash) {
    window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
  }
  return token && token.length <= 200 ? token : null
}

// 9C2 WE7: a link from an email (/account, /documents/...) opened while logged out
// comes back after login. Only this tab's same-site paths are kept (sessionStorage).
const AFTER_LOGIN = 'askdesk.after-login'

export function rememberAfterLogin(path: string): void {
  if (path.startsWith('/') && !path.startsWith('//') && path !== '/' && path !== '/chat') {
    sessionStorage.setItem(AFTER_LOGIN, path)
  }
}

export function takeAfterLogin(): string | null {
  const path = sessionStorage.getItem(AFTER_LOGIN)
  sessionStorage.removeItem(AFTER_LOGIN)
  return path && path.startsWith('/') && !path.startsWith('//') ? path : null
}

// 9C2 ST5: the chat page keeps its messages per tab; logging out forgets them.
export const chatStorageKey = (userId: string) => `askdesk.chat.${userId}`

export function clearSavedChats(): void {
  for (const key of Object.keys(sessionStorage)) {
    if (key.startsWith('askdesk.chat.')) sessionStorage.removeItem(key)
  }
}
