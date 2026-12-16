// The one fetch used for every API call (SPEC A3, A4).
//
// - Cookies carry the session (httpOnly access + refresh cookies), so JavaScript never sees
//   a token. Every state-changing request copies the readable csrf_token cookie into the
//   X-CSRF-Token header (double-submit CSRF).
// - SINGLE-FLIGHT refresh: when the 15-minute access cookie expires, several requests can
//   get 401 at the same moment. Only ONE POST /auth/refresh is sent; the others wait for it
//   and then retry. Two refreshes with the same refresh token would look like token theft
//   to the server (reuse detection) and log the user out.
// - A request that got 401 *after* another request already refreshed just retries.

export const API_BASE = '/api'
export const CSRF_COOKIE = 'csrf_token'
export const CSRF_HEADER = 'X-CSRF-Token'

const UNSAFE_METHODS = new Set(['POST', 'PUT', 'PATCH', 'DELETE'])

let refreshing: Promise<boolean> | null = null
// Goes up by one after every successful refresh.
let generation = 0
const sessionEndedListeners = new Set<() => void>()

export function readCookie(name: string): string | null {
  for (const part of document.cookie.split(';')) {
    const [key, ...rest] = part.trim().split('=')
    if (key === name) return decodeURIComponent(rest.join('='))
  }
  return null
}

// Called when the session is over (refresh refused): the app shows the login page.
export function onSessionEnded(listener: () => void): () => void {
  sessionEndedListeners.add(listener)
  return () => sessionEndedListeners.delete(listener)
}

function sessionEnded(): void {
  for (const listener of sessionEndedListeners) listener()
}

// Auth endpoints answer 401 for their own reasons (wrong password, refresh refused):
// they never trigger a refresh.
function isAuthPath(url: string): boolean {
  const path = new URL(url, window.location.origin).pathname
  return path.startsWith(`${API_BASE}/auth/`) || /^\/api\/w\/[^/]+\/auth\//.test(path)
}

function withCsrf(request: Request): Request {
  const prepared = new Request(request, { credentials: 'same-origin' })
  if (UNSAFE_METHODS.has(prepared.method.toUpperCase())) {
    const token = readCookie(CSRF_COOKIE)
    if (token) prepared.headers.set(CSRF_HEADER, token)
  }
  return prepared
}

// One refresh at a time: every caller during a refresh gets the same promise.
export function refreshSession(): Promise<boolean> {
  if (refreshing) return refreshing
  refreshing = (async () => {
    try {
      const response = await globalThis.fetch(
        withCsrf(new Request(`${window.location.origin}${API_BASE}/auth/refresh`, { method: 'POST' })),
      )
      if (response.ok) {
        generation += 1
        return true
      }
      return false
    } catch {
      return false
    } finally {
      refreshing = null
    }
  })()
  return refreshing
}

export async function apiFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const original = new Request(input, init)
  const sentAt = generation
  const first = await globalThis.fetch(withCsrf(original.clone()))
  if (first.status !== 401 || isAuthPath(original.url)) return first

  // Someone refreshed while this request was on its way: the cookies are new already.
  const refreshed = generation !== sentAt || (await refreshSession())
  if (!refreshed) {
    sessionEnded()
    return first
  }
  return globalThis.fetch(withCsrf(original.clone()))
}

// Test helper: forget refresh state between tests.
export function resetHttpStateForTests(): void {
  refreshing = null
  generation = 0
  sessionEndedListeners.clear()
}
