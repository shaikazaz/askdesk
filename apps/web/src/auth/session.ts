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

// When a refresh is refused anywhere in the app, forget the user and every cached answer.
export function useSessionEndedHandler(): void {
  const queryClient = useQueryClient()
  useEffect(
    () =>
      onSessionEnded(() => {
        // Queries marked meta.public (no login needed, e.g. a workspace's sign-up domain)
        // stay: removing one while it loads would leave its page waiting forever.
        queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== ME_KEY[0] && q.meta?.public !== true })
        queryClient.setQueryData(ME_KEY, null)
      }),
    [queryClient],
  )
}

export function useLogout() {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: () => unwrap(api.POST('/auth/logout')),
    onSettled: () => {
      queryClient.clear()
      queryClient.setQueryData(ME_KEY, null)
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

export function isValidSlug(slug: string): boolean {
  return SLUG.test(slug)
}

export const isStaff = (me: Me | null | undefined) =>
  !!me && !me.is_guest && (me.role === 'staff' || me.role === 'admin')
export const isAdmin = (me: Me | null | undefined) => !!me && !me.is_guest && me.role === 'admin'
// A real account (not a demo guest): may ask a coordinator (SPEC F1, A8).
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
