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
// - RE-AUTH (SPEC A14): a dangerous action answered 403 "reauth_required" opens the
//   re-auth dialog (registered by the app); after the user confirms, it is sent once more.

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
  // The csrf cookie is set together with the refresh cookie and lives as long. Without it
  // there is no session to refresh, and the server would refuse the request anyway (403
  // csrf_failed): a visitor who is not logged in sends nothing.
  if (!readCookie(CSRF_COOKIE)) return Promise.resolve(false)
  refreshing = (async () => {
    try {
      // 9C2 WE2: one refresh at a time across ALL tabs (Web Locks). Two tabs sending the same
      // refresh cookie at once looked like token theft (reuse detection) and logged the user
      // out everywhere. The second tab waits, then sends the cookie the first one got back.
      const send = () =>
        globalThis.fetch(
          withCsrf(new Request(`${window.location.origin}${API_BASE}/auth/refresh`, { method: 'POST' })),
        )
      const locks = (globalThis.navigator as Navigator & { locks?: LockManager }).locks
      const response = locks?.request ? await locks.request('askdesk-refresh', send) : await send()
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

async function sendWithRefresh(original: Request): Promise<Response> {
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

// --- re-auth (SPEC A14) ---------------------------------------------------------------------
// The handler shows the dialog and resolves true once POST /me/reauth succeeded (false if
// the user cancels). Several requests needing it at once share one dialog.
type ReauthHandler = () => Promise<boolean>
let reauthHandler: ReauthHandler | null = null
let reauthing: Promise<boolean> | null = null

export function setReauthHandler(handler: ReauthHandler | null): void {
  reauthHandler = handler
}

async function needsReauth(response: Response): Promise<boolean> {
  if (response.status !== 403) return false
  try {
    const body = (await response.clone().json()) as { error?: { code?: unknown } }
    return body?.error?.code === 'reauth_required'
  } catch {
    return false
  }
}

function askReauth(): Promise<boolean> {
  if (!reauthHandler) return Promise.resolve(false)
  if (!reauthing) {
    reauthing = reauthHandler().finally(() => {
      reauthing = null
    })
  }
  return reauthing
}

function isReauthPath(url: string): boolean {
  return new URL(url, window.location.origin).pathname === `${API_BASE}/me/reauth`
}

export async function apiFetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  const original = new Request(input, init)
  const response = await sendWithRefresh(original)
  if (isReauthPath(original.url) || !(await needsReauth(response))) return response
  if (!(await askReauth())) return response // cancelled: the caller shows the 403 message
  return sendWithRefresh(original)
}

// Test helper: forget refresh and re-auth state between tests.
export function resetHttpStateForTests(): void {
  refreshing = null
  generation = 0
  sessionEndedListeners.clear()
  reauthHandler = null
  reauthing = null
}
