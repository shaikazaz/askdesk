import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiFetch, onSessionEnded, readCookie, refreshSession, resetHttpStateForTests } from './http'

const ORIGIN = window.location.origin

function setCookie(name: string, value: string) {
  document.cookie = `${name}=${encodeURIComponent(value)}; path=/`
}

function clearCookie(name: string) {
  document.cookie = `${name}=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT`
}

// A tiny fake server: the access cookie is "expired" until /auth/refresh succeeds.
function fakeServer(opts: { refreshOk?: boolean; refreshDelayMs?: number } = {}) {
  const state = { accessValid: false, refreshCalls: 0, seen: [] as Request[] }
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request
    state.seen.push(req)
    const path = new URL(req.url).pathname
    if (path === '/api/auth/refresh') {
      state.refreshCalls += 1
      await new Promise((r) => setTimeout(r, opts.refreshDelayMs ?? 20))
      if (opts.refreshOk === false) return new Response('{}', { status: 401 })
      state.accessValid = true
      setCookie('csrf_token', `csrf-after-refresh-${state.refreshCalls}`)
      return new Response('{}', { status: 200 })
    }
    if (path.endsWith('/auth/login')) return new Response('{}', { status: 401 })
    if (!state.accessValid) return new Response('{}', { status: 401 })
    const body = req.method === 'GET' ? '' : await req.text()
    return Response.json({ body, csrf: req.headers.get('X-CSRF-Token') })
  })
  vi.stubGlobal('fetch', fetchMock)
  return state
}

beforeEach(() => {
  resetHttpStateForTests()
  setCookie('csrf_token', 'csrf-1')
})

afterEach(() => {
  vi.unstubAllGlobals()
  clearCookie('csrf_token')
})

describe('CSRF header', () => {
  it('copies the csrf cookie into X-CSRF-Token on POST, PATCH and DELETE', async () => {
    const server = fakeServer()
    server.accessValid = true
    for (const method of ['POST', 'PATCH', 'DELETE']) {
      await apiFetch(`${ORIGIN}/api/documents/x`, { method, body: method === 'DELETE' ? null : '{}' })
    }
    expect(server.seen.map((r) => r.headers.get('X-CSRF-Token'))).toEqual([
      'csrf-1',
      'csrf-1',
      'csrf-1',
    ])
  })

  it('does not send the header on GET', async () => {
    const server = fakeServer()
    server.accessValid = true
    await apiFetch(`${ORIGIN}/api/me`)
    expect(server.seen[0].headers.get('X-CSRF-Token')).toBeNull()
  })

  it('reads cookies by exact name', () => {
    setCookie('xcsrf_token', 'wrong')
    expect(readCookie('csrf_token')).toBe('csrf-1')
    clearCookie('xcsrf_token')
  })
})

describe('single-flight refresh', () => {
  it('5 requests that get 401 at once cause ONE refresh and all succeed', async () => {
    const server = fakeServer()
    const ended = vi.fn()
    onSessionEnded(ended)
    const responses = await Promise.all(
      Array.from({ length: 5 }, (_, i) =>
        apiFetch(`${ORIGIN}/api/documents/${i}`, { method: 'POST', body: `payload-${i}` }),
      ),
    )
    expect(server.refreshCalls).toBe(1)
    expect(responses.map((r) => r.status)).toEqual([200, 200, 200, 200, 200])
    const bodies = await Promise.all(responses.map((r) => r.json()))
    // Each retry resent its own body and the NEW csrf value from the refresh.
    expect(bodies.map((b) => b.body)).toEqual([0, 1, 2, 3, 4].map((i) => `payload-${i}`))
    expect(new Set(bodies.map((b) => b.csrf))).toEqual(new Set(['csrf-after-refresh-1']))
    expect(ended).not.toHaveBeenCalled()
  })

  it('a 401 that arrives after a finished refresh retries without refreshing again', async () => {
    const server = fakeServer()
    let releaseSlow!: () => void
    const slowGate = new Promise<void>((r) => (releaseSlow = r))
    type FetchFn = (input: RequestInfo | URL) => Promise<Response>
    const realFetch = globalThis.fetch as unknown as ReturnType<typeof vi.fn<FetchFn>>
    const inner = realFetch.getMockImplementation() as FetchFn
    // The slow request leaves before the refresh but its 401 comes back after it.
    realFetch.mockImplementation(async (input: RequestInfo | URL) => {
      const req = input as Request
      if (req.url.endsWith('/slow') && !server.accessValid) {
        await slowGate
        return new Response('{}', { status: 401 })
      }
      return inner(input)
    })
    const slow = apiFetch(`${ORIGIN}/api/slow`)
    const fast = await apiFetch(`${ORIGIN}/api/fast`)
    expect(fast.status).toBe(200)
    releaseSlow()
    expect((await slow).status).toBe(200)
    expect(server.refreshCalls).toBe(1)
  })

  it('refreshSession called many times at once sends one request', async () => {
    const server = fakeServer()
    const results = await Promise.all([refreshSession(), refreshSession(), refreshSession()])
    expect(results).toEqual([true, true, true])
    expect(server.refreshCalls).toBe(1)
  })

  it('a refused refresh ends the session and returns the 401', async () => {
    const server = fakeServer({ refreshOk: false })
    const ended = vi.fn()
    onSessionEnded(ended)
    const responses = await Promise.all([apiFetch(`${ORIGIN}/api/me`), apiFetch(`${ORIGIN}/api/me`)])
    expect(responses.map((r) => r.status)).toEqual([401, 401])
    expect(server.refreshCalls).toBe(1)
    expect(ended).toHaveBeenCalled()
  })

  it('a visitor without a session cookie sends no refresh (review P-FE1)', async () => {
    clearCookie('csrf_token')
    const server = fakeServer()
    const ended = vi.fn()
    onSessionEnded(ended)
    const response = await apiFetch(`${ORIGIN}/api/me`)
    expect(response.status).toBe(401)
    expect(server.refreshCalls).toBe(0)
    expect(server.seen.map((r) => new URL(r.url).pathname)).toEqual(['/api/me'])
    expect(ended).toHaveBeenCalled()
  })

  it('a network error during refresh counts as a refused refresh', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if ((input as Request).url.endsWith('/auth/refresh')) throw new TypeError('offline')
        return new Response('{}', { status: 401 })
      }),
    )
    expect(await refreshSession()).toBe(false)
  })

  it('auth endpoints never trigger a refresh (a wrong password is just 401)', async () => {
    const server = fakeServer()
    const response = await apiFetch(`${ORIGIN}/api/w/cse/auth/login`, { method: 'POST', body: '{}' })
    expect(response.status).toBe(401)
    expect(server.refreshCalls).toBe(0)
  })

  it('a later expiry refreshes again (one refresh per expiry)', async () => {
    const server = fakeServer()
    await apiFetch(`${ORIGIN}/api/me`)
    server.accessValid = false // 15 minutes later
    await Promise.all([apiFetch(`${ORIGIN}/api/me`), apiFetch(`${ORIGIN}/api/me`)])
    expect(server.refreshCalls).toBe(2)
  })
})
