// 9C2 WE2 + WE6: one refresh at a time across tabs; logout in one tab clears the others.
import { describe, expect, it, vi, afterEach, beforeEach } from 'vitest'
import { refreshSession, resetHttpStateForTests } from '../api/http'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
  document.cookie = 'csrf_token=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT'
})

describe('refresh across tabs', () => {
  // A logged-in browser has the csrf cookie (set together with the refresh cookie).
  beforeEach(() => {
    document.cookie = 'csrf_token=tok; path=/'
  })

  it('runs inside a Web Lock when the browser has one', async () => {
    const names: string[] = []
    const request = vi.fn(async (name: string, run: () => Promise<Response>) => {
      names.push(name)
      return run()
    })
    vi.stubGlobal('navigator', { ...navigator, locks: { request } })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(null, { status: 200 })))
    expect(await refreshSession()).toBe(true)
    expect(names).toEqual(['askdesk-refresh'])
  })

  it('still refreshes in browsers without Web Locks', async () => {
    vi.stubGlobal('navigator', { ...navigator, locks: undefined })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(null, { status: 200 })))
    expect(await refreshSession()).toBe(true)
  })
})

describe('session changes reach other tabs', () => {
  it('announces logout/login on a BroadcastChannel', async () => {
    const got: unknown[] = []
    const other = new BroadcastChannel('askdesk-session')
    other.onmessage = (e) => got.push(e.data)
    const { announceSessionChange } = await import('./session')
    announceSessionChange()
    await vi.waitFor(() => expect(got).toEqual(['changed']))
    other.close()
  })
})

describe('the receiving tab', () => {
  it('forgets cached answers and saved chats when another tab logs out (9C2 WE6)', async () => {
    const { QueryClient, QueryClientProvider } = await import('@tanstack/react-query')
    const { renderHook } = await import('@testing-library/react')
    const { createElement } = await import('react')
    const { ME_KEY, useSessionEndedHandler } = await import('./session')
    const queryClient = new QueryClient()
    queryClient.setQueryData(['documents', 'list'], ['a private list'])
    queryClient
      .getQueryCache()
      .build(queryClient, { queryKey: ['workspace-public', 'cse'], meta: { public: true } })
      .setData({ name: 'CSE' })
    queryClient.setQueryData(ME_KEY, { id: 'u1' })
    sessionStorage.setItem('askdesk.chat.u1', '{"messages":[]}')
    const wrapper = ({ children }: { children: React.ReactNode }) =>
      createElement(QueryClientProvider, { client: queryClient }, children)
    renderHook(() => useSessionEndedHandler(), { wrapper })

    const other = new BroadcastChannel('askdesk-session')
    other.postMessage('changed')
    await vi.waitFor(() => expect(queryClient.getQueryData(['documents', 'list'])).toBeUndefined())
    expect(queryClient.getQueryData(['workspace-public', 'cse'])).toEqual({ name: 'CSE' }) // public stays
    expect(queryClient.getQueryState(ME_KEY)?.isInvalidated).toBe(true) // asks the server again
    expect(sessionStorage.getItem('askdesk.chat.u1')).toBeNull()
    other.close()
  })
})
